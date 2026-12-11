"""Execution content uploads and browsing (contracts 1, 2 and 4)."""

import re

import pytest

from app.core.auth import Role
from app.services.content_store import BlobConflictError, ContentStore
from app.services.content_uploads import UploadRequestError, receive_files, sanitise_filename
from tests.fakes import FakeBlobServiceClient

OPERATOR = "aaaaaaaa-0000-0000-0000-00000000c001"
UPLOAD_PATH = re.compile(rf"^uploads/{OPERATOR}/[0-9a-f-]{{36}}/(?P<name>.+)$")


def _upload(client, auth, files, roles=(Role.OPERATOR,), oid=OPERATOR, url="/api/content/uploads"):
    return client.post(url, headers=auth(*roles, oid=oid), files=[("files", f) for f in files])


@pytest.fixture
def limits(monkeypatch):
    from app.settings import get_settings

    def _set(max_file_bytes=None, max_files=None):
        if max_file_bytes is not None:
            monkeypatch.setattr(get_settings(), "UPLOAD_MAX_FILE_BYTES", max_file_bytes)
        if max_files is not None:
            monkeypatch.setattr(get_settings(), "UPLOAD_MAX_FILES", max_files)
    return _set


# region upload (contract 1)

def test_upload_stores_files_and_returns_execution_items(client, auth, blob_service):
    response = _upload(client, auth, [("invoice.pdf", b"%PDF-1.7 one", "application/pdf"),
                                      ("notes.txt", b"two", "text/plain")])
    assert response.status_code == 201, response.text
    items = response.json()["items"]
    assert [i["id"]["filename"] for i in items] == ["invoice.pdf", "notes.txt"]
    for item in items:
        assert set(item) == {"id", "size"}
        assert item["id"]["source_type"] == "azure_blob" and item["id"]["container"] == "content"
        assert UPLOAD_PATH.match(item["id"]["path"]).group("name") == item["id"]["filename"]
    assert items[0]["id"]["path"] != items[1]["id"]["path"]

    stored = blob_service.containers["content"][items[0]["id"]["path"]]
    assert stored.data == b"%PDF-1.7 one" and items[0]["size"] == len(stored.data)
    assert stored.content_settings.content_type == "application/pdf"
    assert stored.metadata["uploaded_by"] == OPERATOR


def test_uploaded_item_is_directly_executable(client, auth, cosmos):
    from tests.test_pipelines_api import APPROVER, AUTHOR, PIPELINE_YAML
    pipeline = client.post("/api/pipelines/", headers=auth(Role.AUTHOR, oid=AUTHOR),
                           json={"name": "documents", "yaml": PIPELINE_YAML}).json()
    client.post(f"/api/pipelines/{pipeline['id']}/approve", headers=auth(Role.APPROVER, oid=APPROVER),
                json={"revision": 1})
    item = _upload(client, auth, [("a.pdf", b"data", "application/pdf")]).json()["items"][0]
    item.pop("size")

    response = client.post(f"/api/pipelines/{pipeline['id']}/execute", headers=auth(Role.OPERATOR, oid=OPERATOR),
                           json={"inputs": {"content": [item], "parameters": {"label": "x"}}})
    assert response.status_code == 202, response.text
    stored = cosmos.data["pipeline_executions"][response.json()["execution_id"]]["inputs"]["content"][0]["id"]
    assert stored["path"] == item["id"]["path"] and stored["source_name"] == "fakeaccount"


@pytest.mark.parametrize("roles, expected", [
    ((Role.OPERATOR,), 201), ((Role.ADMIN,), 201),
    ((Role.READER,), 403), ((Role.AUTHOR,), 403), ((Role.APPROVER,), 403),
])
def test_upload_requires_operator(client, auth, roles, expected):
    assert _upload(client, auth, [("a.txt", b"x", "text/plain")], roles=roles).status_code == expected


def test_upload_route_accepts_trailing_slash(client, auth):
    response = _upload(client, auth, [("a.txt", b"x", "text/plain")], url="/api/content/uploads/")
    assert response.status_code == 201


@pytest.mark.parametrize("raw, expected", [
    ("../../etc/passwd", "passwd"),
    ("C:\\Users\\me\\report.pdf", "report.pdf"),
    ("in\x00voice\x1f.pdf", "invoice.pdf"),
    ("a<b>c|d?e*f#g%h:${x}.txt", "a_b_c_d_e_f_g_h___x_.txt"),
    ("  .hidden.  ", "hidden"),
    ("Résumé (final).docx", "Résumé (final).docx"),
])
def test_filenames_are_sanitised(raw, expected):
    assert sanitise_filename(raw) == expected


def test_long_filenames_keep_their_extension():
    name = sanitise_filename("x" * 400 + ".pdf")
    assert len(name) == 200 and name.endswith(".pdf")


@pytest.mark.parametrize("raw", ["", "..", "/", "...", "\x00\x01", "a/.."])
def test_unusable_filenames_are_rejected(raw):
    with pytest.raises(ValueError):
        sanitise_filename(raw)


def test_traversal_in_upload_filename_stays_in_the_caller_folder(client, auth, blob_service):
    response = _upload(client, auth, [("../../../executions/x/result.json", b"{}", "application/json")])
    assert response.status_code == 201
    path = response.json()["items"][0]["id"]["path"]
    assert UPLOAD_PATH.match(path).group("name") == "result.json"
    assert not any(name.startswith("executions/") for name in blob_service.containers["content"])


def test_invalid_filename_rejects_the_request(client, auth, blob_service):
    response = _upload(client, auth, [("ok.txt", b"x", "text/plain"), ("..", b"y", "text/plain")])
    assert response.status_code == 400
    assert blob_service.containers["content"] == {}


def test_file_larger_than_the_limit_rejects_the_request(client, auth, blob_service, limits):
    limits(max_file_bytes=10)
    response = _upload(client, auth, [("small.txt", b"0123456789", "text/plain"),
                                      ("big.txt", b"0123456789A", "text/plain")])
    assert response.status_code == 413
    assert "10 bytes" in response.json()["detail"]
    assert blob_service.containers["content"] == {}, "files stored before the failure are rolled back"


def test_too_many_files_rejects_the_request(client, auth, blob_service, limits):
    limits(max_files=2)
    response = _upload(client, auth, [(f"{i}.txt", b"x", "text/plain") for i in range(3)])
    assert response.status_code == 400
    assert "at most 2 files" in response.json()["detail"]
    assert blob_service.containers["content"] == {}


def test_declared_request_size_above_the_limits_is_rejected_before_reading(client, auth, limits):
    limits(max_file_bytes=10, max_files=1)
    response = client.post("/api/content/uploads", headers={**auth(Role.OPERATOR), "Content-Length": "999999",
                                                            "Content-Type": "multipart/form-data; boundary=x"},
                           content=b"--x--")
    assert response.status_code == 413


def test_uploads_are_exempt_from_the_general_body_limit(client, auth):
    big = b"x" * 200_000  # MAX_REQUEST_BODY_BYTES is 64 KiB in tests
    assert _upload(client, auth, [("big.bin", big, "application/octet-stream")]).status_code == 201
    other = client.post("/api/pipelines/", headers=auth(Role.AUTHOR), json={"name": "n", "yaml": "x" * 200_000})
    assert other.status_code == 413


@pytest.mark.parametrize("kwargs, status, message", [
    ({"json": {"files": []}}, 415, "multipart/form-data"),
    ({"data": {"note": "hello"}, "files": [("files", ("a.txt", b"x", "text/plain"))]}, 400, "Unexpected form field"),
    ({"files": [("attachment", ("a.txt", b"x", "text/plain"))]}, 400, "Unexpected form field"),
])
def test_malformed_upload_requests_are_rejected(client, auth, kwargs, status, message):
    response = client.post("/api/content/uploads", headers=auth(Role.OPERATOR), **kwargs)
    assert response.status_code == status
    assert message in response.json()["detail"]


def test_request_without_files_is_rejected(client, auth):
    response = client.post("/api/content/uploads", headers={**auth(Role.OPERATOR),
                                                            "Content-Type": "multipart/form-data; boundary=b"},
                           content=b"--b--\r\n")
    assert response.status_code == 400
    assert "No files" in response.json()["detail"]


def _multipart(boundary: str, files: list[tuple[str, bytes]]) -> bytes:
    body = b""
    for name, data in files:
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"files\"; filename=\"{name}\"\r\n"
                 f"Content-Type: application/octet-stream\r\n\r\n").encode() + data + b"\r\n"
    return body + f"--{boundary}--\r\n".encode()


async def _stream(body: bytes, chunk: int):
    for start in range(0, len(body), chunk):
        yield body[start:start + chunk]


async def test_upload_is_streamed_to_blob_storage_in_blocks():
    service = FakeBlobServiceClient()
    store = ContentStore("fakeaccount", service_client=service, block_size=8)
    payload = bytes(range(256)) * 3
    body = _multipart("bnd", [("data.bin", payload), ("empty.txt", b"")])
    result = await receive_files({"content-type": "multipart/form-data; boundary=bnd"}, _stream(body, 7), store,
                                 lambda name: ("content", f"in/{name}"), max_file_bytes=10_000, max_files=5)
    assert [f.path for f in result.stored] == ["in/data.bin", "in/empty.txt"]
    assert service.containers["content"]["in/data.bin"].data == payload
    assert service.containers["content"]["in/empty.txt"].data == b""
    assert service.stage_calls == len(payload) // 8


async def test_truncated_upload_commits_nothing():
    service = FakeBlobServiceClient()
    store = ContentStore("fakeaccount", service_client=service, block_size=8)
    body = _multipart("bnd", [("a.bin", b"complete"), ("b.bin", b"0123456789" * 5)])
    truncated = body[: body.index(b"0123456789") + 25]
    with pytest.raises(UploadRequestError) as error:
        await receive_files({"content-type": "multipart/form-data; boundary=bnd"}, _stream(truncated, 16), store,
                            lambda name: ("content", name), max_file_bytes=10_000, max_files=5)
    assert error.value.status_code == 400
    assert service.containers["content"] == {}


async def test_uploads_never_overwrite_existing_blobs():
    service = FakeBlobServiceClient()
    service.put("content", "a.txt", b"original")
    store = ContentStore("fakeaccount", service_client=service)
    writer = await store.writer("content", "a.txt", "text/plain")
    await writer.write(b"replacement")
    with pytest.raises(BlobConflictError):
        await writer.commit()
    assert service.containers["content"]["a.txt"].data == b"original"

# endregion

# region list (contract 2)

def test_list_content_excludes_result_artifacts(client, auth, blob_service):
    blob_service.put("content", "inbox/a.pdf", b"1234", "application/pdf")
    blob_service.put("content", "inbox/b.txt", b"12", "text/plain")
    blob_service.put("content", "executions/exec_1/result.json", b"{}", "application/json")
    blob_service.put("vault-docs", "other.pdf", b"x")

    response = client.get("/api/content/", headers=auth(Role.READER))
    assert response.status_code == 200
    body = response.json()
    assert body["truncated"] is False
    assert [i["path"] for i in body["items"]] == ["inbox/a.pdf", "inbox/b.txt"]
    first = body["items"][0]
    assert first["container"] == "content" and first["size"] == 4 and first["content_type"] == "application/pdf"
    assert first["last_modified"]

    hidden = client.get("/api/content/?prefix=executions/", headers=auth(Role.READER)).json()
    assert hidden["items"] == []


def test_list_content_prefix_limit_and_truncation(client, auth, blob_service):
    for i in range(5):
        blob_service.put("content", f"inbox/{i}.txt", b"x")
    blob_service.put("content", "archive/old.txt", b"x")
    body = client.get("/api/content?prefix=inbox/&limit=3", headers=auth(Role.OPERATOR)).json()
    assert [i["path"] for i in body["items"]] == ["inbox/0.txt", "inbox/1.txt", "inbox/2.txt"]
    assert body["truncated"] is True
    assert client.get("/api/content/?limit=501", headers=auth(Role.READER)).status_code == 422


@pytest.mark.parametrize("prefix", ["../secrets", "/abs", "a\\b", "inbox/../../x"])
def test_list_content_rejects_invalid_prefixes(client, auth, prefix):
    response = client.get("/api/content/", params={"prefix": prefix}, headers=auth(Role.READER))
    assert response.status_code == 400


@pytest.mark.parametrize("role, expected", [
    (Role.READER, 200), (Role.OPERATOR, 200), (Role.ADMIN, 200), (Role.AUTHOR, 403), (Role.APPROVER, 403),
])
def test_list_content_roles(client, auth, role, expected):
    assert client.get("/api/content/", headers=auth(role)).status_code == expected

# endregion


async def test_missing_target_container_rejects_the_request():
    store = ContentStore("fakeaccount", service_client=FakeBlobServiceClient(containers=()), block_size=8)
    body = _multipart("bnd", [("a.bin", b"0123456789")])
    with pytest.raises(UploadRequestError) as error:
        await receive_files({"content-type": "multipart/form-data; boundary=bnd"}, _stream(body, 64), store,
                            lambda name: ("missing", name), max_file_bytes=100, max_files=1, all_or_nothing=False)
    assert error.value.status_code == 409 and "does not exist" in error.value.detail
