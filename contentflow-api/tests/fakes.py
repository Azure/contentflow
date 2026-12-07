"""Test doubles: in-memory Cosmos DB, Entra token issuer, fake pipelines and artifact writer."""

import asyncio
import copy
import itertools
import json
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

import jwt
from azure.cosmos import exceptions as cosmos_exceptions
from cryptography.hazmat.primitives.asymmetric import rsa

from contentflow.models import Content

TENANT_ID = "11111111-1111-1111-1111-111111111111"
API_CLIENT_ID = "22222222-2222-2222-2222-222222222222"
SPA_CLIENT_ID = "33333333-3333-3333-3333-333333333333"
WORKLOAD_CLIENT_ID = "44444444-4444-4444-4444-444444444444"
ALLOWED_ORIGIN = "https://web.contentflow.example"


# region SQL subset used by the services

def _compile_where(where: str, params: dict[str, Any]):
    expr = where.strip()
    for name in sorted(params, key=len, reverse=True):
        expr = re.sub(rf"{re.escape(name)}\b", repr(params[name]), expr)
    expr = re.sub(r"NOT IS_DEFINED\(c\.(\w+)\)", r"('\1' not in d)", expr)
    expr = re.sub(r"IS_NULL\(c\.(\w+)\)", r"(d.get('\1') is None)", expr)
    expr = re.sub(r"c\.(\w+)", r"d.get('\1')", expr)
    expr = re.sub(r"(?<![<>!=])=(?!=)", "==", expr)
    expr = re.sub(r"\bAND\b", "and", expr)
    expr = re.sub(r"\bOR\b", "or", expr)
    expr = re.sub(r"\bNOT\b", "not", expr)
    code = compile(expr, "<where>", "eval")
    return lambda d: bool(eval(code, {}, {"d": d}))


_QUERY = re.compile(
    r"^SELECT\s+(?:TOP\s+(?P<top>\S+)\s+)?(?P<select>.*?)\s+FROM\s+c"
    r"(?:\s+WHERE\s+(?P<where>.*?))?(?:\s+ORDER BY\s+c\.(?P<order>\w+)\s+(?P<dir>ASC|DESC))?\s*$",
    re.S | re.I,
)

# endregion


class FakeContainer:
    def __init__(self, store: "FakeCosmos", name: str):
        self.store = store
        self.name = name

    @property
    def items(self) -> dict[str, dict]:
        return self.store.data.setdefault(self.name, {})

    async def patch_item(self, item, partition_key, patch_operations, filter_predicate=None, no_response=None, **_):
        await asyncio.sleep(0)
        doc = self.items.get(item)
        if doc is None:
            raise cosmos_exceptions.CosmosResourceNotFoundError(status_code=404, message="Not found")
        if filter_predicate:
            where = re.sub(r"^\s*FROM\s+c\s+WHERE\s+", "", filter_predicate, flags=re.I)
            if not _compile_where(where, {})(doc):
                raise cosmos_exceptions.CosmosHttpResponseError(status_code=412, message="Precondition failed")
        for op in patch_operations:
            parts = [p.replace("~1", "/").replace("~0", "~") for p in op["path"].strip("/").split("/")]
            target = doc
            for part in parts[:-1]:
                target = target.setdefault(part, {})
            leaf = parts[-1]
            if op["op"] == "set":
                target[leaf] = copy.deepcopy(op["value"])
            elif op["op"] == "add" and leaf == "-":
                raise AssertionError("unreachable")
            elif op["op"] == "add":
                if isinstance(target.get(leaf), list):
                    target[leaf].append(copy.deepcopy(op["value"]))
                else:
                    target[leaf] = copy.deepcopy(op["value"])
            elif op["op"] == "incr":
                target[leaf] = (target.get(leaf) or 0) + op["value"]
            elif op["op"] == "remove":
                target.pop(leaf, None)
        self.store.touch(doc)
        return None if no_response else copy.deepcopy(doc)


def _normalise_add_ops(operations):
    """Translate '/events/-' appends into the fake's list append form."""
    for op in operations:
        if op["op"] == "add" and op["path"].endswith("/-"):
            yield {**op, "path": op["path"][:-2]}
        else:
            yield op


class _AppendingContainer(FakeContainer):
    async def patch_item(self, item, partition_key, patch_operations, **kwargs):
        return await super().patch_item(item, partition_key, list(_normalise_add_ops(patch_operations)), **kwargs)


class FakeCosmos:
    """Implements the CosmosDBClient surface used by the services."""

    def __init__(self):
        self.data: dict[str, dict[str, dict]] = {}
        self._ts = itertools.count(1)
        self.client = object()

    def touch(self, doc: dict) -> None:
        doc["_ts"] = next(self._ts)
        doc["_etag"] = uuid.uuid4().hex

    def get_container(self, name: str):
        return _AppendingContainer(self, name)

    async def create(self, container: str, item: dict) -> dict:
        items = self.data.setdefault(container, {})
        if item["id"] in items:
            raise cosmos_exceptions.CosmosResourceExistsError(status_code=409, message="Conflict")
        doc = json.loads(json.dumps(item, default=str))
        self.touch(doc)
        items[doc["id"]] = doc
        return copy.deepcopy(doc)

    async def get_by_id(self, container: str, item_id: str) -> Optional[dict]:
        doc = self.data.get(container, {}).get(item_id)
        return copy.deepcopy(doc) if doc else None

    async def update(self, container: str, item: dict) -> dict:
        doc = json.loads(json.dumps(item, default=str))
        self.touch(doc)
        self.data.setdefault(container, {})[doc["id"]] = doc
        return copy.deepcopy(doc)

    async def delete(self, container: str, item_id: str) -> bool:
        return self.data.get(container, {}).pop(item_id, None) is not None

    async def list_all(self, container: str, query=None, parameters=None) -> list[dict]:
        if query:
            return await self.query(container, query, parameters)
        return [copy.deepcopy(d) for d in self.data.get(container, {}).values()]

    async def query(self, container: str, query: str, parameters=None) -> list[dict]:
        params = {p["name"]: p["value"] for p in parameters or []}
        match = _QUERY.match(query.strip())
        assert match, f"Unsupported query: {query}"
        docs = list(self.data.get(container, {}).values())
        if match.group("where"):
            predicate = _compile_where(match.group("where"), params)
            docs = [d for d in docs if predicate(d)]
        if match.group("order"):
            docs.sort(key=lambda d: d.get(match.group("order")) or 0, reverse=match.group("dir").upper() == "DESC")
        top = match.group("top")
        if top:
            docs = docs[: int(params.get(top, top))]
        return [copy.deepcopy(d) for d in docs]


class TokenIssuer:
    """Signs Entra-like access tokens with a local RSA key and serves the matching JWKS."""

    def __init__(self, kid: str = "test-key"):
        self.kid = kid
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.private_key.public_key()))
        public_jwk.update({"kid": kid, "use": "sig", "alg": "RS256"})
        self.jwks = {"keys": [public_jwk]}

    def token(self, *, roles=None, scp: Optional[str] = "user_impersonation", oid: Optional[str] = None,
              azp: str = SPA_CLIENT_ID, aud: str = f"api://{API_CLIENT_ID}", tid: str = TENANT_ID,
              iss: Optional[str] = None, expires_in: int = 3600, key=None, kid: Optional[str] = None,
              idtyp: Optional[str] = None, name: str = "user@contoso.example", extra: Optional[dict] = None) -> str:
        now = int(time.time())
        claims = {
            "aud": aud,
            "iss": iss or f"https://login.microsoftonline.com/{tid}/v2.0",
            "iat": now - 10,
            "nbf": now - 10,
            "exp": now + expires_in,
            "tid": tid,
            "oid": oid or str(uuid.uuid4()),
            "azp": azp,
            "roles": list(roles or []),
            "preferred_username": name,
            "ver": "2.0",
        }
        if scp:
            claims["scp"] = scp
        if idtyp:
            claims["idtyp"] = idtyp
        claims.update(extra or {})
        return jwt.encode(claims, key or self.private_key, algorithm="RS256", headers={"kid": kid or self.kid})


class FakeEvent:
    def __init__(self, event_type: str, executor_id: Optional[str] = None, data: Any = None, error: Any = None):
        self.event_type = event_type
        self.executor_id = executor_id
        self.data = data
        self.error = error
        self.timestamp = datetime.now(timezone.utc)


class EchoPipeline:
    """Echoes its input content, tagged with values from the (runtime-resolved) definition."""

    calls: list[dict] = []

    def __init__(self, definition: dict, delay: float = 0.0, fail: bool = False):
        self.definition = definition
        self.delay = delay
        self.fail = fail

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute_stream(self, content: list[Content]):
        settings = self.definition["executors"][0].get("settings", {})
        EchoPipeline.calls.append({"definition": self.definition, "content": [c.id.canonical_id for c in content]})
        yield FakeEvent("executor_invoked", "echo")
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail:
            yield FakeEvent("executor_failed", "echo", error="boom")
            yield FakeEvent("failed", None, error="Workflow failed: boom")
            return
        output = [
            Content(id=c.id, data={**c.data, "label": settings.get("label"), "output_prefix": settings.get("output_prefix")})
            for c in content
        ]
        yield FakeEvent("executor_completed", "echo", data={"items": len(output)})
        yield FakeEvent("output", "echo", data=output)


class FakeArtifactWriter:
    def __init__(self):
        self.blobs: dict[str, bytes] = {}

    async def write(self, execution_id: str, payload: bytes) -> dict:
        path = f"executions/{execution_id}/result.json"
        reused = path in self.blobs
        if not reused:
            self.blobs[path] = payload
        import hashlib
        return {
            "url": f"https://acct.blob.core.windows.net/content/{path}",
            "container": "content",
            "blob_path": path,
            "etag": "0x1",
            "version_id": None,
            "size_bytes": len(self.blobs[path]),
            "sha256": hashlib.sha256(self.blobs[path]).hexdigest(),
            "content_type": "application/json",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "reused": reused,
        }

    async def close(self):
        pass
