"""In-memory stand-ins for the Cosmos DB and Storage queue clients the worker uses."""
import copy
import threading
import time
import uuid
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

from azure.core import MatchConditions
from azure.core.exceptions import HttpResponseError, ResourceNotFoundError
from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)


class FakeContainer:
    """Implements the Cosmos container operations the worker calls, including ETag conditions."""

    def __init__(self, name: str):
        self.name = name
        self.items: Dict[str, Dict[str, Any]] = {}
        self.fail: Dict[str, Exception] = {}
        self._lock = threading.Lock()

    def _maybe_fail(self, operation: str):
        if operation in self.fail:
            raise self.fail[operation]

    def _store(self, body: Dict[str, Any]) -> Dict[str, Any]:
        doc = copy.deepcopy(body)
        doc["_etag"] = uuid.uuid4().hex
        doc["_ts"] = int(time.time())
        self.items[doc["id"]] = doc
        return copy.deepcopy(doc)

    def _check_etag(self, item: str, etag: Optional[str], match_condition):
        if etag is not None and match_condition == MatchConditions.IfNotModified:
            if self.items[item].get("_etag") != etag:
                raise CosmosAccessConditionFailedError(status_code=412, message="Precondition failed")

    def create_item(self, body: Dict[str, Any], **kwargs):
        with self._lock:
            self._maybe_fail("create_item")
            if body["id"] in self.items:
                raise CosmosResourceExistsError(status_code=409, message="Conflict")
            return self._store(body)

    def read_item(self, item: str, partition_key: str, **kwargs):
        with self._lock:
            self._maybe_fail("read_item")
            if item not in self.items:
                raise CosmosResourceNotFoundError(status_code=404, message="Not found")
            return copy.deepcopy(self.items[item])

    def upsert_item(self, body: Dict[str, Any], **kwargs):
        with self._lock:
            self._maybe_fail("upsert_item")
            return self._store(body)

    def replace_item(self, item: str, body: Dict[str, Any], etag: Optional[str] = None, match_condition=None, **kwargs):
        with self._lock:
            self._maybe_fail("replace_item")
            if item not in self.items:
                raise CosmosResourceNotFoundError(status_code=404, message="Not found")
            self._check_etag(item, etag, match_condition)
            return self._store(body)

    def delete_item(self, item: str, partition_key: str, etag: Optional[str] = None, match_condition=None, **kwargs):
        with self._lock:
            self._maybe_fail("delete_item")
            if item not in self.items:
                raise CosmosResourceNotFoundError(status_code=404, message="Not found")
            self._check_etag(item, etag, match_condition)
            del self.items[item]

    def query_items(self, query: str, **kwargs):
        # Only the enabled-vaults query is used by the worker
        assert "c.enabled = true" in query
        return [{"id": d["id"], "pipeline_id": d["pipeline_id"]} for d in self.items.values() if d.get("enabled") is True]


class _FakeDatabase:
    def __init__(self, client: "FakeCosmosClient"):
        self._client = client

    def get_container_client(self, name: str) -> FakeContainer:
        return self._client.container(name)


class FakeCosmosClient:
    def __init__(self):
        self.containers: Dict[str, FakeContainer] = {}

    def container(self, name: str) -> FakeContainer:
        if name not in self.containers:
            self.containers[name] = FakeContainer(name)
        return self.containers[name]

    def get_database_client(self, name: str) -> _FakeDatabase:
        return _FakeDatabase(self)


class FakeAzureQueue:
    """Implements the azure.storage.queue.QueueClient calls the worker uses, with pop receipts,
    visibility timeouts and dequeue counts."""

    def __init__(self, exists: bool = True):
        self.exists = exists
        self.messages: Dict[str, Dict[str, Any]] = {}
        self.receive_calls: List[Dict[str, Any]] = []
        self.update_calls: List[Dict[str, Any]] = []
        self.fail_send = False
        self._lock = threading.Lock()

    def send_message(self, content: str, visibility_timeout: Optional[int] = None, **kwargs):
        if self.fail_send:
            raise HttpResponseError(message="queue unavailable")
        message_id = uuid.uuid4().hex
        with self._lock:
            self.messages[message_id] = {
                "content": content,
                "dequeue_count": 0,
                "pop_receipt": None,
                "visible_at": time.monotonic() + (visibility_timeout or 0),
            }
        return SimpleNamespace(id=message_id)

    def receive_messages(self, max_messages: int = 1, visibility_timeout: int = 30, **kwargs):
        self.receive_calls.append({"max_messages": max_messages, "visibility_timeout": visibility_timeout})
        now = time.monotonic()
        received = []
        with self._lock:
            for message_id, record in self.messages.items():
                if len(received) >= max_messages:
                    break
                if record["visible_at"] > now:
                    continue
                record["dequeue_count"] += 1
                record["pop_receipt"] = uuid.uuid4().hex
                record["visible_at"] = now + visibility_timeout
                received.append(SimpleNamespace(id=message_id, content=record["content"],
                                                pop_receipt=record["pop_receipt"],
                                                dequeue_count=record["dequeue_count"]))
        return iter(received)

    def _check(self, message_id: str, pop_receipt: str):
        record = self.messages.get(message_id)
        if record is None or record["pop_receipt"] != pop_receipt:
            raise ResourceNotFoundError(message="The specified message does not exist or the pop receipt is invalid")
        return record

    def update_message(self, message, pop_receipt: str, visibility_timeout: int = 0, **kwargs):
        message_id = getattr(message, "id", message)
        with self._lock:
            record = self._check(message_id, pop_receipt)
            record["pop_receipt"] = uuid.uuid4().hex
            record["visible_at"] = time.monotonic() + visibility_timeout
            self.update_calls.append({"id": message_id, "visibility_timeout": visibility_timeout})
            return SimpleNamespace(id=message_id, pop_receipt=record["pop_receipt"])

    def delete_message(self, message, pop_receipt: str, **kwargs):
        message_id = getattr(message, "id", message)
        with self._lock:
            self._check(message_id, pop_receipt)
            del self.messages[message_id]

    def get_queue_properties(self):
        if not self.exists:
            raise ResourceNotFoundError(message="The specified queue does not exist")
        return SimpleNamespace(approximate_message_count=len(self.messages))

    # test helpers
    def make_visible(self):
        with self._lock:
            for record in self.messages.values():
                record["visible_at"] = 0

    def visible_count(self) -> int:
        now = time.monotonic()
        return sum(1 for r in self.messages.values() if r["visible_at"] <= now)
