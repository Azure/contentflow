"""
Deployment-level configuration for the chat model used by ContentFlow's AI executors.

The model is resolved at runtime so it can be changed per deployment (for example when
a model is retired) without code or pipeline changes:

1. ``deployment_name`` set explicitly on the executor (pipeline YAML).
2. ``AZURE_OPENAI_DEPLOYMENT_NAME`` environment variable (set per deployment by the infra).
3. ``DEFAULT_MODEL_DEPLOYMENT_NAME``.

Invalid values, unresolved ``${VAR}`` placeholders and deployments of retired models fall
back to the deployment default with a warning.
"""

import logging
import os
import re
from typing import Optional

logger = logging.getLogger("contentflow.utils.ai_model_config")

DEFAULT_MODEL_DEPLOYMENT_NAME = "gpt-6.1-sol"

MODEL_DEPLOYMENT_ENV_VAR = "AZURE_OPENAI_DEPLOYMENT_NAME"
OPENAI_ENDPOINT_ENV_VAR = "AZURE_OPENAI_ENDPOINT"
RETIRED_MODEL_DEPLOYMENTS_ENV_VAR = "AZURE_OPENAI_RETIRED_DEPLOYMENTS"

# Deployment names of retired/legacy models that previous ContentFlow versions used by default.
# Override with a comma-separated AZURE_OPENAI_RETIRED_DEPLOYMENTS (set it to "" to disable).
DEFAULT_RETIRED_MODEL_DEPLOYMENTS = ("gpt-4.1-mini", "gpt-4.1", "gpt-4.1-nano")

# Azure OpenAI deployment names: letters, digits, '.', '_' and '-', up to 64 characters.
_DEPLOYMENT_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _clean(value: Optional[str]) -> Optional[str]:
    """Normalize a configured value, treating empty strings and unresolved ${VAR} placeholders as unset."""
    if value is None:
        return None
    value = str(value).strip()
    if not value or (value.startswith("${") and value.endswith("}")):
        return None
    return value


def is_valid_deployment_name(value: Optional[str]) -> bool:
    """Return True if ``value`` is a syntactically valid Azure OpenAI deployment name."""
    return bool(value) and bool(_DEPLOYMENT_NAME_PATTERN.match(value))


def get_retired_model_deployments() -> frozenset:
    """Deployment names treated as retired (case-insensitive)."""
    configured = os.getenv(RETIRED_MODEL_DEPLOYMENTS_ENV_VAR)
    names = DEFAULT_RETIRED_MODEL_DEPLOYMENTS if configured is None else configured.split(",")
    return frozenset(name.strip().lower() for name in names if name.strip())


def get_default_model_deployment() -> str:
    """Return the deployment's default chat model deployment name."""
    configured = _clean(os.getenv(MODEL_DEPLOYMENT_ENV_VAR))
    if configured is None:
        return DEFAULT_MODEL_DEPLOYMENT_NAME
    if not is_valid_deployment_name(configured):
        logger.warning(
            f"Invalid {MODEL_DEPLOYMENT_ENV_VAR} value '{configured}'; "
            f"falling back to '{DEFAULT_MODEL_DEPLOYMENT_NAME}'."
        )
        return DEFAULT_MODEL_DEPLOYMENT_NAME
    return configured


def resolve_model_deployment(value: Optional[str] = None, executor_id: Optional[str] = None) -> str:
    """
    Resolve the chat model deployment name for an executor.

    Args:
        value: The executor's ``deployment_name`` setting, if any.
        executor_id: Executor id, used for log messages.

    Returns:
        The deployment name to use.
    """
    default = get_default_model_deployment()
    requested = _clean(value)
    source = f"executor '{executor_id}'" if executor_id else "executor"

    if requested is None:
        return default

    if not is_valid_deployment_name(requested):
        logger.warning(
            f"{source}: invalid deployment_name '{requested}'; using deployment default '{default}'."
        )
        return default

    if requested.lower() in get_retired_model_deployments() and requested != default:
        logger.warning(
            f"{source}: deployment_name '{requested}' refers to a retired model; "
            f"using deployment default '{default}'. Update the pipeline or set "
            f"{RETIRED_MODEL_DEPLOYMENTS_ENV_VAR} to change this behavior."
        )
        return default

    return requested


def resolve_openai_endpoint(value: Optional[str] = None) -> Optional[str]:
    """
    Resolve the Azure OpenAI endpoint for an executor.

    Uses the executor's ``endpoint`` setting when set, otherwise the deployment's
    ``AZURE_OPENAI_ENDPOINT``. Returns None if neither is configured.
    """
    return _clean(value) or _clean(os.getenv(OPENAI_ENDPOINT_ENV_VAR))


# Request options some models reject (e.g. reasoning models don't accept 'temperature'),
# mapped from the service's parameter name to the executor option name.
_UNSUPPORTED_OPTION_PATTERN = re.compile(r"Unsupported (?:parameter|value): '([A-Za-z_]+)'")
_OPTION_NAMES = {
    "temperature": "temperature",
    "top_p": "top_p",
    "max_tokens": "max_tokens",
    "max_output_tokens": "max_tokens",
    "max_completion_tokens": "max_tokens",
}


def get_unsupported_option(error: BaseException) -> Optional[str]:
    """Return the agent option the model rejected, if ``error`` (or its cause chain) reports one."""
    seen = set()
    current: Optional[BaseException] = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        match = _UNSUPPORTED_OPTION_PATTERN.search(str(current))
        if match:
            return _OPTION_NAMES.get(match.group(1))
        current = current.__cause__ or current.__context__
    return None
