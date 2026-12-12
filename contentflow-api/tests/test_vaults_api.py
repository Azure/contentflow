"""Vault management and vault content uploads (A5, A6, contract 3)."""

import pytest

from app.core.auth import Role

AUTHOR = "aaaaaaaa-0000-0000-0000-00000000d001"
APPROVER = "aaaaaaaa-0000-0000-0000-00000000d002"
OPERATOR = "aaaaaaaa-0000-0000-0000-00000000d003"

VAULT_PIPELINE_YAML = """
pipeline:
  name: vault-ingest
  executors:
    - id: discover
      type: azure_blob_input_discovery
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: vault-docs
        prefix: "incoming/"
    - id: discover_again
      type: azure_blob_input_discovery
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: content
  execution_sequence: [discover, discover_again]
"""


@pytest.fixture
def make_pipeline(client, auth):
    def _make(yaml_text=VAULT_PIPELINE_YAML, name="vault-ingest", approve=True):
        pipeline = client.post("/api/pipelines/", headers=auth(Role.AUTHOR, oid=AUTHOR),
                               json={"name": name, "yaml": yaml_text}).json()
        if approve:
            response = client.post(f"/api/pipelines/{pipeline['id']}/approve",
                                   headers=auth(Role.APPROVER, oid=APPROVER), json={"revision": pipeline["revision"]})
            assert response.status_code == 200, response.text
        return pipeline
    return _make


@pytest.fixture
def make_vault(client, auth, make_pipeline):
    def _make(name="Invoices", **pipeline_kwargs):
        pipeline = make_pipeline(**pipeline_kwargs)
        response = client.post("/api/vaults/", headers=auth(Role.AUTHOR, oid=AUTHOR, name="author@contoso.example"),
                               json={"name": name, "pipeline_id": pipeline["id"]})
        assert response.status_code == 201, response.text
        return response.json()
    return _make


def _upload(client, auth, vault_id, files, role=Role.OPERATOR, oid=OPERATOR):
    return client.post(f"/api/vaults/{vault_id}/content", headers=auth(role, oid=oid),
                       files=[("files", f) for f in files])


# region vault management (A5 / A6)

def test_create_vault_with_unknown_pipeline_returns_404(client, auth):
    response = client.post("/api/vaults/", headers=auth(Role.AUTHOR), json={"name": "v", "pipeline_id": "missing"})
    assert response.status_code == 404
    assert "missing" in response.json()["detail"]


@pytest.mark.parametrize("body", [{"name": "", "pipeline_id": "p"}, {"name": "v", "pipeline_id": ""}, {"name": "v"}])
def test_create_vault_validates_input(client, auth, body):
    assert client.post("/api/vaults/", headers=auth(Role.AUTHOR), json=body).status_code == 422


def test_duplicate_vault_name_returns_400(client, auth, make_vault):
    vault = make_vault()
    response = client.post("/api/vaults/", headers=auth(Role.AUTHOR), json={"name": "Invoices",
                                                                            "pipeline_id": vault["pipeline_id"]})
    assert response.status_code == 400


def test_vault_records_creator_and_last_editor(client, auth, make_vault):
    vault = make_vault()
    assert vault["created_by"] == AUTHOR and vault["created_by_name"] == "author@contoso.example"
    assert vault["updated_by"] == AUTHOR

    editor = "aaaaaaaa-0000-0000-0000-00000000d009"
    updated = client.put(f"/api/vaults/{vault['id']}", headers=auth(Role.AUTHOR, oid=editor, name="editor@contoso.example"),
                         json={"description": "changed", "created_by": "someone-else"}).json()
    assert updated["description"] == "changed"
    assert updated["created_by"] == AUTHOR
    assert updated["updated_by"] == editor and updated["updated_by_name"] == "editor@contoso.example"


def test_vault_collection_routes_do_not_redirect(client, auth, make_vault):
    vault = make_vault()
    response = client.get("/api/vaults", headers=auth(Role.READER), follow_redirects=False)
    assert response.status_code == 200
    assert [v["id"] for v in response.json()] == [vault["id"]]

# endregion

# region vault content uploads (contract 3)

def test_upload_into_vault_source(client, auth, make_vault, blob_service):
    vault = make_vault()
    response = _upload(client, auth, vault["id"], [("inv 1.pdf", b"%PDF", "application/pdf"),
                                                   ("../evil.txt", b"x", "text/plain")])
    assert response.status_code == 201, response.text
    assert response.json() == {
        "vault_id": vault["id"],
        "uploaded": [{"container": "vault-docs", "path": "incoming/inv 1.pdf", "size": 4},
                     {"container": "vault-docs", "path": "incoming/evil.txt", "size": 1}],
        "failed": [],
    }
    blob = blob_service.containers["vault-docs"]["incoming/inv 1.pdf"]
    assert blob.data == b"%PDF" and blob.content_settings.content_type == "application/pdf"
    assert blob.metadata == {"uploaded_by": OPERATOR, "vault_id": vault["id"]}


def test_vault_upload_reports_conflicts_and_oversized_files_per_file(client, auth, make_vault, blob_service, monkeypatch):
    from app.settings import get_settings
    vault = make_vault()
    blob_service.put("vault-docs", "incoming/existing.pdf", b"original")
    monkeypatch.setattr(get_settings(), "UPLOAD_MAX_FILE_BYTES", 5)

    response = _upload(client, auth, vault["id"], [("existing.pdf", b"new", "application/pdf"),
                                                   ("big.pdf", b"123456", "application/pdf"),
                                                   ("..", b"x", "text/plain"),
                                                   ("ok.pdf", b"12345", "application/pdf")])
    assert response.status_code == 201
    body = response.json()
    assert [u["path"] for u in body["uploaded"]] == ["incoming/ok.pdf"]
    assert [(f["filename"], f["status"]) for f in body["failed"]] == [("existing.pdf", 409), ("big.pdf", 413), ("..", 400)]
    assert all(f["error"] for f in body["failed"])
    assert blob_service.containers["vault-docs"]["incoming/existing.pdf"].data == b"original"
    assert "incoming/big.pdf" not in blob_service.containers["vault-docs"]


def test_vault_upload_uses_the_approved_revision(client, auth, make_vault, blob_service):
    vault = make_vault()
    edited = VAULT_PIPELINE_YAML.replace("blob_container_name: vault-docs", "blob_container_name: content")
    response = client.post("/api/pipelines/", headers=auth(Role.AUTHOR, oid=AUTHOR),
                           json={"id": vault["pipeline_id"], "name": "vault-ingest", "yaml": edited})
    assert response.json()["revision"] == 2
    assert _upload(client, auth, vault["id"], [("a.pdf", b"x", "application/pdf")]).status_code == 201
    assert "incoming/a.pdf" in blob_service.containers["vault-docs"]


def test_vault_upload_without_approved_revision(client, auth, make_vault, monkeypatch, blob_service):
    from app.settings import get_settings
    vault = make_vault(approve=False)
    response = _upload(client, auth, vault["id"], [("a.pdf", b"x", "application/pdf")])
    assert response.status_code == 409
    monkeypatch.setattr(get_settings(), "PIPELINE_APPROVAL_REQUIRED", False)
    assert _upload(client, auth, vault["id"], [("a.pdf", b"x", "application/pdf")]).status_code == 201


@pytest.mark.parametrize("yaml_change, message", [
    (('"${BLOB_STORAGE_ACCOUNT_NAME}"', "otheraccount"), "storage account"),
    (('"${BLOB_STORAGE_ACCOUNT_NAME}"', '"${UNSET_VARIABLE_FOR_TEST}"'), "storage account"),
    (("type: azure_blob_input_discovery", "type: pass_through"), "azure_blob_input_discovery"),
    (("blob_container_name: vault-docs", "blob_container_name: Bad_Container"), "container"),
    (('prefix: "incoming/"', 'prefix: "../escape/"'), "prefix"),
])
def test_vault_upload_rejects_sources_outside_this_deployment(client, auth, make_vault, yaml_change, message):
    vault = make_vault(yaml_text=VAULT_PIPELINE_YAML.replace(*yaml_change))
    response = _upload(client, auth, vault["id"], [("a.pdf", b"x", "application/pdf")])
    assert response.status_code == 400, response.text
    assert message in response.json()["detail"]


def test_vault_upload_to_container_root(client, auth, make_vault, blob_service):
    vault = make_vault(yaml_text=VAULT_PIPELINE_YAML.replace('prefix: "incoming/"', 'prefix: ""'))
    assert _upload(client, auth, vault["id"], [("a.pdf", b"x", "application/pdf")]).json()["uploaded"][0]["path"] == "a.pdf"


def test_vault_upload_unknown_vault(client, auth):
    assert _upload(client, auth, "missing", [("a.pdf", b"x", "application/pdf")]).status_code == 404


@pytest.mark.parametrize("role, expected", [
    (Role.AUTHOR, 201), (Role.OPERATOR, 201), (Role.ADMIN, 201), (Role.READER, 403), (Role.APPROVER, 403),
])
def test_vault_upload_roles(client, auth, make_vault, role, expected):
    vault = make_vault()
    response = _upload(client, auth, vault["id"], [(f"{role.name}.pdf", b"x", "application/pdf")], role=role)
    assert response.status_code == expected


def test_vault_upload_is_exempt_from_the_general_body_limit(client, auth, make_vault):
    vault = make_vault()
    assert _upload(client, auth, vault["id"], [("big.bin", b"x" * 200_000, "application/octet-stream")]).status_code == 201
    big_update = client.put(f"/api/vaults/{vault['id']}", headers=auth(Role.AUTHOR), json={"description": "x" * 200_000})
    assert big_update.status_code == 413

# endregion


# region vault executions


def test_vault_executions_window_includes_long_running_skip_records(client, auth, make_vault, cosmos):
    vault = make_vault()
    records = cosmos.data.setdefault("vault_executions", {})
    base = {"vault_id": vault["id"], "pipeline_id": vault["pipeline_id"], "pipeline_name": "vault-ingest"}
    records["old"] = {**base, "id": "old", "status": "completed", "created_at": "2026-01-01T00:00:00+00:00"}
    records["skip"] = {**base, "id": "skip", "status": "skipped", "status_message": "Skipped: pipeline is disabled",
                       "skip_reason": "pipeline_disabled", "occurrences": 42,
                       "created_at": "2026-01-01T00:00:00+00:00", "updated_at": "2026-03-01T00:00:00+00:00",
                       "last_checked_at": "2026-03-01T00:00:00+00:00"}
    records["new"] = {**base, "id": "new", "status": "completed", "created_at": "2026-03-01T00:00:00+00:00",
                      "pipeline_revision": 3, "subpipeline_revisions": {"shared": 2}}

    response = client.get(f"/api/vaults/executions/{vault['id']}", headers=auth(Role.READER),
                          params={"start_date": "2026-02-01T00:00:00+00:00"})

    assert response.status_code == 200, response.text
    by_id = {r["id"]: r for r in response.json()}
    assert set(by_id) == {"skip", "new"}
    assert by_id["skip"]["status"] == "skipped"
    assert by_id["skip"]["occurrences"] == 42
    assert by_id["skip"]["skip_reason"] == "pipeline_disabled"
    assert by_id["new"]["pipeline_revision"] == 3
    assert by_id["new"]["subpipeline_revisions"] == {"shared": 2}

# endregion
