"""Tests for secret references, secret detection/redaction and log redaction."""

import logging

import pytest

from contentflow.executors.pass_through import PassThroughExecutor
from contentflow.utils import secrets as secrets_module
from contentflow.utils.logging import SensitiveDataFilter
from contentflow.utils.secrets import (
    REDACTED,
    SecretResolutionError,
    find_literal_secrets,
    redact_secrets,
    redact_text,
    resolve_keyvault_reference,
)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("AZURE_KEY_VAULT_URL", raising=False)
    monkeypatch.delenv("AZURE_KEY_VAULT_ENDPOINT", raising=False)
    secrets_module.clear_secret_cache()


PIPELINE = {
    "pipeline": {
        "executors": [
            {"id": "retrieve", "type": "content_retriever", "settings": {
                "blob_storage_account_key": "literal-account-key",
                "blob_storage_credential_type": "azure_key_credential",
                "max_tokens": 500,
            }},
            {"id": "search", "type": "ai_search_output", "settings": {
                "ai_search_api_key": "${keyvault:search-key}",
                "api_key": "${OPENAI_KEY}",
                "password": "",
                "output_key": "result",
            }},
        ]
    }
}


def test_find_literal_secrets_flags_only_literal_credentials():
    found = find_literal_secrets(PIPELINE)
    assert found == ["pipeline.executors[0].settings.blob_storage_account_key"]


def test_redact_secrets_masks_literals_and_keeps_references():
    redacted, count = redact_secrets(PIPELINE)
    retrieve, search = redacted["pipeline"]["executors"]
    assert count == 1
    assert retrieve["settings"]["blob_storage_account_key"] == REDACTED
    assert retrieve["settings"]["max_tokens"] == 500
    assert search["settings"]["ai_search_api_key"] == "${keyvault:search-key}"
    assert search["settings"]["api_key"] == "${OPENAI_KEY}"
    # input is not mutated
    assert PIPELINE["pipeline"]["executors"][0]["settings"]["blob_storage_account_key"] == "literal-account-key"


def test_redacted_placeholder_is_itself_a_literal_secret():
    assert find_literal_secrets({"api_key": REDACTED}) == ["api_key"]


@pytest.mark.parametrize("text, leaked", [
    ("Authorization: Bearer eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlLXZhbHVl", "eyJhbGci"),
    ("https://acct.blob.core.windows.net/c/b.pdf?sv=2024&sig=AbC%2Bdef123&se=2026", "AbC%2Bdef123"),
    ("DefaultEndpointsProtocol=https;AccountName=a;AccountKey=c2VjcmV0a2V5PT0=;EndpointSuffix=x", "c2VjcmV0a2V5PT0="),
    ("applicant ssn 123-45-6789 found", "123-45-6789"),
    ("masked ssn xxx-xx-9456 found", "xxx-xx-9456"),
])
def test_redact_text_masks_sensitive_values(text, leaked):
    assert leaked not in redact_text(text)


def test_redact_text_keeps_ordinary_text():
    text = "Processed 3 documents on 2026-12-07 for pipeline invoices"
    assert redact_text(text) == text


def test_keyvault_reference_requires_configured_vault():
    with pytest.raises(SecretResolutionError):
        resolve_keyvault_reference("my-secret")


def test_keyvault_reference_rejects_invalid_names(monkeypatch):
    monkeypatch.setenv("AZURE_KEY_VAULT_URL", "https://kv.vault.azure.net")
    for name in ("", "../x", "a b", "name/notaversion"):
        with pytest.raises(SecretResolutionError):
            resolve_keyvault_reference(name)


def test_executor_setting_resolves_keyvault_reference(monkeypatch):
    calls = []

    def fake_get(vault_url, name, version):
        calls.append((vault_url, name, version))
        return "s3cr3t"

    monkeypatch.setenv("AZURE_KEY_VAULT_URL", "https://kv.vault.azure.net")
    monkeypatch.setattr(secrets_module._keyvault_cache, "get", fake_get)
    executor = PassThroughExecutor(id="p", settings={
        "api_key": "${keyvault:openai-key}",
        "other": "${keyvault:openai-key/0123456789abcdef0123456789abcdef}",
    })
    assert executor.get_setting("api_key") == "s3cr3t"
    assert executor.get_setting("other") == "s3cr3t"
    assert calls == [
        ("https://kv.vault.azure.net/", "openai-key", None),
        ("https://kv.vault.azure.net/", "openai-key", "0123456789abcdef0123456789abcdef"),
    ]


def test_executor_keyvault_failure_does_not_fall_back_to_reference(monkeypatch):
    executor = PassThroughExecutor(id="p", settings={"api_key": "${keyvault:openai-key}"})
    with pytest.raises(SecretResolutionError):
        executor.get_setting("api_key")


def test_sensitive_data_filter_redacts_log_records():
    record = logging.LogRecord("contentflow.test", logging.INFO, __file__, 1,
                               "calling %s with %s", ("https://x/b?sig=SECRETSIG", "Bearer abc.def.ghi"), None)
    assert SensitiveDataFilter().filter(record) is True
    message = record.getMessage()
    assert "SECRETSIG" not in message and "abc.def.ghi" not in message
