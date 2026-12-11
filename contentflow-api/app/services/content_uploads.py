"""
Streaming multipart uploads into Blob Storage.

The upload routes do not let the framework buffer the request body. Instead, the multipart stream is
parsed as it arrives and every ``files`` part is written to Blob Storage in blocks (see
``ContentStore``), so files are never held in memory or written to local disk as a whole. Limits are
enforced while streaming: at most ``max_files`` file parts, at most ``max_file_bytes`` per file.

File names are reduced to a safe base name: directory components are dropped, control and unsafe
characters are replaced, leading/trailing dots and spaces are removed and the length is limited.
"""
import logging
import mimetypes
import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import AsyncIterator, Callable, Mapping, Optional

from python_multipart.exceptions import FormParserError
from python_multipart.multipart import MultipartParser, parse_options_header
from starlette.requests import ClientDisconnect

from .content_store import BlobConflictError, BlobNotFoundError, ContentStore

logger = logging.getLogger("contentflow.api.services.content_uploads")

FILE_FIELD = "files"
MAX_FILENAME_LENGTH = 200
_MAX_EXTENSION_LENGTH = 16
_PART_OVERHEAD_BYTES = 16 * 1024  # boundary and part headers allowance per file
_UNSAFE_FILENAME_CHARS = re.compile(r"[^\w .()\[\]+,=@-]")
_CONTENT_TYPE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]{0,126}/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}$")


# OpenAPI description of the request body (the routes read the body themselves)
MULTIPART_FILES_OPENAPI = {
    "requestBody": {
        "required": True,
        "content": {"multipart/form-data": {"schema": {
            "type": "object",
            "required": [FILE_FIELD],
            "properties": {FILE_FIELD: {"type": "array", "items": {"type": "string", "format": "binary"}}},
        }}},
    }
}


class UploadRequestError(Exception):
    """The upload request as a whole is rejected."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass
class StoredFile:
    filename: str
    container: str
    path: str
    size: int
    content_type: str


@dataclass
class RejectedFile:
    filename: str
    error: str
    status: int


@dataclass
class UploadResult:
    stored: list[StoredFile] = field(default_factory=list)
    rejected: list[RejectedFile] = field(default_factory=list)


def sanitise_filename(raw: Optional[str]) -> str:
    """Return a safe blob file name for ``raw``; raises ValueError when nothing usable remains."""
    name = unicodedata.normalize("NFC", raw or "")
    name = re.split(r"[\\/]", name)[-1]
    name = "".join(ch for ch in name if not unicodedata.category(ch).startswith("C"))
    name = _UNSAFE_FILENAME_CHARS.sub("_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name.strip("_"):
        raise ValueError("Invalid file name")
    if len(name) > MAX_FILENAME_LENGTH:
        stem, ext = os.path.splitext(name)
        ext = ext if len(ext) <= _MAX_EXTENSION_LENGTH else ""
        name = stem[:MAX_FILENAME_LENGTH - len(ext)].rstrip(" .") + ext
    return name


def resolve_content_type(filename: str, declared: Optional[str]) -> str:
    """Content type from the file extension, else the part's declared type, else octet-stream."""
    guessed, _ = mimetypes.guess_type(filename, strict=False)
    if guessed:
        return guessed
    declared = (declared or "").split(";")[0].strip().lower()
    return declared if _CONTENT_TYPE.fullmatch(declared) else "application/octet-stream"


def caller_path_segment(object_id: str) -> str:
    """The caller's object id as a safe blob path segment (and blob metadata value)."""
    return re.sub(r"[^A-Za-z0-9-]", "_", object_id or "") or "unknown"


def max_request_bytes(max_files: int, max_file_bytes: int) -> int:
    return max_files * (max_file_bytes + _PART_OVERHEAD_BYTES) + _PART_OVERHEAD_BYTES


def _display_name(raw: str) -> str:
    return "".join(ch for ch in raw if not unicodedata.category(ch).startswith("C"))[:255]


class _PartCollector:
    """Collects python-multipart callbacks as events that are processed asynchronously."""

    def __init__(self):
        self.events: list[tuple[str, object]] = []
        self._headers: dict[bytes, bytes] = {}
        self._name = b""
        self._value = b""

    def callbacks(self) -> dict:
        return {
            "on_part_begin": self._on_part_begin,
            "on_header_field": lambda data, start, end: self._append("_name", data[start:end]),
            "on_header_value": lambda data, start, end: self._append("_value", data[start:end]),
            "on_header_end": self._on_header_end,
            "on_headers_finished": lambda: self.events.append(("start", dict(self._headers))),
            "on_part_data": lambda data, start, end: self.events.append(("data", bytes(data[start:end]))),
            "on_part_end": lambda: self.events.append(("end", None)),
        }

    def _append(self, attr: str, data: bytes) -> None:
        setattr(self, attr, getattr(self, attr) + data)

    def _on_part_begin(self) -> None:
        self._headers = {}

    def _on_header_end(self) -> None:
        self._headers[self._name.strip().lower()] = self._value.strip()
        self._name, self._value = b"", b""

    def drain(self) -> list[tuple[str, object]]:
        events, self.events = self.events, []
        return events


async def receive_files(
    headers: Mapping[str, str],
    stream: AsyncIterator[bytes],
    store: ContentStore,
    destination: Callable[[str], tuple[str, str]],
    max_file_bytes: int,
    max_files: int,
    metadata: Optional[dict] = None,
    all_or_nothing: bool = True,
) -> UploadResult:
    """Stream the ``files`` parts of a multipart body into Blob Storage.

    ``destination(sanitised_name)`` returns the ``(container, path)`` for each file. With
    ``all_or_nothing`` any per-file problem (invalid name, too large, name conflict) rejects the whole
    request; otherwise it is reported in ``UploadResult.rejected`` and the other files are stored.
    Request-level problems always raise ``UploadRequestError`` and remove the files already stored.
    """
    content_type, options = parse_options_header(headers.get("content-type", ""))
    if content_type != b"multipart/form-data":
        raise UploadRequestError(415, "Content-Type must be multipart/form-data")
    boundary = options.get(b"boundary")
    if not boundary:
        raise UploadRequestError(400, "Missing multipart boundary")

    request_limit = max_request_bytes(max_files, max_file_bytes)
    try:
        declared_length = int(headers.get("content-length") or 0)
    except ValueError:
        declared_length = 0
    if declared_length > request_limit:
        raise UploadRequestError(413, f"Request exceeds the upload limits ({max_files} files of at most "
                                      f"{max_file_bytes} bytes each)")

    result = UploadResult()
    collector = _PartCollector()
    parser = MultipartParser(boundary, collector.callbacks())
    files_seen = 0
    received = 0
    current: Optional[dict] = None

    def reject(name: str, status: int, error: str) -> None:
        if all_or_nothing:
            raise UploadRequestError(status, f"{name}: {error}")
        result.rejected.append(RejectedFile(filename=name, error=error, status=status))

    async def handle(kind: str, payload) -> None:
        nonlocal current, files_seen
        if kind == "start":
            _, part_options = parse_options_header(payload.get(b"content-disposition", b""))
            field_name = part_options.get(b"name", b"").decode("utf-8", "replace")
            if field_name != FILE_FIELD or b"filename" not in part_options:
                raise UploadRequestError(400, f"Unexpected form field '{_display_name(field_name)}'; "
                                              f"send each file as a '{FILE_FIELD}' part")
            files_seen += 1
            if files_seen > max_files:
                raise UploadRequestError(400, f"Too many files: at most {max_files} files per request")
            raw_name = _display_name(part_options[b"filename"].decode("utf-8", "replace"))
            current = {"name": raw_name, "writer": None}
            try:
                filename = sanitise_filename(raw_name)
            except ValueError as e:
                reject(raw_name or "(empty)", 400, str(e))
                return
            container, path = destination(filename)
            part_type = payload.get(b"content-type", b"").decode("latin-1")
            current.update(filename=filename, container=container, path=path,
                           content_type=resolve_content_type(filename, part_type))
            current["writer"] = await store.writer(container, path, current["content_type"], metadata)
        elif kind == "data":
            if current is None or current["writer"] is None:
                return
            if current["writer"].size + len(payload) > max_file_bytes:
                current["writer"] = None
                reject(current["filename"], 413, f"File exceeds the upload limit of {max_file_bytes} bytes")
                return
            await current["writer"].write(payload)
        elif kind == "end":
            part, current = current, None
            if part is None or part["writer"] is None:
                return
            try:
                await part["writer"].commit()
            except BlobConflictError:
                reject(part["filename"], 409, "A file with this name already exists")
                return
            result.stored.append(StoredFile(filename=part["filename"], container=part["container"],
                                            path=part["path"], size=part["writer"].size,
                                            content_type=part["content_type"]))

    try:
        try:
            async for chunk in stream:
                received += len(chunk)
                if received > request_limit:
                    raise UploadRequestError(413, "Request exceeds the upload limits")
                parser.write(chunk)
                for kind, payload in collector.drain():
                    await handle(kind, payload)
            parser.finalize()
            for kind, payload in collector.drain():
                await handle(kind, payload)
        except FormParserError as e:
            raise UploadRequestError(400, "Malformed multipart body") from e
        except BlobNotFoundError as e:
            raise UploadRequestError(409, f"Upload target unavailable: {e}") from e
        if current is not None:
            raise UploadRequestError(400, "Incomplete multipart body")
        if files_seen == 0:
            raise UploadRequestError(400, f"No files in the request; send one or more '{FILE_FIELD}' parts")
    except Exception as e:
        for stored in result.stored:
            await store.delete(stored.container, stored.path)
        if isinstance(e, ClientDisconnect):
            raise UploadRequestError(400, "Client disconnected during the upload") from e
        raise
    return result
