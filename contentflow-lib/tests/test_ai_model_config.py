"""Unit tests for deployment-level chat model configuration (issue #62)."""

import pytest

from contentflow.executors.azure_openai_agent_executor import AzureOpenAIAgentExecutor
from contentflow.executors.cross_document_comparison import CrossDocumentComparisonExecutor
from contentflow.utils.ai_model_config import (
    DEFAULT_MODEL_DEPLOYMENT_NAME,
    get_default_model_deployment,
    resolve_model_deployment,
    resolve_openai_endpoint,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in ("AZURE_OPENAI_DEPLOYMENT_NAME", "AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_RETIRED_DEPLOYMENTS"):
        monkeypatch.delenv(var, raising=False)


def test_default_is_gpt_6_1_sol():
    assert DEFAULT_MODEL_DEPLOYMENT_NAME == "gpt-6.1-sol"
    assert resolve_model_deployment(None) == "gpt-6.1-sol"
    assert resolve_model_deployment("  ") == "gpt-6.1-sol"


def test_deployment_env_var_overrides_default(monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT_NAME", "my-chat-model")
    assert resolve_model_deployment(None) == "my-chat-model"


def test_explicit_setting_wins_over_deployment_default(monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT_NAME", "my-chat-model")
    assert resolve_model_deployment("pipeline-model") == "pipeline-model"


def test_unresolved_placeholder_falls_back_to_default():
    assert resolve_model_deployment("${AZURE_OPENAI_DEPLOYMENT_NAME}") == "gpt-6.1-sol"


@pytest.mark.parametrize("value", ["bad name!", "-leading-dash", "x" * 65])
def test_invalid_setting_falls_back_to_deployment_default(monkeypatch, value):
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT_NAME", "my-chat-model")
    assert resolve_model_deployment(value) == "my-chat-model"


def test_invalid_deployment_env_var_falls_back_to_builtin_default(monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT_NAME", "not valid")
    assert get_default_model_deployment() == "gpt-6.1-sol"


@pytest.mark.parametrize("retired", ["gpt-4.1-mini", "GPT-4.1", "gpt-4.1-nano"])
def test_retired_model_falls_back_to_deployment_default(retired):
    assert resolve_model_deployment(retired, executor_id="x") == "gpt-6.1-sol"


def test_retired_list_is_configurable(monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_RETIRED_DEPLOYMENTS", "")
    assert resolve_model_deployment("gpt-4.1-mini") == "gpt-4.1-mini"

    monkeypatch.setenv("AZURE_OPENAI_RETIRED_DEPLOYMENTS", "old-model, other-old")
    assert resolve_model_deployment("gpt-4.1-mini") == "gpt-4.1-mini"
    assert resolve_model_deployment("other-old") == "gpt-6.1-sol"


def test_explicit_deployment_default_is_kept_even_if_listed_as_retired(monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT_NAME", "gpt-4.1-mini")
    assert resolve_model_deployment("gpt-4.1-mini") == "gpt-4.1-mini"


def test_endpoint_resolution(monkeypatch):
    assert resolve_openai_endpoint(None) is None
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://env.openai.azure.com/")
    assert resolve_openai_endpoint(None) == "https://env.openai.azure.com/"
    assert resolve_openai_endpoint("${AZURE_OPENAI_ENDPOINT_UNSET}") == "https://env.openai.azure.com/"
    assert resolve_openai_endpoint("https://explicit.openai.azure.com/") == "https://explicit.openai.azure.com/"


def test_agent_executor_uses_deployment_configuration(monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://env.openai.azure.com/")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT_NAME", "deployment-model")

    executor = AzureOpenAIAgentExecutor(id="agent", settings={})
    assert executor.deployment_name == "deployment-model"
    assert executor.endpoint == "https://env.openai.azure.com/"

    templated = AzureOpenAIAgentExecutor(
        id="agent2", settings={"deployment_name": "${AZURE_OPENAI_DEPLOYMENT_NAME}"}
    )
    assert templated.deployment_name == "deployment-model"

    legacy = AzureOpenAIAgentExecutor(id="agent3", settings={"deployment_name": "gpt-4.1-mini"})
    assert legacy.deployment_name == "deployment-model"


def test_cross_document_comparison_no_longer_requires_deployment_name():
    executor = CrossDocumentComparisonExecutor(id="compare", settings={})
    assert executor.deployment_name == "gpt-6.1-sol"
