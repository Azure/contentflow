"""
Chat-completion connector for Azure OpenAI / Azure AI Foundry model deployments.

Used by the preview knowledge-graph executors. ``chat_completion()`` returns the OpenAI SDK
response object (``response.choices[0].message.content``).
"""

import logging
from typing import Any, Dict, List, Optional

from .base import ConnectorBase
from ..utils.ai_model_config import resolve_openai_endpoint

logger = logging.getLogger("contentflow.lib.connectors.ai_inference")

COGNITIVE_SERVICES_SCOPE = "https://cognitiveservices.azure.com/.default"


class AIInferenceConnector(ConnectorBase):
    """
    Connector for chat completions on an Azure OpenAI compatible endpoint.
    
    Settings:
        - endpoint: Azure OpenAI / AI Services endpoint (default: AZURE_OPENAI_ENDPOINT)
        - credential_type: 'default_azure_credential' (Entra ID) or 'azure_key_credential'
        - api_key: API key (required for azure_key_credential)
        - api_version: API version (default: 2024-10-21)
    """
    
    def __init__(self, name: str, settings: Optional[Dict[str, Any]] = None, **kwargs):
        super().__init__(name=name, connector_type="ai_inference", settings=settings, **kwargs)
        self.endpoint = resolve_openai_endpoint(self._resolve_setting("endpoint", required=False))
        self.credential_type = self._resolve_setting("credential_type", required=False,
                                                     default="default_azure_credential")
        if self.credential_type not in ("default_azure_credential", "azure_key_credential"):
            raise ValueError(f"Unsupported credential type: {self.credential_type}")
        self.api_key = self._resolve_setting("api_key", required=self.credential_type == "azure_key_credential")
        self.api_version = self._resolve_setting("api_version", required=False, default="2024-10-21")
        self._client = None
    
    async def initialize(self) -> None:
        """Create the async OpenAI client (no network call)."""
        if self._client is not None:
            return
        if not self.endpoint:
            raise ValueError(f"Connector '{self.name}': an endpoint is required (setting or AZURE_OPENAI_ENDPOINT)")
        from openai import AsyncAzureOpenAI
        
        kwargs: Dict[str, Any] = {"azure_endpoint": self.endpoint, "api_version": self.api_version}
        if self.credential_type == "azure_key_credential":
            kwargs["api_key"] = self.api_key
        else:
            from azure.identity import get_bearer_token_provider
            from ..utils.credential_provider import get_azure_credential
            kwargs["azure_ad_token_provider"] = get_bearer_token_provider(get_azure_credential(), COGNITIVE_SERVICES_SCOPE)
        self._client = AsyncAzureOpenAI(**kwargs)
    
    async def chat_completion(
        self,
        messages: List[Dict[str, Any]],
        model: str,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        **kwargs: Any,
    ) -> Any:
        """Run a chat completion against the deployment named ``model``."""
        await self.initialize()
        options: Dict[str, Any] = dict(kwargs)
        if temperature is not None:
            options["temperature"] = temperature
        if max_tokens is not None:
            options["max_tokens"] = max_tokens
        return await self._client.chat.completions.create(model=model, messages=messages, **options)
    
    async def test_connection(self) -> bool:
        await self.initialize()
        return True
    
    async def cleanup(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None
