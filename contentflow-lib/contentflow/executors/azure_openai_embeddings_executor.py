"""Azure OpenAI Embeddings executor for generating vector embeddings."""

import asyncio
import email.utils
import logging
import time
from typing import Dict, Any, Optional, List

from azure.identity import get_bearer_token_provider

try:
    import openai
    from openai import AsyncAzureOpenAI
except ImportError:
    raise ImportError(
        "openai is required for Azure OpenAI Embeddings execution. "
        "Install it with: pip install openai"
    )

from ..utils.credential_provider import get_azure_credential
from . import ParallelExecutor
from ..models import Content

logger = logging.getLogger("contentflow.executors.azure_openai_embeddings_executor")

COGNITIVE_SERVICES_SCOPE = "https://cognitiveservices.azure.com/.default"
MAX_RETRY_DELAY_SECONDS = 60.0


class AzureOpenAIEmbeddingsExecutor(ParallelExecutor):
    """
    Generate embeddings using Azure OpenAI embeddings models.
    
    This executor uses Azure OpenAI's embeddings API to convert text into
    vector embeddings, useful for semantic search, similarity matching,
    and other vector-based operations.
    
    Configuration (settings dict):
        - endpoint (str): Azure OpenAI endpoint URL
          Default: None (uses environment variable AZURE_OPENAI_ENDPOINT)
        - deployment_name (str): Azure OpenAI embeddings model deployment name
          Default: None (required - e.g., "text-embedding-ada-002")
        - api_version (str): Azure OpenAI API version
          Default: "2024-02-01"
        - credential_type (str): Azure credential type to use
          Default: "default_azure_credential"
          Options: "default_azure_credential", "azure_key_credential"
        - api_key (str): API key for credential if needed
          Default: None
        - input_field (str): Field containing the text to embed
          Default: "text"
        - output_field (str): Field name for embedding vector
          Default: "embedding"
        - dimensions (int): Number of dimensions for the embedding
          Default: None (uses model default)
          Note: Only supported by newer models like text-embedding-3-small/large
        - max_retries (int): Retries on throttling (429), server errors (5xx) and connection errors
          Default: 3
        - retry_backoff_seconds (float): First retry delay; a Retry-After header from the service wins
          Default: 1
        - retry_backoff_factor (float): Multiplier for each further retry (delays are capped at 60 s)
          Default: 2

        Also setting from ParallelExecutor and BaseExecutor apply.
    
    Example:
        ```python
        executor = AzureOpenAIEmbeddingsExecutor(
            id="text_embedder",
            settings={
                "endpoint": "https://your-azure-openai-endpoint/",
                "deployment_name": "text-embedding-ada-002",
                "credential_type": "default_azure_credential",
                "input_field": "text",
                "output_field": "text_embedding",
                "dimensions": 1536
            }
        )
        ```
    
    Input:
        Document or List[Document] each with (ContentIdentifier) id containing:
        - data[input_field]: Text to generate embeddings for
        
    Output:
        Document or List[Document] with added fields:
        - data[output_field]: List of float values representing the embedding vector
        - summary_data['embedding_dimensions']: Number of dimensions in the embedding
        - summary_data['embedding_model']: Model used for embedding
        - summary_data['embedding_status']: Execution status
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
        self.endpoint = self.get_setting("endpoint", default=None)
        self.deployment_name = self.get_setting("deployment_name", default=None)
        self.api_version = self.get_setting("api_version", default="2024-02-01")
        self.credential_type = self.get_setting("credential_type", default="default_azure_credential")
        self.api_key = self.get_setting("api_key", default=None)
        self.input_field = self.get_setting("input_field", default="text")
        self.output_field = self.get_setting("output_field", default="embedding")
        self.dimensions = self.get_setting("dimensions", default=None)
        self.max_retries = int(self.get_setting("max_retries", default=3) or 0)
        self.retry_backoff_seconds = float(self.get_setting("retry_backoff_seconds", default=1) or 0)
        self.retry_backoff_factor = float(self.get_setting("retry_backoff_factor", default=2) or 1)
        
        if not self.deployment_name:
            raise ValueError(f"{self.id}: deployment_name is required for Azure OpenAI Embeddings")
        
        # Initialize Azure OpenAI client
        client_kwargs = {
            "azure_endpoint": self.endpoint,
            "api_version": self.api_version,
            # Retries are handled by _generate_embedding (bounded, honours Retry-After)
            "max_retries": 0,
        }
        
        if self.credential_type == "default_azure_credential":
            # The provider returns a cached token and refreshes it before it expires
            client_kwargs["azure_ad_token_provider"] = get_bearer_token_provider(
                get_azure_credential(), COGNITIVE_SERVICES_SCOPE
            )
        elif self.credential_type == "azure_key_credential":
            if not self.api_key:
                raise ValueError(f"{self.id}: api_key must be provided for azure_key_credential")
            client_kwargs["api_key"] = self.api_key
        else:
            raise ValueError(f"{self.id}: Unsupported credential_type: {self.credential_type}")
        
        self.client = AsyncAzureOpenAI(**client_kwargs)
        
        if self.debug_mode:
            logger.debug(
                f"AzureOpenAIEmbeddingsExecutor {self.id} initialized: "
                f"deployment_name={self.deployment_name}, dimensions={self.dimensions}"
            )
    
    async def process_content_item(
        self,
        content: Content
    ) -> Content:
        """Process a single content item to generate embeddings.
           Implements the abstract method from ParallelExecutor.
        """
        
        try:
            if not content or not content.data:
                raise ValueError("Content must have data")
            
            # Get input text
            text = self.try_extract_nested_field_from_content(
                content,
                self.input_field
            )
            if text is None:
                raise ValueError(
                    f"Content missing, required input field '{self.input_field}'"
                )
            
            if not isinstance(text, str):
                text = str(text)
            
            if not text or not text.strip():
                raise ValueError("Input text is empty")
            
            if self.debug_mode:
                logger.debug(f"Generating embedding for content {content.id}: {text[:100]}...")
            
            # Generate embedding
            embedding = await self._generate_embedding(text)
            
            # Store embedding
            content.data[self.output_field] = embedding
            
            # Update summary
            content.summary_data['embedding_dimensions'] = len(embedding)
            content.summary_data['embedding_model'] = self.deployment_name
            content.summary_data['embedding_status'] = "success"
            
            if self.debug_mode:
                logger.debug(
                    f"Generated embedding for {content.id}: "
                    f"{len(embedding)} dimensions"
                )

        except Exception as e:
            logger.error(
                f"AzureOpenAIEmbeddingsExecutor {self.id} failed processing content {content.id}",
                exc_info=True
            )
            
            # Update summary with error status
            content.summary_data['embedding_status'] = "failed"
            content.summary_data['embedding_error'] = str(e)
            
            # Raise the exception to be handled upstream if needed
            raise
        
        return content
    
    async def _generate_embedding(
        self,
        text: str
    ) -> List[float]:
        """Generate embedding for a single text.
        
        Throttling (429), server errors (5xx) and connection errors are retried up to ``max_retries`` times with
        exponential backoff; a ``Retry-After``/``retry-after-ms`` header from the service takes precedence. Each
        delay is capped at 60 seconds.
        
        Args:
            text: Text to embed
            
        Returns:
            List of float values representing the embedding vector
        """
        embedding_kwargs = {
            "model": self.deployment_name,
            "input": text
        }
        
        # Add dimensions if specified (only supported by newer models)
        if self.dimensions is not None:
            embedding_kwargs["dimensions"] = self.dimensions
        
        attempt = 0
        while True:
            try:
                response = await self.client.embeddings.create(**embedding_kwargs)
                return response.data[0].embedding
            except Exception as e:
                delay = self._retry_delay(e, attempt)
                if delay is None or attempt >= self.max_retries:
                    logger.error(f"{self.id}: failed to generate embedding: {str(e)}")
                    raise
                attempt += 1
                logger.warning(
                    f"{self.id}: embedding request failed ({e}); retry {attempt}/{self.max_retries} in {delay:.1f}s"
                )
                await asyncio.sleep(delay)
    
    def _retry_delay(self, error: Exception, attempt: int) -> Optional[float]:
        """Seconds to wait before retrying ``error``, or None when it is not retryable."""
        status = getattr(error, "status_code", None)
        if isinstance(error, openai.APIConnectionError):
            retryable = True
        elif isinstance(status, int):
            retryable = status == 429 or status >= 500
        else:
            retryable = False
        if not retryable:
            return None
        retry_after = _retry_after_seconds(getattr(error, "response", None))
        if retry_after is None:
            retry_after = self.retry_backoff_seconds * (self.retry_backoff_factor ** attempt)
        return max(0.0, min(retry_after, MAX_RETRY_DELAY_SECONDS))


def _retry_after_seconds(response: Any) -> Optional[float]:
    """Delay requested by the service (``retry-after-ms`` or ``retry-after`` seconds / HTTP date)."""
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    value = headers.get("retry-after-ms")
    if value:
        try:
            return float(value) / 1000.0
        except ValueError:
            pass
    value = headers.get("retry-after")
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        parsed = email.utils.parsedate_tz(value)
        if parsed is None:
            return None
        return max(0.0, email.utils.mktime_tz(parsed) - time.time())
