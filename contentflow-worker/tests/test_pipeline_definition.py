"""W1/W2: which definition a vault may run, how placeholders are handled, and saved sub-pipelines."""
import pytest
import yaml

from app.pipeline_definition import (
    SKIP_DISABLED,
    SKIP_NOT_APPROVED,
    SKIP_PARAMETERS,
    SKIP_SUBPIPELINE,
    PipelineNotRunnableError,
    apply_execution_values,
    exclude_executor,
    make_pipeline_resolver,
    resolve_subpipelines,
    select_runnable_definition,
    subpipeline_references,
)

CURRENT = """
pipeline:
  name: docs
  executors:
    - {id: discover, type: fake_input, settings: {prefix: draft/}}
    - {id: save, type: writer}
"""
APPROVED = """
pipeline:
  name: docs
  executors:
    - {id: discover, type: fake_input, settings: {prefix: approved/}}
    - {id: save, type: writer}
"""


def _pipeline(**overrides):
    doc = {"id": "p1", "name": "docs", "enabled": True, "yaml": CURRENT, "revision": 3,
           "approved_yaml": APPROVED, "approved_revision": 2}
    doc.update(overrides)
    return doc


def test_approval_required_selects_the_approved_revision():
    runnable = select_runnable_definition(_pipeline(), approval_required=True)
    assert runnable.revision == 2
    assert runnable.definition["executors"][0]["settings"]["prefix"] == "approved/"


def test_approval_not_required_selects_the_current_revision():
    runnable = select_runnable_definition(_pipeline(), approval_required=False)
    assert runnable.revision == 3
    assert runnable.definition["executors"][0]["settings"]["prefix"] == "draft/"


@pytest.mark.parametrize("overrides, approval_required, reason", [
    ({"approved_yaml": None, "approved_revision": None}, True, SKIP_NOT_APPROVED),
    ({"enabled": False}, False, SKIP_DISABLED),
    ({"enabled": False}, True, SKIP_DISABLED),
])
def test_pipelines_that_may_not_run_are_rejected(overrides, approval_required, reason):
    with pytest.raises(PipelineNotRunnableError) as error:
        select_runnable_definition(_pipeline(**overrides), approval_required)
    assert error.value.reason == reason


def test_input_parameters_are_rejected_with_their_names():
    yaml_text = APPROVED.replace("approved/", "'${inputs.customer}/'")
    with pytest.raises(PipelineNotRunnableError) as error:
        select_runnable_definition(_pipeline(approved_yaml=yaml_text), approval_required=True)
    assert error.value.reason == SKIP_PARAMETERS
    assert "${inputs.customer}" in error.value.message


def test_pipelines_list_is_matched_by_name():
    yaml_text = """
pipelines:
  - {name: other, executors: [{id: a, type: x}]}
  - {name: docs, executors: [{id: b, type: y}]}
"""
    runnable = select_runnable_definition(_pipeline(approved_yaml=yaml_text), approval_required=True)
    assert runnable.definition["executors"][0]["id"] == "b"


def test_execution_placeholders_are_filled_everywhere():
    definition = {"executors": [{"id": "save", "settings": {
        "path": "out/${execution.pipeline_id}/${execution.id}/",
        "tags": ["${execution.id}", 5],
        "keep": "${ENV_VAR}",
    }}]}
    filled = apply_execution_values(definition, "exec_1", "p1")
    settings = filled["executors"][0]["settings"]
    assert settings == {"path": "out/p1/exec_1/", "tags": ["exec_1", 5], "keep": "${ENV_VAR}"}
    assert definition["executors"][0]["settings"]["path"].startswith("out/${")


def test_exclude_executor_removes_it_from_sequence_and_edges():
    definition = {
        "executors": [{"id": "discover"}, {"id": "a"}, {"id": "b"}],
        "execution_sequence": ["discover", "a", "b"],
        "edges": [
            {"from": "discover", "to": "a"},
            {"from": ["discover", "a"], "to": "b"},
            {"from": "a", "to": [{"target": "discover", "condition": "x"}, {"target": "b", "condition": "y"}]},
        ],
    }
    result = exclude_executor(definition, "discover")
    assert [e["id"] for e in result["executors"]] == ["a", "b"]
    assert result["execution_sequence"] == ["a", "b"]
    assert result["edges"] == [
        {"from": ["a"], "to": "b"},
        {"from": "a", "to": [{"target": "b", "condition": "y"}]},
    ]


def test_exclude_unknown_executor_fails_clearly():
    with pytest.raises(PipelineNotRunnableError, match="not part of the pipeline revision"):
        exclude_executor({"executors": [{"id": "a"}]}, "discover")


# region saved sub-pipelines (Contract 10)


def _step(step_id, pipeline_id, **settings):
    return {"id": step_id, "type": "subpipeline", "settings": {"pipeline_id": pipeline_id, **settings}}


def _saved(pipeline_id, executors=None, **overrides):
    executors = executors or [{"id": "save", "type": "writer", "settings": {"path": "out/${execution.id}/${execution.pipeline_id}"}}]
    text = yaml.safe_dump({"pipeline": {"name": f"name-{pipeline_id}", "executors": executors}})
    doc = {"id": pipeline_id, "name": f"name-{pipeline_id}", "enabled": True, "yaml": text, "revision": 7,
           "approved_yaml": text, "approved_revision": 6}
    doc.update(overrides)
    return doc


def _resolve(document, pipelines, approval_required=True):
    return resolve_subpipelines(document, pipelines.get, approval_required, "exec_1", "parent")


def test_references_are_found_everywhere_except_disabled_steps():
    document = {
        "pipeline": {"name": "main", "executors": [
            _step("a", "p-main"),
            {"id": "inline", "type": "sub-pipeline", "settings": {"pipeline": {"name": "x", "executors": [_step("b", "p-inline")]}}},
            _step("off", "p-disabled", enabled="false"),
        ], "subpipelines": [{"name": "n", "executors": [_step("c", "p-nested")]}]},
        "pipelines": [{"name": "sibling", "executors": [_step("d", "p-sibling")]}],
    }
    assert sorted(p for _, p in subpipeline_references(document)) == ["p-inline", "p-main", "p-nested", "p-sibling"]


def test_steps_that_never_run_are_not_searched():
    document = {"pipeline": {"name": "main", "executors": [
        # an inline definition next to pipeline_id never runs
        {"id": "a", "type": "subpipeline", "settings": {
            "pipeline_id": "p1", "pipeline": {"name": "x", "executors": [_step("hidden", "p-hidden")]}}},
        {"id": "off", "type": "subpipeline", "settings": {
            "enabled": False, "pipeline": {"name": "y", "executors": [_step("hidden2", "p-hidden2")]}}},
    ]}}
    assert subpipeline_references(document) == [("a", "p1")]


def test_saved_pipeline_resolves_to_approved_revision_with_parent_execution_values():
    document = {"pipeline": {"name": "main", "executors": [_step("a", "p1")]}}
    pipelines = {"p1": _saved("p1", yaml="pipeline: {name: draft, executors: [{id: d, type: draft}]}")}

    resolved = _resolve(document, pipelines)

    item = resolved["p1"]
    assert (item.revision, item.name) == (6, "name-p1")
    assert item.definition["name"] == "saved_p1"
    assert item.definition["executors"][0]["settings"]["path"] == "out/exec_1/parent"
    resolver = make_pipeline_resolver(resolved)
    assert resolver({"pipeline_id": "p1", "pipeline": "display name"}) == item.definition
    assert resolver({"pipeline": "local"}) is None


def test_current_revision_is_used_when_approval_not_required():
    document = {"pipeline": {"name": "main", "executors": [_step("a", "p1")]}}
    pipelines = {"p1": _saved("p1", approved_yaml=None, approved_revision=None)}

    assert _resolve(document, pipelines, approval_required=False)["p1"].revision == 7


def test_nested_references_are_resolved_recursively():
    document = {"pipeline": {"name": "main", "executors": [_step("a", "p1")]}}
    pipelines = {"p1": _saved("p1", executors=[_step("inner", "p2")]), "p2": _saved("p2")}

    assert sorted(_resolve(document, pipelines)) == ["p1", "p2"]


@pytest.mark.parametrize("pipelines, expected", [
    ({}, "references saved pipeline 'p1', which doesn't exist"),
    ({"p1": _saved("p1", enabled=False)}, "is disabled"),
    ({"p1": _saved("p1", approved_yaml=None, approved_revision=None)}, "has no approved revision"),
    ({"p1": _saved("p1", executors=[{"id": "w", "type": "writer", "settings": {"p": "${inputs.x}"}}])}, "${inputs.x}"),
    ({"p1": _saved("p1", executors=[_step("back", "parent")])}, "reference cycle (parent -> p1 -> parent)"),
])
def test_non_runnable_references_are_rejected(pipelines, expected):
    document = {"pipeline": {"name": "main", "executors": [_step("a", "p1")]}}
    with pytest.raises(PipelineNotRunnableError) as error:
        _resolve(document, pipelines)
    assert error.value.reason == SKIP_SUBPIPELINE
    assert error.value.message.startswith("Sub-pipeline step '")
    assert expected in error.value.message


@pytest.mark.parametrize("pipeline_id", ["${SHARED_PIPELINE}", "${execution.pipeline_id}", 42, "a\nb", "x" * 256])
def test_pipeline_id_must_be_a_literal_id(pipeline_id):
    document = {"pipeline": {"name": "main", "executors": [_step("a", pipeline_id)]}}
    with pytest.raises(PipelineNotRunnableError) as error:
        _resolve(document, {"p1": _saved("p1")})
    assert error.value.reason == SKIP_SUBPIPELINE
    assert "Sub-pipeline step 'a': settings.pipeline_id must be the literal id of a saved pipeline" in error.value.message


def test_referenced_pipeline_must_define_the_sub_pipelines_it_uses_by_name():
    document = {"pipeline": {"name": "main", "executors": [_step("a", "p1")]}}
    uses_child = [{"id": "c", "type": "subpipeline", "settings": {"pipeline": "child"}}]
    pipelines = {"p1": _saved("p1", executors=uses_child)}

    with pytest.raises(PipelineNotRunnableError) as error:
        _resolve(document, pipelines)
    assert error.value.reason == SKIP_SUBPIPELINE
    assert error.value.message.startswith(
        "Sub-pipeline step 'a' references saved pipeline 'p1', which uses sub-pipelines it doesn't define (child)")


@pytest.mark.parametrize("executors", [
    [{"id": "c", "type": "subpipeline", "settings": {"pipeline": {"name": "child", "executors": [{"id": "w", "type": "writer"}]}}}],
    [{"id": "c", "type": "subpipeline", "settings": {"pipeline": "child"}}],  # defined under subpipelines (below)
])
def test_sub_pipelines_defined_by_the_referenced_pipeline_are_accepted(executors):
    document = {"pipeline": {"name": "main", "executors": [_step("a", "p1")]}}
    text = yaml.safe_dump({"pipeline": {"name": "name-p1", "executors": executors,
                                        "subpipelines": [{"name": "child", "executors": [{"id": "w", "type": "writer"}]}]}})
    pipelines = {"p1": _saved("p1", approved_yaml=text)}

    assert list(_resolve(document, pipelines)) == ["p1"]


def test_nesting_is_limited_to_five_levels():
    document = {"pipeline": {"name": "main", "executors": [_step("s", "p1")]}}
    pipelines = {f"p{i}": _saved(f"p{i}", executors=[_step("s", f"p{i + 1}")]) for i in range(1, 5)}
    pipelines["p5"] = _saved("p5")
    assert len(_resolve(document, pipelines)) == 5

    pipelines["p5"] = _saved("p5", executors=[_step("s", "p6")])
    pipelines["p6"] = _saved("p6")
    with pytest.raises(PipelineNotRunnableError, match="more than 5 levels deep"):
        _resolve(document, pipelines)

# endregion
