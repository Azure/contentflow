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
