"""Unit tests for deployment-level chat model configuration (issue #62)."""

import pytest

from contentflow.executors.azure_openai_agent_executor import AzureOpenAIAgentExecutor
from contentflow.executors.cross_document_comparison import CrossDocumentComparisonExecutor
from contentflow.utils.ai_model_config import (
    DEFAULT_MODEL_DEPLOYMENT_NAME,
    get_unsupported_option,
    get_default_model_deployment,
    resolve_model_deployment,
    resolve_openai_endpoint,
    resolve_content_understanding_endpoint,
    resolve_content_understanding_model_deployments,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in ("AZURE_OPENAI_DEPLOYMENT_NAME", "AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_RETIRED_DEPLOYMENTS",
                "AZURE_CONTENT_UNDERSTANDING_ENDPOINT", "AZURE_CONTENT_UNDERSTANDING_COMPLETION_MODEL",
                "AZURE_CONTENT_UNDERSTANDING_COMPLETION_DEPLOYMENT", "AZURE_CONTENT_UNDERSTANDING_EMBEDDING_MODEL",
                "AZURE_CONTENT_UNDERSTANDING_EMBEDDING_DEPLOYMENT"):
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


def test_get_unsupported_option_parses_service_errors():
    assert get_unsupported_option(Exception("Error code: 400 - Unsupported parameter: 'temperature' is not supported with this model.")) == "temperature"
    assert get_unsupported_option(Exception("Unsupported value: 'top_p' does not support 0.5 with this model.")) == "top_p"
    assert get_unsupported_option(Exception("Unsupported parameter: 'max_output_tokens' ...")) == "max_tokens"
    assert get_unsupported_option(Exception("Error code: 429 - Rate limit")) is None

    try:
        try:
            raise ValueError("Unsupported parameter: 'temperature' is not supported with this model.")
        except ValueError as inner:
            raise RuntimeError("service failed to complete the prompt") from inner
    except RuntimeError as outer:
        assert get_unsupported_option(outer) == "temperature"


async def test_agent_executor_drops_option_rejected_by_model(monkeypatch):
    from aiohttp import web

    requests = []

    async def responses(request):
        body = await request.json()
        requests.append(body)
        if "temperature" in body:
            return web.json_response(status=400, data={"error": {
                "message": "Unsupported parameter: 'temperature' is not supported with this model.",
                "type": "invalid_request_error", "param": "temperature", "code": "unsupported_parameter"}})
        return web.json_response({
            "id": "resp_1", "object": "response", "created_at": 0, "status": "completed", "model": body["model"],
            "output": [{"type": "message", "id": "msg_1", "status": "completed", "role": "assistant",
                        "content": [{"type": "output_text", "text": "positive", "annotations": []}]}],
            "parallel_tool_calls": False, "tool_choice": "auto", "tools": [],
            "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2,
                      "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}}})

    app = web.Application()
    app.router.add_post("/{tail:.*}", responses)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        executor = AzureOpenAIAgentExecutor(id="agent", settings={
            "endpoint": f"http://127.0.0.1:{port}/", "credential_type": "azure_key_credential", "api_key": "k",
            "temperature": 0.2, "max_tokens": 600, "max_retries": 0,
        })
        text, _ = await executor._run_agent("hello")
    finally:
        await runner.cleanup()

    assert text == "positive"
    assert len(requests) == 2
    assert requests[0]["temperature"] == 0.2 and "temperature" not in requests[1]
    assert requests[1]["model"] == "gpt-6.1-sol" and requests[1]["max_output_tokens"] == 600


CU_DEFAULTS = {
    "gpt-5.2": "gpt-5.2",
    "text-embedding-3-large": "text-embedding-3-large",
    "prebuilt-analyzer-completion": "gpt-5.2",
    "prebuilt-analyzer-completion-mini": "gpt-5.2",
    "prebuilt-analyzer-embedding": "text-embedding-3-large",
}


@pytest.mark.parametrize("value", [None, "", "${CU_MAPPINGS}"])
def test_content_understanding_defaults_to_gpt_5_2(value):
    assert resolve_content_understanding_model_deployments(value) == CU_DEFAULTS


def test_content_understanding_defaults_are_configurable(monkeypatch):
    monkeypatch.setenv("AZURE_CONTENT_UNDERSTANDING_COMPLETION_DEPLOYMENT", "cu-completion")
    monkeypatch.setenv("AZURE_CONTENT_UNDERSTANDING_EMBEDDING_MODEL", "text-embedding-3-small")
    assert resolve_content_understanding_model_deployments(None) == {
        "gpt-5.2": "cu-completion",
        "text-embedding-3-small": "text-embedding-3-small",
        "prebuilt-analyzer-completion": "cu-completion",
        "prebuilt-analyzer-completion-mini": "cu-completion",
        "prebuilt-analyzer-embedding": "text-embedding-3-small",
    }


def test_content_understanding_explicit_mappings_override_defaults():
    mappings = resolve_content_understanding_model_deployments(
        '{"gpt-5.2": "my-52", "prebuilt-analyzer-completion-mini": "my-52-fast", "custom-model": "custom"}'
    )
    assert mappings["gpt-5.2"] == "my-52"
    assert mappings["prebuilt-analyzer-completion-mini"] == "my-52-fast"
    assert mappings["prebuilt-analyzer-completion"] == "gpt-5.2"
    assert mappings["custom-model"] == "custom"


def test_content_understanding_legacy_gpt_4_1_mappings_use_gpt_5_2_defaults():
    legacy = '{"gpt-4.1":"gpt-4.1","gpt-4.1-mini":"gpt-4.1-mini","text-embedding-3-large":"text-embedding-3-large"}'
    assert resolve_content_understanding_model_deployments(legacy) == CU_DEFAULTS


def test_content_understanding_invalid_mappings_fall_back_to_defaults():
    assert resolve_content_understanding_model_deployments("{not json") == CU_DEFAULTS
    assert resolve_content_understanding_model_deployments('["gpt-5.2"]') == CU_DEFAULTS


def test_content_understanding_endpoint_resolution(monkeypatch):
    assert resolve_content_understanding_endpoint("https://<foundry-resource>.services.ai.azure.com/") is None
    monkeypatch.setenv("AZURE_CONTENT_UNDERSTANDING_ENDPOINT", "https://env.services.ai.azure.com/")
    assert resolve_content_understanding_endpoint("https://<foundry-resource>.services.ai.azure.com/") == "https://env.services.ai.azure.com/"
    assert resolve_content_understanding_endpoint(None) == "https://env.services.ai.azure.com/"
    assert resolve_content_understanding_endpoint("https://explicit.services.ai.azure.com/") == "https://explicit.services.ai.azure.com/"


def test_content_understanding_executor_uses_deployment_configuration(monkeypatch):
    from contentflow.executors.azure_content_understanding_extractor import AzureContentUnderstandingExtractorExecutor

    with pytest.raises(ValueError, match="AZURE_CONTENT_UNDERSTANDING_ENDPOINT"):
        AzureContentUnderstandingExtractorExecutor(id="cu", settings={})

    monkeypatch.setenv("AZURE_CONTENT_UNDERSTANDING_ENDPOINT", "https://env.services.ai.azure.com/")
    executor = AzureContentUnderstandingExtractorExecutor(id="cu", settings={})
    assert executor.content_understanding_endpoint == "https://env.services.ai.azure.com/"
    assert executor.content_understanding_model_mappings == CU_DEFAULTS
