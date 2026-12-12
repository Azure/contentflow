"""Sibling pipelines and saved-pipeline references of subpipeline steps (contract 10)."""

import pytest
import yaml

from app.core.auth import Role
from app.models import ExecutorCatalogDefinition
from app.services.pipeline_definition import PipelineDefinitionError, make_saved_pipeline_resolver

OPERATOR = "aaaaaaaa-0000-0000-0000-00000000e003"
SIMPLE = {"name": "leaf", "executors": [{"id": "pass", "type": "pass_through"}], "execution_sequence": ["pass"]}


def _yaml(definition: dict) -> str:
    return yaml.safe_dump({"pipeline": definition}, sort_keys=False)


def _ref_step(pipeline_id: str, step_id: str = None, **settings) -> dict:
    return {"id": step_id or f"use_{pipeline_id}", "type": "subpipeline",
            "settings": {"pipeline": f"Display {pipeline_id}", "pipeline_id": pipeline_id, **settings}}


def _definition(name: str, *steps: dict) -> dict:
    steps = list(steps) or [{"id": "pass", "type": "pass_through"}]
    return {"name": name, "executors": steps, "execution_sequence": [s["id"] for s in steps]}


@pytest.fixture
def stored(cosmos):
    """Store a pipeline directly (approved revision 1 unless stated otherwise)."""

    def _store(pipeline_id: str, definition: dict = None, approved: bool = True, enabled: bool = True,
               draft: dict = None, revision: int = 1) -> dict:
        approved_yaml = _yaml(definition or dict(SIMPLE, name=pipeline_id))
        doc = {"id": pipeline_id, "name": f"name-{pipeline_id}", "yaml": _yaml(draft) if draft else approved_yaml,
               "enabled": enabled, "revision": revision + (1 if draft else 0),
               "approved_yaml": approved_yaml if approved else None, "approved_revision": revision if approved else None}
        cosmos.data.setdefault("pipelines", {})[pipeline_id] = doc
        return doc
    return _store


def _execute(client, auth, pipeline_id, parameters=None):
    return client.post(f"/api/pipelines/{pipeline_id}/execute", headers=auth(Role.OPERATOR, oid=OPERATOR),
                       json={"inputs": {"content": [], "parameters": parameters or {}}})


# region sibling pipelines

SIBLINGS_YAML = """
pipelines:
  - name: helper
    executors:
      - id: tag
        type: field_mapper
        settings:
          mappings: '{"a": "${inputs.region}"}'
    execution_sequence: [tag]
  - name: main
    executors:
      - id: use_helper
        type: subpipeline
        settings:
          pipeline: helper
      - id: out
        type: pass_through
        settings:
          label: "${inputs.label}"
    execution_sequence: [use_helper, out]
"""


def test_sibling_parameters_are_declared_and_required(client, auth, cosmos):
    cosmos.data.setdefault("pipelines", {})["main"] = {
        "id": "main", "name": "main", "yaml": SIBLINGS_YAML, "revision": 1,
        "approved_yaml": SIBLINGS_YAML, "approved_revision": 1}
    assert client.get("/api/pipelines/main", headers=auth(Role.READER)).json()["declared_parameters"] == ["label", "region"]

    missing = _execute(client, auth, "main", {"label": "x"})
    assert missing.status_code == 400 and "region" in missing.json()["detail"]
    accepted = _execute(client, auth, "main", {"label": "x", "region": "eu"})
    assert accepted.status_code == 202, accepted.text

# endregion

# region saved-pipeline references: resolution at execute time

def test_saved_reference_is_resolved_and_frozen(client, auth, cosmos, stored):
    stored("shared", draft=dict(SIMPLE, name="shared-draft"), revision=4)
    stored("main", _definition("main", _ref_step("shared")))

    response = _execute(client, auth, "main")
    assert response.status_code == 202, response.text
    execution_id = response.json()["execution_id"]
    record = cosmos.data["pipeline_executions"][execution_id]
    assert record["subpipeline_snapshots"] == {
        "shared": {"name": "name-shared", "revision": 4, "yaml": cosmos.data["pipelines"]["shared"]["approved_yaml"]}}

    operator = auth(Role.OPERATOR, oid=OPERATOR)
    public = client.get(f"/api/pipelines/executions/{execution_id}", headers=operator).json()
    assert public["subpipelines"] == [{"pipeline_id": "shared", "name": "name-shared", "revision": 4}]
    assert "subpipeline_snapshots" not in public
    history = client.get("/api/pipelines/main/executions", headers=operator).json()
    assert "subpipeline_snapshots" not in history[0] and history[0]["subpipelines"][0]["revision"] == 4


def test_current_revision_is_used_when_approval_is_not_required(client, auth, cosmos, stored, monkeypatch):
    from app.settings import get_settings
    monkeypatch.setattr(get_settings(), "PIPELINE_APPROVAL_REQUIRED", False)
    stored("shared", approved=False, draft=dict(SIMPLE, name="shared-draft"), revision=1)
    stored("main", _definition("main", _ref_step("shared")), approved=False)

    execution_id = _execute(client, auth, "main").json()["execution_id"]
    snapshot = cosmos.data["pipeline_executions"][execution_id]["subpipeline_snapshots"]["shared"]
    assert snapshot["revision"] == 2 and "shared-draft" in snapshot["yaml"]


def test_nested_references_in_inline_nested_and_sibling_pipelines_are_resolved(client, auth, cosmos, stored):
    stored("deep")
    stored("level1", _definition("level1", _ref_step("deep")))
    stored("inline_target")
    stored("nested_target")
    stored("sibling_target")
    inline_step = {"id": "inline", "type": "subpipeline",
                   "settings": {"pipeline": _definition("inline-def", _ref_step("inline_target"))}}
    main = dict(_definition("main", _ref_step("level1"), inline_step),
                subpipelines=[_definition("nested", _ref_step("nested_target"))])
    document = {"pipelines": [main, _definition("sibling", _ref_step("sibling_target"))]}
    text = yaml.safe_dump(document, sort_keys=False)
    cosmos.data["pipelines"]["main"] = {"id": "main", "name": "main", "yaml": text, "revision": 1,
                                        "approved_yaml": text, "approved_revision": 1}

    response = _execute(client, auth, "main")
    assert response.status_code == 202, response.text
    snapshots = cosmos.data["pipeline_executions"][response.json()["execution_id"]]["subpipeline_snapshots"]
    assert set(snapshots) == {"level1", "deep", "inline_target", "nested_target", "sibling_target"}


def test_disabled_steps_are_not_resolved(client, auth, stored):
    stored("main", _definition("main", _ref_step("missing", enabled=False), {"id": "p", "type": "pass_through"}))
    assert _execute(client, auth, "main").status_code == 202


@pytest.mark.parametrize("setup, message", [
    (lambda s: None, "references pipeline 'shared', which does not exist"),
    (lambda s: s("shared", enabled=False), "('name-shared'), which is disabled"),
    (lambda s: s("shared", approved=False), "('name-shared'), which has no approved revision"),
    (lambda s: s("shared", _definition("x", {"id": "p", "type": "pass_through", "settings": {"v": "${inputs.v}"}})),
     "declares input parameters (${inputs.v})"),
    (lambda s: s("shared", _definition("x", {"id": "u", "type": "subpipeline", "settings": {"pipeline": "elsewhere"}})),
     "uses sub-pipelines it doesn't define (elsewhere)"),
])
def test_unrunnable_references_are_rejected(client, auth, stored, setup, message):
    setup(stored)
    stored("main", _definition("main", _ref_step("shared")))
    response = _execute(client, auth, "main")
    assert response.status_code == 400
    assert "Sub-pipeline step 'use_shared'" in response.json()["detail"]
    assert message in response.json()["detail"]


def test_execution_allowlist_applies_to_referenced_pipelines(client, auth, stored, monkeypatch):
    from app.settings import get_settings
    stored("shared")
    stored("deep")
    stored("level1", _definition("level1", _ref_step("deep")))
    stored("main", _definition("main", _ref_step("shared"), _ref_step("level1")))

    monkeypatch.setattr(get_settings(), "EXECUTION_ALLOWED_PIPELINES", ["main"])
    response = _execute(client, auth, "main")
    assert response.status_code == 400
    assert response.json()["detail"] == ("Sub-pipeline step 'use_shared' references pipeline 'shared', which is not "
                                         "allowed by EXECUTION_ALLOWED_PIPELINES")

    monkeypatch.setattr(get_settings(), "EXECUTION_ALLOWED_PIPELINES", ["main", "shared", "name-level1"])
    nested = _execute(client, auth, "main")
    assert nested.status_code == 400 and "'deep', which is not allowed" in nested.json()["detail"]

    monkeypatch.setattr(get_settings(), "EXECUTION_ALLOWED_PIPELINES", ["main", "shared", "name-level1", "deep"])
    assert _execute(client, auth, "main").status_code == 202


def test_referenced_pipeline_may_define_its_own_nested_subpipelines(client, auth, stored):
    nested = dict(_definition("x", {"id": "u", "type": "subpipeline", "settings": {"pipeline": "inner"}}),
                  subpipelines=[dict(SIMPLE, name="inner")])
    stored("shared", nested)
    stored("main", _definition("main", _ref_step("shared")))
    assert _execute(client, auth, "main").status_code == 202


@pytest.mark.parametrize("pipeline_id", ["${inputs.target}", "${OTHER}", "", 42, "x" * 300])
def test_pipeline_id_must_be_a_literal_id(client, auth, stored, pipeline_id):
    step = {"id": "dyn", "type": "subpipeline", "settings": {"pipeline": "x", "pipeline_id": pipeline_id}}
    stored("main", _definition("main", step))
    response = _execute(client, auth, "main", {"target": "shared"} if pipeline_id == "${inputs.target}" else None)
    if pipeline_id == "":
        assert response.status_code == 202  # an empty pipeline_id is no reference
    else:
        assert response.status_code == 400
        assert "must be the literal id of a saved pipeline" in response.json()["detail"]


def test_cycles_are_rejected(client, auth, stored):
    stored("a", _definition("a", _ref_step("b")))
    stored("b", _definition("b", _ref_step("a")))
    stored("main", _definition("main", _ref_step("a")))
    response = _execute(client, auth, "main")
    assert response.status_code == 400
    assert "cycle: main -> a -> b -> a" in response.json()["detail"]

    stored("self", _definition("self", _ref_step("main")))
    stored("main", _definition("main", _ref_step("self")))
    assert "cycle: main -> self -> main" in _execute(client, auth, "main").json()["detail"]


def _chain(stored, length: int) -> None:
    for i in range(1, length + 1):
        stored(f"p{i}", _definition(f"p{i}", _ref_step(f"p{i + 1}")) if i < length else None)


def test_references_may_nest_five_levels(client, auth, stored):
    _chain(stored, 5)
    stored("main", _definition("main", _ref_step("p1")))
    assert _execute(client, auth, "main").status_code == 202


def test_references_nested_deeper_than_five_levels_are_rejected(client, auth, stored):
    _chain(stored, 6)
    stored("main", _definition("main", _ref_step("p1")))
    response = _execute(client, auth, "main")
    assert response.status_code == 400
    assert "more than 5 levels deep: main -> p1 -> p2 -> p3 -> p4 -> p5 -> p6" in response.json()["detail"]


def test_depth_is_checked_for_pipelines_reached_again_at_a_deeper_level(client, auth, stored):
    _chain(stored, 3)  # p1 -> p2 -> p3 (height 3)
    stored("x1", _definition("x1", _ref_step("x2")))
    stored("x2", _definition("x2", _ref_step("x3")))
    stored("x3", _definition("x3", _ref_step("p1")))  # p1 again, now at level 4: 4 + 3 - 1 > 5
    stored("main", _definition("main", _ref_step("p1"), _ref_step("x1")))
    response = _execute(client, auth, "main")
    assert response.status_code == 400 and "more than 5 levels deep" in response.json()["detail"]

# endregion

# region runtime resolver


def test_runtime_resolver_serves_frozen_snapshots_only():
    snapshot_yaml = _yaml(_definition("orig", {"id": "w", "type": "pass_through",
                                                "settings": {"prefix": "runs/${execution.id}/${execution.pipeline_id}"}}))
    resolve = make_saved_pipeline_resolver({"shared": {"name": "orig", "revision": 2, "yaml": snapshot_yaml}},
                                           "exec_parent", "parent_pipeline")
    definition = resolve({"pipeline": "Shared", "pipeline_id": "shared"})
    assert definition["name"] == "saved_shared"
    assert definition["executors"][0]["settings"]["prefix"] == "runs/exec_parent/parent_pipeline"
    assert resolve({"pipeline": "sibling"}) is None
    with pytest.raises(PipelineDefinitionError, match="was not resolved when the execution was accepted"):
        resolve({"pipeline_id": "unknown"})

# endregion

# region executor catalog settings schema


def test_catalog_settings_schema_accepts_list_defaults():
    definition = ExecutorCatalogDefinition(
        id="x", name="X", description="d", module_path="m", class_name="C", category="c",
        settings_schema={"separators": {"type": "array", "title": "Separators", "default": ["\n\n", "\n", " "]}})
    assert definition.settings_schema["separators"].default == ["\n\n", "\n", " "]

# endregion
