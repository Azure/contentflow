"""
Adapters that keep the experimental executors working with the current Agent Framework API.

The experimental executors were written against ``agent_framework.azure.AzureOpenAIResponsesClient``
and ``ChatAgent``, which no longer exist. These adapters provide the same call shapes on top of
``agent_framework.openai.OpenAIChatClient`` and ``Agent``.
"""

from typing import Any, Dict, Optional

from agent_framework.openai import OpenAIChatClient

from ...utils.ai_model_config import resolve_model_deployment, resolve_openai_endpoint


class ChatAgent:
    """Wraps an Agent Framework agent; ``run(query, store=False)`` returns the agent response (``.text``)."""
    
    def __init__(self, agent: Any):
        self._agent = agent
    
    async def run(self, messages: Any = None, store: bool = False, **kwargs: Any) -> Any:
        return await self._agent.run(messages=messages, options={"store": store})


class AzureOpenAIResponsesClient:
    """Builds chat agents for an Azure OpenAI deployment (Entra ID credential or API key)."""
    
    def __init__(
        self,
        endpoint: Optional[str] = None,
        deployment_name: Optional[str] = None,
        credential: Any = None,
        api_key: Optional[str] = None,
        **kwargs: Any,
    ):
        self._client = OpenAIChatClient(
            model=resolve_model_deployment(deployment_name),
            azure_endpoint=resolve_openai_endpoint(endpoint),
            credential=None if api_key else credential,
            api_key=api_key,
        )
    
    def create_agent(
        self,
        id: Optional[str] = None,
        name: Optional[str] = None,
        instructions: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        **kwargs: Any,
    ) -> ChatAgent:
        options: Dict[str, Any] = {
            key: value for key, value in {"temperature": temperature, "max_tokens": max_tokens}.items()
            if value is not None
        }
        agent = self._client.as_agent(id=id, name=name, instructions=instructions, default_options=options)
        return ChatAgent(agent)
