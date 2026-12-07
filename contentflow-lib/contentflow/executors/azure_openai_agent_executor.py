"""AI Agent executor using AzureOpenAIResponsesClient from agent-framework."""

import asyncio
import logging
from typing import Dict, Any, Optional


try:
    from agent_framework.openai import OpenAIChatClient
    from agent_framework import Agent, AgentResponse
except ImportError:
    raise ImportError(
        "agent-framework import error. Either the library is not installed or there is \
            an issue with the version of the installed library. "
    )
    
from ..utils.credential_provider import get_azure_credential
from ..utils.ai_model_config import resolve_model_deployment, resolve_openai_endpoint, get_unsupported_option
from . import ParallelExecutor
from ..models import Content

logger = logging.getLogger("contentflow.executors.azure_openai_agent_executor")


class AzureOpenAIAgentExecutor(ParallelExecutor):
    """
    Execute AI agent interactions using OpenAIChatClient.
    
    This executor wraps an agent created with OpenAIChatClient from the
    agent-framework library to process content items with AI capabilities.
    
    Configuration (settings dict):
        - instructions (str): System instructions for the agent
          Default: "You are a helpful AI assistant."
        - endpoint (str): Azure OpenAI endpoint URL
          Default: None (uses the deployment's AZURE_OPENAI_ENDPOINT)
        - deployment_name (str): Azure OpenAI model deployment name
          Default: None (uses the deployment's AZURE_OPENAI_DEPLOYMENT_NAME,
          falling back to "gpt-6.1-sol"). Invalid values and retired models
          (see contentflow.utils.ai_model_config) fall back to that default.
        - credential_type (str): Azure credential type to use
          Default: "default_azure_credential"
          Options: "default_azure_credential", "azure_key_credential"
        - api_key (str): API key for credential if needed
          Default: None
        - input_field (str): Field containing the input text/query
          Default: "text"
        - output_field (str): Field name for agent response
          Default: "agent_response"
        - include_full_response (bool): Include full agent response object
          Default: False
        - temperature (float): Sampling temperature (0.0 to 2.0)
          Default: None (uses model default)
        - max_tokens (int): Maximum tokens in response
          Default: None (uses model default)
        - parse_response_as_json (bool): Parse response as JSON
          Default: False
        - max_retries (int): Max retries on transient errors
          Default: 3
        - retry_backoff_seconds (int): Initial backoff seconds for retries
          Default: 1
        - retry_backoff_factor (int): Backoff multiplier for retries
          Default: 2

        Also setting from ParallelExecutor and BaseExecutor apply.
    
    Example:
        ```python
        executor = AzureOpenAIAgentExecutor(
            id="ai_agent",
            settings={
                "instructions": "You are a document summarizer. Provide concise summaries.",
                "endpoint": "https://your-azure-openai-endpoint/",
                "deployment_name": "gpt-6.1-sol",
                "credential_type": "default_azure_credential",
                "input_field": "text",
                "output_field": "summary"
            }
        )
        ```
    
    Input:
        Document or List[Document] each with (ContentIdentifier) id containing:
        - data[input_field]: Text query/input for the agent        
    Output:
        Document or List[Document] with added fields:
        - data[output_field]: Agent response text
        - data[output_field + '_full']: Full response object (if include_full_response=True)
        - summary_data['agent_execution_status']: Execution status
    """
    
    def __init__(
        self,
        id: str,
        settings: Optional[Dict[str, Any]] = None,
        **kwargs
    ):
        super().__init__(
            id=id,
            settings=settings,
            **kwargs
        )
        
        # Extract configuration
        self.instructions = self.get_setting("instructions", default="You are a helpful AI assistant.")
        self.endpoint = resolve_openai_endpoint(self.get_setting("endpoint", default=None))
        self.deployment_name = resolve_model_deployment(
            self.get_setting("deployment_name", default=None), executor_id=self.id
        )
        self.credential_type = self.get_setting("credential_type", default="default_azure_credential")
        self.api_key = self.get_setting("api_key", default=None)
        self.input_field = self.get_setting("input_field", default="text")
        self.output_field = self.get_setting("output_field", default="agent_response")
        self.include_full_response = self.get_setting("include_full_response", default=False)
        self.temperature = self.get_setting("temperature", default=None)
        self.max_tokens = self.get_setting("max_tokens", default=None)
        self.parse_response_as_json = self.get_setting("parse_response_as_json", default=False)
        
        self.max_retries = self.get_setting("max_retries", default=3)
        self.retry_backoff_seconds = self.get_setting("retry_backoff_seconds", default=1)
        self.retry_backoff_factor = self.get_setting("retry_backoff_factor", default=2)
        
        # validate credential
        if self.credential_type not in ["default_azure_credential", "azure_key_credential"]:
            raise ValueError(f"{self.id}: Invalid credential_type '{self.credential_type}'")
        
        if self.credential_type == "azure_key_credential":
            if not self.api_key:
                raise ValueError(f"{self.id}: api_key must be provided for azure_key_credential")
        
        self.agent: Optional[Agent] = None
        # Options the model rejected (e.g. 'temperature' on reasoning models); omitted from requests
        self._unsupported_options: set[str] = set()
        
        if self.debug_mode:
            logger.debug(
                f"AzureOpenAIAgentExecutor {self.id} initialized: "
                f"instructions='{self.instructions[:50]}...', deployment_name={self.deployment_name}"
            )
    
    def __init_agent(self) -> Agent:
        """Initialize the AI agent."""
        
        # Initialize Azure OpenAI Responses Client
        client_kwargs = {}
        client_kwargs['model'] = self.deployment_name
        client_kwargs['azure_endpoint'] = self.endpoint
        client_kwargs["credential"] = get_azure_credential() if self.credential_type == "default_azure_credential" else None
        client_kwargs["api_key"] = self.api_key if self.credential_type == "azure_key_credential" else None
        
        client = OpenAIChatClient(**client_kwargs)
        
        # Create agent
        default_options = {
            key: value
            for key, value in {'temperature': self.temperature, 'max_tokens': self.max_tokens}.items()
            if value is not None and key not in self._unsupported_options
        }
        agent_kwargs = {
            'id': f"{self.id}_agent",
            'name': f"{self.id}_agent",
            'instructions': self.instructions,
            'default_options': default_options,
        }
        
        self.agent: Agent = client.as_agent(**agent_kwargs)
    
    
    async def process_content_item(
        self,
        content: Content
    ) -> Content:
        """Process a single content item using the AI agent.
           Implements the abstract method from ParallelExecutor.
        """
        
        try:
            if not content or not content.data:
                raise ValueError("Content must have data")
            
            # Get input for the agent
            query = None
            
            # Otherwise use simple text input
            query = self.try_extract_nested_field_from_content(
                content=content, 
                field_path=self.input_field
            )
            if query is not None:
                if not isinstance(query, str):
                    query = str(query)
            else:
                raise ValueError(
                    f"Content missing required input. "
                    f"Field '{self.input_field}' not found."
                )
            
            if self.debug_mode:
                if query:
                    logger.debug(f"Processing content {content.id} with query: {query[:100]}...")
            
            # Execute agent
            response_text, full_response = await self._run_agent(query)
            # Parse response as JSON if needed
            if self.parse_response_as_json:
                parsed_response = self._parse_agent_response_as_json(response_text)
                if parsed_response is not None:
                    response_text = parsed_response
            
            # Store response
            content.data[self.output_field] = response_text
            
            if self.include_full_response:
                content.data[f"{self.output_field}_agent_full_response"] = full_response.to_dict()
            
            # Update summary
            content.summary_data['agent_execution_status'] = "success"
            content.summary_data['response_length'] = len(response_text) if response_text else 0
            
            if self.debug_mode:
                logger.debug(f"Agent response for {content.id}: {response_text[:100]}...")

        except Exception as e:
            logger.error(
                f"AIAgentExecutor {self.id} failed processing content {content.id}",
                exc_info=True
            )
            
            # Raise the exception to be handled upstream if needed
            raise
        
        return content
    
    async def _run_agent(
        self,
        query: Optional[str] = None,
    ) -> tuple[str, AgentResponse]:
        """Run agent in non-streaming mode.
        
        Args:
            query: Simple text query
            
        Returns:
            Tuple of (response_text, full_response)
        """
        retries = 0
        backoff = self.retry_backoff_seconds
        result: AgentResponse = None
        
        # Initialize agent if not already done
        if self.agent is None:
            self.__init_agent()
        
        while True:
            try:
                result = await self.agent.run(messages=query, options={"store": False})
                break
            except Exception as e:
                unsupported = get_unsupported_option(e)
                if unsupported and unsupported not in self._unsupported_options:
                    logger.warning(
                        f"{self.id} - model deployment '{self.deployment_name}' does not support "
                        f"'{unsupported}'; retrying without it."
                    )
                    self._unsupported_options.add(unsupported)
                    self.__init_agent()
                    continue

                if retries >= self.max_retries:
                    raise
                else:
                    logger.warning(f"{self.id} - Retry {retries + 1}/{self.max_retries} after error: {e}")
                    
                    # handle when error code is 401, could be the credential token expired
                    if (hasattr(e, "statusCode") and e.statusCode == 401) or (hasattr(e, "message") and str(e.message).find("Unauthorized") != -1):
                        logger.error(f"{self.id} - Unauthorized access error: {e}")
                        logger.info(f"{self.id} - Re-initializing agent due to unauthorized error.")
                        self.__init_agent()
                    
                    await asyncio.sleep(backoff)
                    backoff *= self.retry_backoff_factor
                    retries += 1
        
        response_text = result.text if hasattr(result, 'text') else str(result)
        
        return response_text, result
    
    def _parse_agent_response_as_json(
        self,
        response_text: str
    ) -> Any:
        """Parse agent response text as JSON."""
        import json
        try:
            if isinstance(response_text, str):
                # Look for JSON block in the response
                start = response_text.find('{')
                end = response_text.rfind('}')
                if start != -1 and end != -1:
                    json_str = response_text[start:end+1]
                    parsed = json.loads(json_str)
                    return parsed
        except json.JSONDecodeError as e:
            logger.error(f"{self.id}: Failed to parse agent response as JSON: {e}")
            return None