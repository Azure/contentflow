"""Tests for pipeline graph building: conditional edges, disabled steps, sub-pipelines, edge validation."""

import copy
from typing import Dict, List

import pytest

from contentflow.executors import BaseExecutor, ExecutorRegistry
from contentflow.executors.executor_config import ExecutorConfig, SettingSchema
from contentflow.models import Content, ContentIdentifier
from contentflow.pipeline import PipelineExecutor, PipelineFactory
from contentflow.pipeline.pipeline_factory import PipelineDefinitionError

CALLS: Dict[str, int] = {}


class RecorderExecutor(BaseExecutor):
    """Appends its id to data.trail of every item and counts invocations."""

    async def process_input(self, input, ctx):
        CALLS[self.id] = CALLS.get(self.id, 0) + 1
        for item in input if isinstance(input, list) else [input]:
            item.data.setdefault("trail", []).append(self.id)
        return input


class FailingExecutor(BaseExecutor):
    async def process_input(self, input, ctx):
        raise RuntimeError("boom")


def _registry() -> ExecutorRegistry:
    registry = ExecutorRegistry.load_default_catalog()
    common = {
        "enabled": SettingSchema(type="boolean", title="Enabled", description="", default=True),
        "condition": SettingSchema(type="string", title="Condition", description=""),
        "fail_pipeline_on_error": SettingSchema(type="boolean", title="Fail", description="", default=True),
    }
    for type_id, class_name in (("recorder", "RecorderExecutor"), ("failing", "FailingExecutor")):
        registry.register_executor(ExecutorConfig(
            id=type_id, name=type_id, description=type_id, module_path=__name__, class_name=class_name,
            category="test", version="1", settings_schema=common,
        ))
    return registry


def _item(name: str, kind: str) -> Content:
    return Content(id=ContentIdentifier(canonical_id=name, unique_id=name), data={"kind": kind})


async def _run(definition, items, pipeline_name=None):
    CALLS.clear()
    factory = PipelineFactory.from_pipeline_definition_dict(copy.deepcopy(definition), pipeline_name=pipeline_name)
    factory.executor_registry = _registry()
    executor = PipelineExecutor(factory=factory, pipeline_name=factory.main_pipeline_name)
    async with executor:
        result = await executor.execute(items)
    assert result.status.value == "completed", result.error
    return result


def _rec(executor_id: str, **settings) -> dict:
    return {"id": executor_id, "type": "recorder", "settings": settings}


def _trails(result) -> Dict[str, List[str]]:
    items = result.content if isinstance(result.content, list) else [result.content]
    return {item.id.canonical_id: item.data.get("trail", []) for item in items}


# ---------------------------------------------------------------------------
# Conditional edges
# ---------------------------------------------------------------------------

ROUTING = {
    "name": "routing",
    "executors": [_rec("start"), _rec("pdf"), _rec("other"), {"id": "merge", "type": "fan_in_aggregator"}, _rec("end")],
    "edges": [
        {"from": "start", "to": [
            {"target": "pdf", "condition": "data.kind == 'pdf'"},
            {"target": "other", "default": True},
        ]},
        {"from": ["pdf", "other"], "to": "merge", "type": "join"},
        {"from": "merge", "to": "end"},
    ],
}


async def test_conditional_edges_route_each_item():
    result = await _run(ROUTING, [_item("a.pdf", "pdf"), _item("b.docx", "docx")])
    assert _trails(result) == {"a.pdf": ["start", "pdf", "end"], "b.docx": ["start", "other", "end"]}
    assert CALLS["end"] == 1


async def test_conditional_branch_without_items_still_joins():
    result = await _run(ROUTING, [_item("a.pdf", "pdf")])
    assert _trails(result) == {"a.pdf": ["start", "pdf", "end"]}
    assert CALLS["end"] == 1


async def test_edge_level_condition():
    definition = {
        "name": "edge-condition",
        "executors": [_rec("start"), _rec("pdf_only")],
        "edges": [{"from": "start", "to": "pdf_only", "condition": "data.kind in ['pdf']"}],
    }
    result = await _run(definition, [_item("a.pdf", "pdf"), _item("b.docx", "docx")])
    assert _trails(result) == {"a.pdf": ["start", "pdf_only"]}


@pytest.mark.parametrize(
    "edge, message",
    [
        ({"from": "a", "to": "b", "type": "conditonal"}, "unknown edge type"),
        ({"from": "a", "to": ["b", "c"], "type": "sequential"}, "requires type: parallel"),
        ({"from": "a", "to": "b", "condition": "data.x =="}, "invalid condition"),
        ({"from": ["a", "b"], "to": "c", "condition": "data.x == 1"}, "not supported on join"),
    ],
)
async def test_invalid_edges_raise(edge, message):
    definition = {"name": "bad", "executors": [_rec("a"), _rec("b"), _rec("c")], "edges": [edge]}
    factory = PipelineFactory.from_pipeline_definition_dict(definition)
    factory.executor_registry = _registry()
    with pytest.raises(PipelineDefinitionError, match=message):
        await factory.create_pipeline("bad")


# ---------------------------------------------------------------------------
# Disabled steps are bypassed
# ---------------------------------------------------------------------------

async def test_disabled_middle_step_in_sequence_is_bypassed():
    definition = {
        "name": "seq",
        "executors": [_rec("a"), _rec("b", enabled=False), _rec("c")],
        "execution_sequence": ["a", "b", "c"],
    }
    result = await _run(definition, [_item("x", "pdf")])
    assert _trails(result) == {"x": ["a", "c"]}


async def test_disabled_first_step_and_edges_are_bypassed():
    definition = {
        "name": "edges",
        "executors": [_rec("a", enabled=False), _rec("b"), _rec("c", enabled=False), _rec("d")],
        "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "c"}, {"from": "c", "to": "d"}],
    }
    result = await _run(definition, [_item("x", "pdf")])
    assert _trails(result) == {"x": ["b", "d"]}


async def test_disabled_join_member_is_replaced_by_its_predecessor():
    definition = {
        "name": "join",
        "executors": [_rec("start"), _rec("left"), _rec("right", enabled=False),
                      {"id": "merge", "type": "fan_in_aggregator"}, _rec("end")],
        "edges": [
            {"from": "start", "to": ["left", "right"], "type": "parallel"},
            {"from": ["left", "right"], "to": "merge", "type": "join"},
            {"from": "merge", "to": "end"},
        ],
    }
    result = await _run(definition, [_item("x", "pdf")])
    assert _trails(result) == {"x": ["start", "left", "end"]}


# ---------------------------------------------------------------------------
# Error handling defaults
# ---------------------------------------------------------------------------

async def test_fail_pipeline_on_error_defaults_to_true():
    executor = FailingExecutor(id="f")
    assert executor.fail_pipeline_on_error is True


async def test_non_fatal_executor_error_is_recorded_on_items():
    definition = {
        "name": "non-fatal",
        "executors": [{"id": "f", "type": "failing", "settings": {"fail_pipeline_on_error": False}}, _rec("after")],
        "execution_sequence": ["f", "after"],
    }
    result = await _run(definition, [_item("x", "pdf")])
    item = result.content[0]
    assert item.get_status() == "failed"
    assert item.data["trail"] == ["after"]


# ---------------------------------------------------------------------------
# Sub-pipelines
# ---------------------------------------------------------------------------

SUB_STEPS = {"executors": [_rec("s1"), _rec("s2"), _rec("s3")], "execution_sequence": ["s1", "s2", "s3"]}


async def test_nested_subpipeline_runs_through_definition_dict_and_next_step_runs_once():
    definition = {
        "name": "main",
        "subpipelines": [dict(SUB_STEPS, name="per_doc")],
        "executors": [_rec("before"), {"id": "sub", "type": "subpipeline", "settings": {"pipeline": "per_doc"}},
                      _rec("after")],
        "execution_sequence": ["before", "sub", "after"],
    }
    result = await _run(definition, [_item("x", "pdf")])
    assert _trails(result) == {"x": ["before", "s1", "s2", "s3", "after"]}
    assert CALLS["after"] == 1


async def test_pipelines_document_with_alias_type_selects_the_root_pipeline():
    document = {
        "pipelines": [
            dict(SUB_STEPS, name="per_doc"),
            {
                "name": "main",
                "executors": [{"id": "sub", "type": "sub-pipeline", "settings": {"pipeline": "per_doc"}}, _rec("after")],
                "execution_sequence": ["sub", "after"],
            },
        ]
    }
    result = await _run(document, [_item("x", "pdf")])
    assert _trails(result) == {"x": ["s1", "s2", "s3", "after"]}


async def test_inline_subpipeline_definition():
    definition = {
        "name": "main",
        "executors": [{"id": "sub", "type": "subpipeline", "settings": {"pipeline": SUB_STEPS}}, _rec("after")],
        "execution_sequence": ["sub", "after"],
    }
    result = await _run(definition, [_item("x", "pdf")])
    assert _trails(result) == {"x": ["s1", "s2", "s3", "after"]}


async def test_unknown_subpipeline_raises_clear_error():
    definition = {
        "name": "main",
        "executors": [{"id": "sub", "type": "subpipeline", "settings": {"pipeline": "nope"}}],
        "execution_sequence": ["sub"],
    }
    factory = PipelineFactory.from_pipeline_definition_dict(definition)
    with pytest.raises(PipelineDefinitionError, match="not defined"):
        await factory.create_pipeline("main")


# ---------------------------------------------------------------------------
# for_each_content honours step enabled/condition
# ---------------------------------------------------------------------------

async def test_for_each_steps_honour_enabled_and_condition():
    from contentflow.executors.for_each_content import ForEachContentExecutor

    executor = ForEachContentExecutor(id="each", settings={"steps": [
        {"id": "always", "type": "pass_through"},
        {"id": "disabled", "type": "field_mapper", "settings": {"enabled": False}},  # would fail: no mappings
        {"id": "pdf_only", "type": "pass_through", "settings": {"condition": "data.kind == 'pdf'"}},
    ]})
    items = [_item("a.pdf", "pdf"), _item("b.docx", "docx")]
    result = await executor.process_input(items, ctx=None)
    logs = {item.id.canonical_id: [(log.executor_id, log.status) for log in item.executor_logs] for item in result}
    assert ("each.pdf_only", "completed") in logs["a.pdf"]
    assert ("each.pdf_only", "skipped") in logs["b.docx"]
    assert not any(log[0] == "each.disabled" for entries in logs.values() for log in entries)
    assert all(item.get_status() == "completed" for item in result)


class SourceExecutor(BaseExecutor):
    """Creates an item when started with an empty batch (like web_scraper or blob discovery)."""

    async def process_input(self, input, ctx):
        return list(input) + [_item("generated", "pdf")]


async def test_source_executor_runs_on_an_empty_start_batch():
    registry = _registry()
    registry.register_executor(ExecutorConfig(
        id="source", name="source", description="source", module_path=__name__, class_name="SourceExecutor",
        category="test", version="1",
    ))
    definition = {"name": "src", "executors": [{"id": "src", "type": "source"}, _rec("next")],
                  "execution_sequence": ["src", "next"]}
    factory = PipelineFactory.from_pipeline_definition_dict(definition)
    factory.executor_registry = registry
    async with PipelineExecutor(factory=factory, pipeline_name="src") as executor:
        result = await executor.execute([])
    assert _trails(result) == {"generated": ["next"]}


def test_nested_field_paths_index_into_lists():
    executor = RecorderExecutor(id="r")
    item = Content(id=ContentIdentifier(canonical_id="x", unique_id="x"),
                   data={"tables": [{"rows": [1]}, {"rows": [2, 3]}]})
    assert executor.try_extract_nested_field_from_content(item, "tables.1.rows") == [2, 3]
    assert executor.try_extract_nested_field_from_content(item, "tables.5.rows") is None


async def test_edges_to_undefined_executors_are_skipped():
    definition = {"name": "stale", "executors": [_rec("a"), _rec("b")],
                  "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "removed_node"}]}
    result = await _run(definition, [_item("x", "pdf")])
    assert _trails(result) == {"x": ["a", "b"]}


@pytest.mark.parametrize("fatal, expected_status", [(True, "failed"), (False, "completed")])
async def test_failing_subpipeline_follows_fail_pipeline_on_error(fatal, expected_status):
    definition = {
        "name": "main",
        "subpipelines": [{"name": "broken", "executors": [{"id": "f", "type": "failing"}], "execution_sequence": ["f"]}],
        "executors": [{"id": "sub", "type": "subpipeline",
                       "settings": {"pipeline": "broken", "fail_pipeline_on_error": fatal}}, _rec("after")],
        "execution_sequence": ["sub", "after"],
    }
    factory = PipelineFactory.from_pipeline_definition_dict(definition)
    factory.executor_registry = _registry()
    async with PipelineExecutor(factory=factory, pipeline_name="main") as executor:
        result = await executor.execute([_item("x", "pdf")])
    assert result.status.value == expected_status
    if not fatal:
        assert result.content[0].get_status() == "failed"


# ---------------------------------------------------------------------------
# Saved-pipeline references (settings.pipeline_id) — contract 10
# ---------------------------------------------------------------------------

def _saved_step(pipeline_id: str, display: str = None) -> dict:
    settings = {"pipeline_id": pipeline_id}
    if display is not None:
        settings["pipeline"] = display
    return {"id": f"sub_{pipeline_id}", "type": "subpipeline", "settings": settings}


async def _run_with_resolver(definition, resolver, items):
    CALLS.clear()
    factory = PipelineFactory.from_pipeline_definition_dict(copy.deepcopy(definition), pipeline_resolver=resolver)
    factory.executor_registry = _registry()
    async with PipelineExecutor(factory=factory, pipeline_name=factory.main_pipeline_name) as executor:
        return await executor.execute(items)


async def test_pipeline_id_is_resolved_first_and_registered_under_its_own_name():
    calls = []

    async def resolver(settings):
        calls.append(settings["pipeline_id"])
        return dict(SUB_STEPS, name=f"saved_{settings['pipeline_id']}")

    definition = {
        "name": "main",
        # A document pipeline with the display name must NOT be used: pipeline_id is authoritative
        "subpipelines": [{"name": "Shared extraction", "executors": [_rec("wrong")], "execution_sequence": ["wrong"]}],
        "executors": [_saved_step("p42", display="Shared extraction"), _rec("after")],
        "execution_sequence": ["sub_p42", "after"],
    }
    result = await _run_with_resolver(definition, resolver, [_item("x", "pdf")])
    assert result.status.value == "completed", result.error
    assert _trails(result) == {"x": ["s1", "s2", "s3", "after"]}
    assert set(calls) == {"p42"}
    assert "wrong" not in CALLS


async def test_pipeline_id_without_pipeline_name_works_with_resolver():
    def resolver(settings):
        return dict(SUB_STEPS, name="saved_p1")

    definition = {"name": "main", "executors": [_saved_step("p1")], "execution_sequence": ["sub_p1"]}
    result = await _run_with_resolver(definition, resolver, [_item("x", "pdf")])
    assert _trails(result) == {"x": ["s1", "s2", "s3"]}


async def test_pipeline_id_without_resolver_fails_the_build():
    definition = {"name": "main", "executors": [_saved_step("p1", display="Shared")],
                  "subpipelines": [{"name": "Shared", "executors": [_rec("a")], "execution_sequence": ["a"]}],
                  "execution_sequence": ["sub_p1"]}
    factory = PipelineFactory.from_pipeline_definition_dict(definition)
    factory.executor_registry = _registry()
    with pytest.raises(PipelineDefinitionError, match="resolved by the API/worker"):
        await factory.create_pipeline("main")


async def test_unresolvable_pipeline_id_fails_the_build():
    definition = {"name": "main", "executors": [_saved_step("gone")], "execution_sequence": ["sub_gone"]}
    factory = PipelineFactory.from_pipeline_definition_dict(definition, pipeline_resolver=lambda settings: None)
    factory.executor_registry = _registry()
    with pytest.raises(PipelineDefinitionError, match="could not be resolved"):
        await factory.create_pipeline("main")


async def test_saved_pipeline_cycle_is_rejected():
    saved = {
        "a": {"name": "saved_a", "executors": [_saved_step("b")], "execution_sequence": ["sub_b"]},
        "b": {"name": "saved_b", "executors": [_saved_step("a")], "execution_sequence": ["sub_a"]},
    }
    definition = {"name": "main", "executors": [_saved_step("a")], "execution_sequence": ["sub_a"]}
    factory = PipelineFactory.from_pipeline_definition_dict(
        definition, pipeline_resolver=lambda settings: copy.deepcopy(saved[settings["pipeline_id"]]))
    factory.executor_registry = _registry()
    with pytest.raises(PipelineDefinitionError, match="cycle"):
        await factory.create_pipeline("main")


def test_validation_of_pipeline_id_references():
    definition = {"name": "main", "executors": [_saved_step("p1")], "execution_sequence": ["sub_p1"]}
    without = PipelineFactory.from_pipeline_definition_dict(definition).validate_pipeline_executors("main")
    assert not without["valid"] and "resolved by the API/worker" in without["errors"][0]
    with_resolver = PipelineFactory.from_pipeline_definition_dict(
        definition, pipeline_resolver=lambda settings: None).validate_pipeline_executors("main")
    assert with_resolver["valid"], with_resolver


async def test_single_executor_pipeline_needs_no_sequence():
    definition = {"name": "one-step", "executors": [_rec("only")]}
    result = await _run(definition, [_item("x", "pdf")])
    assert _trails(result) == {"x": ["only"]}
    validation = PipelineFactory.from_pipeline_definition_dict(definition).validate_pipeline_executors("one-step")
    assert not [e for e in validation["errors"] if "execution_sequence" in e]


async def test_single_executor_saved_subpipeline_needs_no_sequence():
    definition = {"name": "main", "executors": [_saved_step("p1"), _rec("after")], "execution_sequence": ["sub_p1", "after"]}
    result = await _run_with_resolver(
        definition, lambda settings: {"name": "saved_p1", "executors": [_rec("inner")]}, [_item("x", "pdf")])
    assert _trails(result) == {"x": ["inner", "after"]}


async def test_two_executors_still_need_a_sequence_or_edges():
    definition = {"name": "two", "executors": [_rec("a"), _rec("b")]}
    factory = PipelineFactory.from_pipeline_definition_dict(definition)
    factory.executor_registry = _registry()
    with pytest.raises(PipelineDefinitionError, match="needs an execution_sequence or edges"):
        await factory.create_pipeline("two")
