"""W1/W2: which definition a vault may run, and how placeholders are handled."""
import pytest

from app.pipeline_definition import (
    SKIP_DISABLED,
    SKIP_NOT_APPROVED,
    SKIP_PARAMETERS,
    PipelineNotRunnableError,
    apply_execution_values,
    exclude_executor,
    select_runnable_definition,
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
