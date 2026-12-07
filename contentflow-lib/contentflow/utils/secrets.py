"""
Secret handling for pipeline definitions, executor settings and logs.

- Executor settings may reference secrets instead of holding literal values:
    ``${keyvault:<secret-name>}`` or ``${keyvault:<secret-name>/<version>}`` resolves the
    secret from the Key Vault at ``AZURE_KEY_VAULT_URL`` with the workload's managed identity.
    ``${ENV_VAR}`` resolves an environment variable (existing behaviour).
- Settings whose names denote credentials (``api_key``, ``password``, ``sas_token``, ...) must
  hold such a reference. ``find_literal_secrets`` reports violations and ``redact_secrets``
  masks literal values before definitions are returned to callers.
- ``redact_text`` masks bearer tokens, SAS signatures, account keys and SSN-like values in
  free text such as log messages and error strings.
"""

import copy
import logging
import os
import re
import threading
import time
from typing import Any, Optional, Tuple

logger = logging.getLogger("contentflow.utils.secrets")

REDACTED = "***REDACTED***"
KEYVAULT_REFERENCE_PREFIX = "keyvault:"
KEY_VAULT_URL_ENV_VARS = ("AZURE_KEY_VAULT_URL", "AZURE_KEY_VAULT_ENDPOINT")

_SECRET_SETTING_NAME = re.compile(
    r"(?i)(^|_)(api_?key|account_key|access_key|subscription_key|credential_key|cosmos_key|"
    r"primary_key|secondary_key|private_key|client_secret|secret|password|passwd|"
    r"sas_token|sas|token|connection_string)$"
)
_REFERENCE = re.compile(r"^\$\{[^${}]+\}$")
_KEYVAULT_SECRET_NAME = re.compile(r"^[0-9A-Za-z-]{1,127}(/[0-9a-fA-F]{32})?$")


class SecretResolutionError(RuntimeError):
    """Raised when a secret reference cannot be resolved."""


def is_secret_setting_name(name: Any) -> bool:
    """Return True if a setting name denotes a credential."""
    return isinstance(name, str) and bool(_SECRET_SETTING_NAME.search(name))


def is_secret_reference(value: Any) -> bool:
    """Return True if the value is a ``${...}`` reference rather than a literal."""
    return isinstance(value, str) and bool(_REFERENCE.match(value.strip()))


def _is_literal_secret(value: Any) -> bool:
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, str):
        return value.strip() != "" and not is_secret_reference(value)
    return isinstance(value, (int, float))


def find_literal_secrets(obj: Any, path: str = "") -> list[str]:
    """Return the paths of credential settings that hold literal values."""
    found: list[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            child = f"{path}.{key}" if path else str(key)
            if is_secret_setting_name(key) and _is_literal_secret(value):
                found.append(child)
            else:
                found.extend(find_literal_secrets(value, child))
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            found.extend(find_literal_secrets(value, f"{path}[{index}]"))
    return found


def redact_secrets(obj: Any) -> Tuple[Any, int]:
    """Return a copy of ``obj`` with literal credential values masked, and the number masked."""
    count = 0

    def _walk(value: Any) -> Any:
        nonlocal count
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                if is_secret_setting_name(key) and _is_literal_secret(item):
                    result[key] = REDACTED
                    count += 1
                else:
                    result[key] = _walk(item)
            return result
        if isinstance(value, list):
            return [_walk(item) for item in value]
        return value

    return _walk(copy.deepcopy(obj)), count


_TEXT_PATTERNS = [
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "***JWT***"),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9\-._~+/]+=*"), r"\1 ***"),
    (re.compile(r"(?i)([?&](?:sig|signature)=)[^&\s\"'<>]+"), r"\1***"),
    (re.compile(r"(?i)\b(AccountKey|SharedAccessKey|SharedAccessSignature|password|pwd)=[^;&\s\"'<>]+"), r"\1=***"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "***-**-****"),
    (re.compile(r"(?i)\b(?:x{3}|\*{3})-(?:x{2}|\*{2})-\d{4}\b"), "***-**-****"),
]


def redact_text(text: Any) -> Any:
    """Mask tokens, signatures, keys and SSN-like values in free text."""
    if not isinstance(text, str) or not text:
        return text
    for pattern, replacement in _TEXT_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class _KeyVaultSecretCache:
    """Thread-safe Key Vault secret resolver with a short-lived in-memory cache."""

    def __init__(self, ttl_seconds: int = 300):
        self._ttl = ttl_seconds
        self._lock = threading.Lock()
        self._clients: dict[str, Any] = {}
        self._values: dict[tuple[str, str], tuple[float, str]] = {}

    def _client(self, vault_url: str):
        client = self._clients.get(vault_url)
        if client is None:
            from azure.keyvault.secrets import SecretClient
            from .credential_provider import get_azure_credential

            client = SecretClient(vault_url=vault_url, credential=get_azure_credential())
            self._clients[vault_url] = client
        return client

    def get(self, vault_url: str, name: str, version: Optional[str]) -> str:
        cache_key = (vault_url, f"{name}/{version or ''}")
        now = time.monotonic()
        with self._lock:
            cached = self._values.get(cache_key)
            if cached and cached[0] > now:
                return cached[1]
            client = self._client(vault_url)
        secret = client.get_secret(name, version)
        if secret.value is None:
            raise SecretResolutionError(f"Key Vault secret '{name}' has no value")
        with self._lock:
            self._values[cache_key] = (now + self._ttl, secret.value)
        return secret.value

    def clear(self) -> None:
        with self._lock:
            self._values.clear()
            self._clients.clear()


_keyvault_cache = _KeyVaultSecretCache()


def get_key_vault_url() -> str:
    for env_var in KEY_VAULT_URL_ENV_VARS:
        value = os.getenv(env_var, "").strip()
        if value:
            return value if value.endswith("/") else value + "/"
    return ""


def resolve_keyvault_reference(reference: str) -> str:
    """Resolve ``<secret-name>`` or ``<secret-name>/<version>`` from the configured Key Vault."""
    reference = (reference or "").strip()
    if not _KEYVAULT_SECRET_NAME.match(reference):
        raise SecretResolutionError("Invalid Key Vault secret reference")
    vault_url = get_key_vault_url()
    if not vault_url:
        raise SecretResolutionError(
            "Key Vault secret reference used but AZURE_KEY_VAULT_URL is not configured"
        )
    name, _, version = reference.partition("/")
    try:
        return _keyvault_cache.get(vault_url, name, version or None)
    except SecretResolutionError:
        raise
    except Exception as e:
        # Do not include the underlying error text; it may contain request details.
        logger.error(f"Failed to resolve Key Vault secret '{name}': {type(e).__name__}")
        raise SecretResolutionError(f"Failed to resolve Key Vault secret '{name}'") from e


def clear_secret_cache() -> None:
    _keyvault_cache.clear()
