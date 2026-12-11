"""Pipeline governance and execution contract tests (report F-01, F-05, F-07, F-11, F-15)."""

import pytest
import yaml

from app.core.auth import Role
from contentflow.utils import REDACTED

AUTHOR = "aaaaaaaa-0000-0000-0000-00000000a001"
APPROVER = "aaaaaaaa-0000-0000-0000-00000000a002"
OPERATOR = "aaaaaaaa-0000-0000-0000-00000000a003"
OTHER_OPERATOR = "aaaaaaaa-0000-0000-0000-00000000a004"
READER = "aaaaaaaa-0000-0000-0000-00000000a005"

PIPELINE_YAML = """
pipeline:
  name: documents
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_storage_account_key: "${keyvault:storage-key}"
        label: "${inputs.label}"
    - id: write
      type: azure_blob_output
      settings:
        path_template: "runs/${execution.id}/"
  execution_sequence: [retrieve, write]
"""

BLOB_ITEM = {"id": {"source_type": "azure_blob", "container": "content", "path": "inbox/a.pdf"}}


@pytest.fixture
def save(client, auth):
    def _save(yaml_text=PIPELINE_YAML, name="documents", pipeline_id=None, oid=AUTHOR, **extra):
        body = {"name": name, "yaml": yaml_text, **extra}
        if pipeline_id:
            body["id"] = pipeline_id
        return client.post("/api/pipelines/", headers=auth(Role.AUTHOR, oid=oid), json=body)
    return _save


@pytest.fixture
def approved_pipeline(client, auth, save):
    pipeline = save().json()
    response = client.post(f"/api/pipelines/{pipeline['id']}/approve", headers=auth(Role.APPROVER, oid=APPROVER),
                           json={"revision": pipeline["revision"]})
    assert response.status_code == 200, response.text
    return response.json()


def _execute(client, auth, pipeline_id, inputs=None, oid=OPERATOR, **headers):
    return client.post(f"/api/pipelines/{pipeline_id}/execute", headers={**auth(Role.OPERATOR, oid=oid), **headers},
                       json={"inputs": inputs if inputs is not None else {"content": [BLOB_ITEM], "parameters": {"label": "x"}}})


# region secret policy (F-05 / F-08)

def test_literal_credentials_are_rejected_on_save(save):
    literal = PIPELINE_YAML.replace('"${keyvault:storage-key}"', '"c2VjcmV0LWtleQ=="')
    response = save(literal)
    assert response.status_code == 400
    assert "blob_storage_account_key" in response.json()["detail"]
    assert "c2VjcmV0LWtleQ" not in response.text


def test_literal_credentials_in_visual_nodes_are_rejected(save):
    response = save(nodes=[{"id": "n1", "data": {"settings": {"api_key": "sk-live"}}}])
    assert response.status_code == 400


def test_legacy_literal_credentials_are_redacted_on_read(client, auth, cosmos):
    legacy_yaml = PIPELINE_YAML.replace('"${keyvault:storage-key}"', '"legacy-literal-key"')
    cosmos.data.setdefault("pipelines", {})["legacy"] = {
        "id": "legacy", "name": "legacy", "yaml": legacy_yaml,
        "nodes": [{"data": {"settings": {"api_key": "legacy-node-key"}}}],
    }
    for path in ("/api/pipelines/", "/api/pipelines/legacy"):
        response = client.get(path, headers=auth(Role.READER))
        assert response.status_code == 200
        assert "legacy-literal-key" not in response.text and "legacy-node-key" not in response.text
    pipeline = client.get("/api/pipelines/legacy", headers=auth(Role.READER)).json()
    settings = yaml.safe_load(pipeline["yaml"])["pipeline"]["executors"][0]["settings"]
    assert settings["blob_storage_account_key"] == REDACTED
    assert settings["blob_storage_account"] == "${BLOB_STORAGE_ACCOUNT_NAME}"


def test_invalid_yaml_is_rejected(save):
    assert save("pipeline: [unterminated").status_code == 400
    assert save("pipeline:\n  name: x\n").status_code == 400

# endregion

# region revisions and approval (F-07)

def test_revision_and_caller_are_recorded(save):
    created = save().json()
    assert created["revision"] == 1 and created["approval_status"] == "draft"
    assert created["created_by"] == AUTHOR and created["caller"]["object_id"] == AUTHOR

    unchanged = save(pipeline_id=created["id"], description="metadata only").json()
    assert unchanged["revision"] == 1

    changed = save(PIPELINE_YAML.replace("documents", "documents-v2"), pipeline_id=created["id"]).json()
    assert changed["revision"] == 2 and changed["approval_status"] == "draft"


def test_callers_cannot_set_identity_or_approval_fields(save):
    created = save(created_by="someone-else").json()
    assert created["created_by"] == AUTHOR
    again = save(pipeline_id=created["id"], approval_status="approved", approved_yaml="evil").json()
    assert again["approval_status"] == "draft" and again["approved_yaml"] is None


def test_author_cannot_approve_own_revision(client, auth, save):
    pipeline = save(oid=AUTHOR).json()
    response = client.post(f"/api/pipelines/{pipeline['id']}/approve",
                           headers=auth(Role.APPROVER, Role.AUTHOR, oid=AUTHOR), json={"revision": 1})
    assert response.status_code == 403
    assert "Separation of duties" in response.json()["detail"]


def test_approval_of_stale_revision_is_rejected(client, auth, save):
    pipeline = save().json()
    save(PIPELINE_YAML.replace("documents", "documents-v2"), pipeline_id=pipeline["id"])
    response = client.post(f"/api/pipelines/{pipeline['id']}/approve", headers=auth(Role.APPROVER, oid=APPROVER),
                           json={"revision": 1})
    assert response.status_code == 409


def test_execution_requires_an_approved_revision(client, auth, save):
    pipeline = save().json()
    assert _execute(client, auth, pipeline["id"]).status_code == 409


def test_execution_uses_the_approved_snapshot_after_later_edits(client, auth, save, approved_pipeline, cosmos):
    save(PIPELINE_YAML.replace('label: "${inputs.label}"', 'label: "edited"'), pipeline_id=approved_pipeline["id"])
    response = _execute(client, auth, approved_pipeline["id"])
    assert response.status_code == 202
    record = cosmos.data["pipeline_executions"][response.json()["execution_id"]]
    assert record["pipeline_revision"] == 1
    assert record["pipeline_snapshot"] == approved_pipeline["approved_yaml"] == PIPELINE_YAML

# endregion

# region execution contract (F-01 / F-15 / F-11)

def test_execute_returns_202_with_location_and_retry_after(client, auth, approved_pipeline, cosmos):
    response = _execute(client, auth, approved_pipeline["id"])
    assert response.status_code == 202
    body = response.json()
    assert response.headers["location"] == body["status_url"] == f"/api/pipelines/executions/{body['execution_id']}"
    assert int(response.headers["retry-after"]) > 0
    assert body["status"] == "pending"

    record = cosmos.data["pipeline_executions"][body["execution_id"]]
    assert record["inputs"]["content"][0]["id"]["path"] == "inbox/a.pdf"
    assert record["inputs"]["parameters"] == {"label": "x"}
    assert record["caller"]["object_id"] == OPERATOR
    assert record["created_by"] == OPERATOR

    status = client.get(response.headers["location"], headers=auth(Role.OPERATOR, oid=OPERATOR))
    assert status.status_code == 200
    assert "pipeline_snapshot" not in status.json() and "request_sha256" not in status.json()
    assert status.headers["retry-after"]


def test_completed_execution_returns_terminal_result(client, auth, approved_pipeline, cosmos):
    execution_id = _execute(client, auth, approved_pipeline["id"]).json()["execution_id"]
    cosmos.data["pipeline_executions"][execution_id].update({
        "status": "completed",
        "outputs": {"content_count": 1, "content": [{"id": {"canonical_id": "inbox/a.pdf"}}]},
        "result_artifact": {"url": "https://acct.blob.core.windows.net/content/executions/x/result.json",
                            "container": "content", "blob_path": f"executions/{execution_id}/result.json",
                            "etag": "0x1", "version_id": None, "size_bytes": 10, "sha256": "ab",
                            "created_at": "2026-12-07T00:00:00Z"},
    })
    body = client.get(f"/api/pipelines/executions/{execution_id}", headers=auth(Role.OPERATOR, oid=OPERATOR)).json()
    assert body["status"] == "completed"
    assert body["outputs"]["content_count"] == 1
    assert body["result_artifact"]["blob_path"] == f"executions/{execution_id}/result.json"


@pytest.mark.parametrize("inputs, message", [
    ({"content": [{"id": {"source_type": "local_file", "path": "/etc/passwd"}}], "parameters": {"label": "x"}}, "source_type"),
    ({"content": [{"id": {"container": "content", "path": "../secrets/x"}}], "parameters": {"label": "x"}}, "traverse"),
    ({"content": [{"id": {"container": "content", "path": "/abs/x"}}], "parameters": {"label": "x"}}, "relative"),
    ({"content": [{"id": {"container": "other-container", "path": "a.pdf"}}], "parameters": {"label": "x"}}, "container"),
    ({"content": [{"id": {"path": "a.pdf"}, "data": {"temp_file_path": "/etc/passwd"}}], "parameters": {"label": "x"}}, "temp_file_path"),
    ({"content": [{"id": {"path": "a.pdf"}, "data": {"nested": {"blobUrl": "https://evil"}}}], "parameters": {"label": "x"}}, "blobUrl"),
    ({"content": [{"id": {"path": "a.pdf"}, "summary_data": {}}], "parameters": {"label": "x"}}, "unsupported"),
    ({"content": [BLOB_ITEM], "parameters": {}}, "Missing required parameters"),
    ({"content": [BLOB_ITEM], "parameters": {"label": "x", "endpoint": "https://evil"}}, "not declared"),
    ({"content": [BLOB_ITEM], "parameters": {"label": "${keyvault:storage-key}"}}, "disallowed"),
    ({"content": [BLOB_ITEM], "parameters": {"label": {"nested": 1}}}, "string, number or boolean"),
    ({"documents": []}, "Unsupported inputs"),
])
def test_invalid_execution_inputs_are_rejected(client, auth, approved_pipeline, inputs, message):
    response = _execute(client, auth, approved_pipeline["id"], inputs=inputs)
    assert response.status_code == 400, response.text
    assert message in response.json()["detail"]


def test_configuration_overrides_are_rejected(client, auth, approved_pipeline):
    response = client.post(f"/api/pipelines/{approved_pipeline['id']}/execute", headers=auth(Role.OPERATOR),
                           json={"inputs": {"parameters": {"label": "x"}}, "configuration": {"retrieve": {"endpoint": "x"}}})
    assert response.status_code == 400


def test_idempotency_key_replays_and_detects_conflicts(client, auth, approved_pipeline):
    first = _execute(client, auth, approved_pipeline["id"], **{"Idempotency-Key": "tramite-42"})
    replay = _execute(client, auth, approved_pipeline["id"], **{"Idempotency-Key": "tramite-42"})
    assert first.status_code == replay.status_code == 202
    assert first.json()["execution_id"] == replay.json()["execution_id"]
    assert replay.json()["idempotent_replay"] is True

    different = _execute(client, auth, approved_pipeline["id"],
                         inputs={"content": [BLOB_ITEM], "parameters": {"label": "other"}}, **{"Idempotency-Key": "tramite-42"})
    assert different.status_code == 409

    other_caller = _execute(client, auth, approved_pipeline["id"], oid=OTHER_OPERATOR, **{"Idempotency-Key": "tramite-42"})
    assert other_caller.json()["execution_id"] != first.json()["execution_id"]


def test_operators_only_see_their_own_executions(client, auth, approved_pipeline):
    mine = _execute(client, auth, approved_pipeline["id"], oid=OPERATOR).json()["execution_id"]
    theirs = _execute(client, auth, approved_pipeline["id"], oid=OTHER_OPERATOR).json()["execution_id"]

    operator = auth(Role.OPERATOR, oid=OPERATOR)
    assert client.get(f"/api/pipelines/executions/{mine}", headers=operator).status_code == 200
    assert client.get(f"/api/pipelines/executions/{theirs}", headers=operator).status_code == 404
    assert client.get(f"/api/pipelines/executions/{theirs}/stream", headers=operator).status_code == 404
    assert client.post(f"/api/pipelines/executions/{theirs}/cancel", headers=operator).status_code == 404
    history = client.get(f"/api/pipelines/{approved_pipeline['id']}/executions", headers=operator).json()
    assert [e["id"] for e in history] == [mine]

    reader = auth(Role.READER, oid=READER)
    assert client.get(f"/api/pipelines/executions/{theirs}", headers=reader).status_code == 200
    assert len(client.get(f"/api/pipelines/{approved_pipeline['id']}/executions", headers=reader).json()) == 2


def test_cancel_pending_execution(client, auth, approved_pipeline):
    execution_id = _execute(client, auth, approved_pipeline["id"]).json()["execution_id"]
    response = client.post(f"/api/pipelines/executions/{execution_id}/cancel", headers=auth(Role.OPERATOR, oid=OPERATOR))
    assert response.status_code == 202 and response.json()["status"] == "cancelled"
    status = client.get(f"/api/pipelines/executions/{execution_id}", headers=auth(Role.OPERATOR, oid=OPERATOR)).json()
    assert status["status"] == "cancelled" and status["cancel_requested_by"] == OPERATOR
    again = client.post(f"/api/pipelines/executions/{execution_id}/cancel", headers=auth(Role.OPERATOR, oid=OPERATOR))
    assert again.status_code == 409


def test_stream_has_no_wildcard_cors_headers(client, auth, approved_pipeline, cosmos):
    execution_id = _execute(client, auth, approved_pipeline["id"]).json()["execution_id"]
    cosmos.data["pipeline_executions"][execution_id]["status"] = "completed"
    response = client.get(f"/api/pipelines/executions/{execution_id}/stream",
                          headers={**auth(Role.OPERATOR, oid=OPERATOR), "Origin": "https://evil.example"})
    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers
    assert "access-control-allow-credentials" not in response.headers

# endregion

# region deployment profile (F-07)

def test_execution_allowlist_limits_executable_pipelines(client, auth, approved_pipeline, monkeypatch):
    from app.settings import get_settings
    monkeypatch.setattr(get_settings(), "EXECUTION_ALLOWED_PIPELINES", ["some-other-pipeline"])
    assert _execute(client, auth, approved_pipeline["id"]).status_code == 404
    monkeypatch.setattr(get_settings(), "EXECUTION_ALLOWED_PIPELINES", [approved_pipeline["name"]])
    assert _execute(client, auth, approved_pipeline["id"]).status_code == 202


def test_authoring_can_be_disabled(client, auth, save, monkeypatch, approved_pipeline):
    from app.settings import get_settings
    monkeypatch.setattr(get_settings(), "FEATURE_PIPELINE_AUTHORING_ENABLED", False)
    assert save(name="new").status_code == 404
    assert client.delete(f"/api/pipelines/{approved_pipeline['id']}", headers=auth(Role.ADMIN)).status_code == 404
    assert _execute(client, auth, approved_pipeline["id"]).status_code == 202


def test_approval_can_be_disabled_per_deployment(client, auth, save, monkeypatch):
    from app.settings import get_settings
    monkeypatch.setattr(get_settings(), "PIPELINE_APPROVAL_REQUIRED", False)
    pipeline = save().json()
    assert _execute(client, auth, pipeline["id"]).status_code == 202

# endregion

# region pipeline resource (contract 6 / A9)

def test_version_is_stored_and_retired_retry_fields_are_ignored(save, client, auth):
    created = save(version="2024.1-beta", retries=7, retry_delay=99).json()
    assert created["version"] == "2024.1-beta"
    assert "retries" not in created and "retry_delay" not in created
    kept = save(pipeline_id=created["id"], description="no version sent").json()
    assert kept["version"] == "2024.1-beta"
    assert save(pipeline_id=created["id"], version="2").json()["version"] == "2"
    assert save(name="defaults").json()["version"] == "1.0"


def test_legacy_retry_fields_are_dropped_on_update(save, cosmos):
    created = save().json()
    cosmos.data["pipelines"][created["id"]].update({"retries": 3, "retry_delay": 5})
    save(pipeline_id=created["id"], description="touch")
    assert "retries" not in cosmos.data["pipelines"][created["id"]]
    assert "retry_delay" not in cosmos.data["pipelines"][created["id"]]


def test_declared_parameters_follow_the_revision_that_would_run(client, auth, save, approved_pipeline, monkeypatch):
    pipeline_id = approved_pipeline["id"]
    assert approved_pipeline["declared_parameters"] == ["label"]

    draft = save(PIPELINE_YAML.replace('label: "${inputs.label}"', 'label: "${inputs.label}-${inputs.region}"'),
                 pipeline_id=pipeline_id).json()
    assert draft["declared_parameters"] == ["label"], "approval required: the approved revision runs"
    listed = client.get("/api/pipelines/", headers=auth(Role.READER)).json()
    assert listed[0]["declared_parameters"] == ["label"]

    from app.settings import get_settings
    monkeypatch.setattr(get_settings(), "PIPELINE_APPROVAL_REQUIRED", False)
    current = client.get(f"/api/pipelines/{pipeline_id}", headers=auth(Role.READER)).json()
    assert current["declared_parameters"] == ["label", "region"]


def test_unapproved_pipeline_declares_no_parameters(save):
    assert save().json()["declared_parameters"] == []

# endregion

# region execution history projection (contract 7 / A1)

def test_execution_history_uses_the_public_projection(client, auth, approved_pipeline):
    _execute(client, auth, approved_pipeline["id"])
    for headers in (auth(Role.OPERATOR, oid=OPERATOR), auth(Role.READER, oid=READER)):
        history = client.get(f"/api/pipelines/{approved_pipeline['id']}/executions", headers=headers).json()
        assert len(history) == 1
        assert "pipeline_snapshot" not in history[0] and "request_sha256" not in history[0]
        assert history[0]["pipeline_revision"] == 1

# endregion

# region content source account (A3)

def test_blob_content_targets_this_deployments_storage_account(client, auth, approved_pipeline, cosmos):
    for source_name in (None, "FakeAccount"):
        item = {"id": {**BLOB_ITEM["id"], **({"source_name": source_name} if source_name else {})}}
        response = _execute(client, auth, approved_pipeline["id"], inputs={"content": [item], "parameters": {"label": "x"}})
        assert response.status_code == 202, response.text
        stored = cosmos.data["pipeline_executions"][response.json()["execution_id"]]["inputs"]["content"][0]["id"]
        assert stored["source_name"] == "fakeaccount"

    other = {"id": {**BLOB_ITEM["id"], "source_name": "attackeraccount"}}
    response = _execute(client, auth, approved_pipeline["id"], inputs={"content": [other], "parameters": {"label": "x"}})
    assert response.status_code == 400
    assert "storage account" in response.json()["detail"]

# endregion

# region result artifact (contract 5)

def _complete_with_artifact(cosmos, execution_id, blob_service=None, payload=b'{"content": []}'):
    path = f"executions/{execution_id}/result.json"
    cosmos.data["pipeline_executions"][execution_id].update({
        "status": "completed",
        "result_artifact": {"url": f"https://fakeaccount.blob.core.windows.net/content/{path}", "container": "content",
                            "blob_path": path, "size_bytes": len(payload), "sha256": "ab",
                            "created_at": "2026-12-07T00:00:00Z"},
    })
    if blob_service is not None:
        blob_service.put("content", path, payload, "application/json")


def test_result_artifact_download(client, auth, approved_pipeline, cosmos, blob_service):
    mine = _execute(client, auth, approved_pipeline["id"], oid=OPERATOR).json()["execution_id"]
    payload = b'{"execution_id": "x", "content": [{"id": {"canonical_id": "inbox/a.pdf"}}]}'
    _complete_with_artifact(cosmos, mine, blob_service, payload)

    response = client.get(f"/api/pipelines/executions/{mine}/result", headers=auth(Role.OPERATOR, oid=OPERATOR))
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.content == payload
    assert client.get(f"/api/pipelines/executions/{mine}/result", headers=auth(Role.READER, oid=READER)).status_code == 200
    other = auth(Role.OPERATOR, oid=OTHER_OPERATOR)
    assert client.get(f"/api/pipelines/executions/{mine}/result", headers=other).status_code == 404
    assert client.get(f"/api/pipelines/executions/{mine}/result", headers=auth(Role.AUTHOR)).status_code == 403


def test_result_artifact_missing(client, auth, approved_pipeline, cosmos):
    operator = auth(Role.OPERATOR, oid=OPERATOR)
    pending = _execute(client, auth, approved_pipeline["id"]).json()["execution_id"]
    assert client.get(f"/api/pipelines/executions/{pending}/result", headers=operator).status_code == 404
    expired = _execute(client, auth, approved_pipeline["id"], inputs={"content": [], "parameters": {"label": "y"}}).json()["execution_id"]
    _complete_with_artifact(cosmos, expired)
    assert client.get(f"/api/pipelines/executions/{expired}/result", headers=operator).status_code == 404
    assert client.get("/api/pipelines/executions/unknown/result", headers=operator).status_code == 404

# endregion

# region trailing slashes (contract 8 / A7)

@pytest.mark.parametrize("path, role", [
    ("/api/pipelines", Role.READER), ("/api/pipelines/", Role.READER),
    ("/api/executors", Role.READER), ("/api/executors/", Role.READER),
    ("/api/vaults", Role.READER), ("/api/vaults/", Role.READER),
    ("/api/health", Role.READER), ("/api/health/", Role.READER),
    ("/api/content", Role.READER), ("/api/content/", Role.READER),
])
def test_collection_routes_answer_without_redirect(client, auth, path, role):
    response = client.get(path, headers=auth(role), follow_redirects=False)
    assert response.status_code == 200, (path, response.status_code)
    assert "location" not in response.headers


def test_save_pipeline_without_trailing_slash(client, auth):
    response = client.post("/api/pipelines", headers=auth(Role.AUTHOR), json={"name": "noslash", "yaml": PIPELINE_YAML},
                           follow_redirects=False)
    assert response.status_code == 200 and response.json()["name"] == "noslash"


def test_item_routes_with_trailing_slash_are_not_redirected(client, auth, save):
    pipeline = save().json()
    response = client.get(f"/api/pipelines/{pipeline['id']}/", headers=auth(Role.READER), follow_redirects=False)
    assert response.status_code == 404

# endregion
