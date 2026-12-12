"""
Azure Content Understanding connector for document analysis.

This connector provides access to Azure AI Content Understanding 
for document analysis, content extraction, and field extraction.
"""

import base64
import logging
import asyncio
import mimetypes
import time
from typing import Dict, Any, Optional, List
from pathlib import Path
from functools import wraps

import aiohttp

from .base import ConnectorBase
from ..utils.credential_provider import get_azure_credential

logger = logging.getLogger("contentflow.lib.connectors.content_understanding")


class ContentUnderstandingConnector(ConnectorBase):
    """
    Azure Content Understanding connector.
    
    Provides access to Azure AI Content Understanding for document analysis,
    content extraction, field extraction, and structured data extraction.
    
    Configuration:
        - endpoint: Content Understanding endpoint URL (supports ${ENV_VAR})
        - credential_type: 'subscription_key', 'token_provider', or 'default_azure_credential'
        - subscription_key: API subscription key (required for subscription_key)
        - api_version: API version (default: '2025-11-01')
        - timeout: Timeout in seconds for service calls (default: 180)
        - polling_interval: Seconds between polling for long-running operations (default: 2)
        - default_model_deployments: Model deployment mappings (model names / prebuilt aliases -> deployments).
          Sent with every analysis request (``modelDeployments``) unless ``update_resource_defaults`` is set.
        - update_resource_defaults: Write the mappings as the resource-level defaults
          (``PATCH /contentunderstanding/defaults``) and analyze with ``analyzeBinary``. Default: False
    
    Example:
        ```python
        connector = ContentUnderstandingConnector(
            name="content_understanding",
            settings={
                "endpoint": "${AZURE_CONTENT_UNDERSTANDING_ENDPOINT}",
                "credential_type": "default_azure_credential",
                "api_version": "2025-11-01",
                "timeout": 60,
                "default_model_deployments": {
                    "gpt-5.2": "myGpt52Deployment",
                    "text-embedding-3-large": "myTextEmbedding3LargeDeployment",
                    "prebuilt-analyzer-completion": "myGpt52Deployment",
                    "prebuilt-analyzer-completion-mini": "myGpt52Deployment",
                    "prebuilt-analyzer-embedding": "myTextEmbedding3LargeDeployment"
                }
            }
        )
        
        await connector.initialize()
        
        # Analyze document from file
        result = await connector.analyze_document_binary(
            analyzer_id="prebuilt-documentSearch",
            file_path="document.pdf"
        )
        
        # Analyze document from URL
        result = await connector.analyze_document_url(
            analyzer_id="prebuilt-documentSearch",
            url="https://example.com/document.pdf"
        )
        ```
    """
   
    def __init__(self, name: str, settings: Dict[str, Any], **kwargs):
        super().__init__(
            name=name,
            connector_type="content_understanding",
            settings=settings,
            **kwargs
        )
        
        # Validate and resolve settings
        self.endpoint = self._resolve_setting("endpoint", required=True).rstrip("/")
        self.credential_type = self._resolve_setting("credential_type", required=True)
        self.api_version = self._resolve_setting("api_version", default="2025-11-01")
        
        # Validate credential type
        if self.credential_type not in ['azure_key_credential', 'default_azure_credential']:
            raise ValueError(
                f"Unsupported credential type: {self.credential_type}. "
                f"Supported types are 'azure_key_credential' and 'default_azure_credential'."
            )
        
        # Get subscription key if using key-based auth
        self.subscription_key = None
        if self.credential_type == 'azure_key_credential':
            self.subscription_key = self._resolve_setting("subscription_key", required=True)
        
        self.timeout = self._resolve_setting("timeout", default=180)
        if isinstance(self.timeout, str):
            self.timeout = int(self.timeout)
            
        self.polling_interval = self._resolve_setting("polling_interval", default=2)
        if isinstance(self.polling_interval, str):
            self.polling_interval = int(self.polling_interval)
        
        self.default_model_deployments = self._parse_model_deployments(
            self._resolve_setting("default_model_deployments", required=False, default=None)
        )
        update_defaults = self._resolve_setting("update_resource_defaults", required=False, default=False)
        if isinstance(update_defaults, str):
            update_defaults = update_defaults.strip().lower() in ("true", "1", "yes")
        self.update_resource_defaults = bool(update_defaults)
        self._token_expires_on: float = 0.0
        
        # Retry configuration
        self.max_retries = self._resolve_setting("max_retries", default=3)
        if isinstance(self.max_retries, str):
            self.max_retries = int(self.max_retries)
        
        self.retry_backoff_factor = self._resolve_setting("retry_backoff_factor", default=2.0)
        if isinstance(self.retry_backoff_factor, str):
            self.retry_backoff_factor = float(self.retry_backoff_factor)
        
        # Initialize session and headers reference
        self.session: Optional[aiohttp.ClientSession] = None
        self.headers: Optional[Dict[str, str]] = None
    
    async def initialize(self) -> None:
        """Initialize the Content Understanding connector."""
        if self.session:
            return
        
        logger.debug(
            f"Initializing ContentUnderstandingConnector with endpoint: {self.endpoint} "
            f"and credential type: {self.credential_type}"
        )
        
        # Create aiohttp session with timeout
        timeout = aiohttp.ClientTimeout(total=self.timeout)
        self.session = aiohttp.ClientSession(timeout=timeout)
        
        self.headers = {}
        
        if self.credential_type == 'azure_key_credential':
            self.headers["Ocp-Apim-Subscription-Key"] = self.subscription_key
        else:
            self._refresh_token()
        
        if self.update_resource_defaults and self.default_model_deployments:
            # Opt-in: changes the defaults of the whole Content Understanding resource
            await self.update_defaults(self.default_model_deployments)
            logger.info(f"Set resource default model deployments: {self.default_model_deployments}")
            
        logger.info(f"Initialized ContentUnderstandingConnector '{self.name}'")
   
    @staticmethod
    def _parse_model_deployments(value: Any) -> Optional[Dict[str, str]]:
        """Accept a mapping or ``model:deployment`` pairs separated by commas."""
        if not value:
            return None
        if isinstance(value, dict):
            return dict(value)
        mappings: Dict[str, str] = {}
        for item in str(value).split(","):
            if ":" in item:
                model, deployment = item.split(":", 1)
                mappings[model.strip()] = deployment.strip()
        return mappings or None
    
    def _refresh_token(self) -> None:
        """Set (or renew, five minutes before expiry) the Microsoft Entra bearer token."""
        if self.credential_type != 'default_azure_credential' or self.headers is None:
            return
        if time.time() < self._token_expires_on - 300:
            return
        token = get_azure_credential().get_token("https://cognitiveservices.azure.com/.default")
        self.headers["Authorization"] = f"Bearer {token.token}"
        self._token_expires_on = float(token.expires_on)
    
    def _request_headers(self, content_type: Optional[str] = None) -> Dict[str, str]:
        self._refresh_token()
        headers = dict(self.headers or {})
        if content_type:
            headers["Content-Type"] = content_type
        return headers
    
    def _get_analyze_binary_url(self, analyzer_id: str) -> str:
        """Get URL for binary analyze endpoint."""
        return f"{self.endpoint}/contentunderstanding/analyzers/{analyzer_id}:analyzeBinary?api-version={self.api_version}"
    
    def _get_analyze_url(self, analyzer_id: str) -> str:
        """Get URL for analyze endpoint (for URLs)."""
        return f"{self.endpoint}/contentunderstanding/analyzers/{analyzer_id}:analyze?api-version={self.api_version}"
    
    def _get_defaults_url(self) -> str:
        return f"{self.endpoint}/contentunderstanding/defaults?api-version={self.api_version}"
    
    def _get_results_file_url(self, operation_id: str, file_path: str) -> str:
        return f"{self.endpoint}/contentunderstanding/analyzerResults/{operation_id}/{file_path}?api-version={self.api_version}"
    
    def _retry_on_error(self, method):
        """Decorator to add retry logic with exponential backoff."""
        @wraps(method)
        async def wrapper(*args, **kwargs):
            last_exception = None
            
            for attempt in range(self.max_retries + 1):
                try:
                    return await method(*args, **kwargs)
                except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                    last_exception = e
                    
                    if attempt < self.max_retries:
                        # Calculate backoff time with exponential increase
                        backoff_time = self.retry_backoff_factor ** attempt
                        logger.warning(
                            f"Request failed (attempt {attempt + 1}/{self.max_retries + 1}): {str(e)}. "
                            f"Retrying in {backoff_time:.2f} seconds..."
                        )
                        await asyncio.sleep(backoff_time)
                    else:
                        logger.error(
                            f"Request failed after {self.max_retries + 1} attempts: {str(e)}"
                        )
                except Exception as e:
                    # Don't retry on non-retryable errors
                    logger.error(f"Non-retryable error occurred: {str(e)}")
                    raise
            
            # If we've exhausted retries, raise the last exception
            raise last_exception
        
        return wrapper
    
    async def _raise_for_status_with_detail(self, response: aiohttp.ClientResponse) -> None:
        """Raise HTTPError with detailed error message if request failed."""
        if not response.ok:
            try:
                error_detail = await response.json()
                error_msg = f"HTTP {response.status}: {error_detail}"
            except Exception:
                error_text = await response.text()
                error_msg = f"HTTP {response.status}: {error_text}"
            
            logger.error(f"Content Understanding API error: {error_msg}")
            response.raise_for_status()
    
    async def get_defaults(self) -> Dict[str, Any]:
        """
        Retrieves the current default settings for the Content Understanding resource.

        This method sends a GET request to the service endpoint to fetch the default
        model deployment mappings.

        Returns:
            dict: A dictionary containing the default settings, including modelDeployments.
                  Example: {"modelDeployments": {"gpt-5.2": "myGpt52Deployment", ...}}

        Raises:
            aiohttp.ClientError: If the HTTP request returned an unsuccessful status code.
        """
        if not self.session:
            raise RuntimeError("Connector not initialized. Call initialize() first.")
        
        @self._retry_on_error
        async def _get():
            async with self.session.get(
                url=self._get_defaults_url(),
                headers=self._request_headers()
            ) as response:
                await self._raise_for_status_with_detail(response)
                return await response.json()
        
        return await _get()

    async def update_defaults(self, model_deployments: Dict[str, Optional[str]]) -> Dict[str, Any]:
        """
        Updates the default model deployment mappings for the Content Understanding resource.

        This is a PATCH operation using application/merge-patch+json. You can update individual
        model deployments without sending the entire object. Any keys you include will be
        added/updated. You can remove keys by setting them to None.

        Args:
            model_deployments (Dict[str, Optional[str]]): A dictionary mapping model names to
                deployment names. Set a value to None to remove that mapping.
                Example: {"gpt-5.2": "myGpt52Deployment", "prebuilt-analyzer-completion": "myGpt52Deployment", "text-embedding-3-large": "myTextEmbedding3LargeDeployment"}

        Returns:
            dict: A dictionary containing the updated default settings.

        Raises:
            aiohttp.ClientError: If the HTTP request returned an unsuccessful status code.

        Example:
            # Update specific deployments
            await client.update_defaults({
                "gpt-5.2": "new-deployment-name",
                "text-embedding-3-large": "myTextEmbedding3LargeDeployment"
            })

            # Remove a deployment mapping
            await client.update_defaults({"gpt-5.2": None})
        """
        if not self.session:
            raise RuntimeError("Connector not initialized. Call initialize() first.")
        
        body = {"modelDeployments": model_deployments}

        @self._retry_on_error
        async def _patch():
            async with self.session.patch(
                url=self._get_defaults_url(),
                headers=self._request_headers("application/merge-patch+json"),
                json=body
            ) as response:
                await self._raise_for_status_with_detail(response)
                return await response.json()
        
        return await _patch()
    
    async def analyze_document_binary(
        self,
        file_path: str,
        analyzer_id: str = "prebuilt-documentSearch"
    ) -> Dict[str, Any]:
        """
        Analyze a document from a local file using Content Understanding.
        
        Args:
            file_path: Path to the document file
            analyzer_id: Analyzer to use (e.g., 'prebuilt-documentSearch', 'prebuilt-layout'). 
                        Default is 'prebuilt-documentSearch'.
            
        Returns:
            Analysis result dictionary
        """
        if not self.session:
            raise RuntimeError("Connector not initialized. Call initialize() first.")
        
        file_path_obj = Path(file_path)
        if not file_path_obj.exists() or not file_path_obj.is_file():
            raise ValueError(f"File not found or not a valid file: {file_path}")
        
        try:
            with open(file_path, "rb") as file:
                file_bytes = file.read()
            
            # Without resource defaults, the model deployments travel with the request (analyze + base64 data);
            # analyzeBinary has no way to pass them.
            per_request_models = bool(self.default_model_deployments) and not self.update_resource_defaults
            if per_request_models:
                mime_type = mimetypes.guess_type(file_path_obj.name)[0] or "application/octet-stream"
                request_url = self._get_analyze_url(analyzer_id)
                request_kwargs = {"json": {
                    "inputs": [{"data": base64.b64encode(file_bytes).decode("ascii"), "mimeType": mime_type}],
                    "modelDeployments": self.default_model_deployments,
                }}
                content_type = "application/json"
            else:
                request_url = self._get_analyze_binary_url(analyzer_id)
                request_kwargs = {"data": file_bytes}
                content_type = "application/octet-stream"
            
            logger.debug(
                f"Analyzing binary file {file_path} ({len(file_bytes)} bytes) "
                f"with analyzer '{analyzer_id}'"
            )
            
            @self._retry_on_error
            async def _post():
                async with self.session.post(
                    url=request_url,
                    headers=self._request_headers(content_type),
                    **request_kwargs
                ) as response:
                    await self._raise_for_status_with_detail(response)
                    operation_location = response.headers.get("operation-location", "")
                    if not operation_location:
                        raise ValueError("Operation location not found in response headers")
                    
                    response_json = await response.json()
                    logger.debug(f"Received response for file analysis: {response_json}")
                    return operation_location, response_json
            
            operation_location, response_json = await _post()
            
            # extrac operation ID from the response JSON if available for better logging
            operation_id = response_json.get("id", "unknown")
            operation_status = response_json.get("status", "unknown")
            
            logger.info(f"Started analysis for file {file_path} with analyzer {analyzer_id}: Response status: {operation_status}, Operation ID: {operation_id}")
            
            # Poll for results
            return await self.poll_result(operation_location, operation_id)
            
        except Exception as e:
            logger.error(f"Error analyzing document from file {file_path}: {str(e)}")
            raise
    
    async def analyze_document_url(
        self,
        url: str,
        analyzer_id: str = "prebuilt-documentSearch"
    ) -> Dict[str, Any]:
        """
        Analyze a document from a URL using Content Understanding.
        
        Args:
            url: URL to the document
            analyzer_id: Analyzer to use (e.g., 'prebuilt-documentSearch', 'prebuilt-layout'). 
                        Default is 'prebuilt-documentSearch'.
                        
        Returns:
            Analysis result dictionary
        """
        if not self.session:
            raise RuntimeError("Connector not initialized. Call initialize() first.")
        
        if not (url.startswith("https://") or url.startswith("http://")):
            raise ValueError("URL must start with http:// or https://")
        
        try:
            # URL must be wrapped in inputs array
            data = {"inputs": [{"url": url}]}
            if self.default_model_deployments and not self.update_resource_defaults:
                data["modelDeployments"] = self.default_model_deployments
            
            logger.debug(f"Analyzing document from URL {url} with analyzer '{analyzer_id}'")
            
            @self._retry_on_error
            async def _post():
                async with self.session.post(
                    url=self._get_analyze_url(analyzer_id),
                    headers=self._request_headers("application/json"),
                    json=data
                ) as response:
                    await self._raise_for_status_with_detail(response)
                    operation_location = response.headers.get("operation-location", "")
                    if not operation_location:
                        raise ValueError("Operation location not found in response headers")
                    return operation_location
            
            operation_location = await _post()
            
            logger.info(f"Started analysis for URL {url} with analyzer {analyzer_id}")
            
            # Poll for results
            return await self.poll_result(operation_location)
            
        except Exception as e:
            logger.error(f"Error analyzing document from URL {url}: {str(e)}")
            raise
    
    async def poll_result(
        self,
        operation_location: str,
        operation_id: str = "unknown",
        timeout_seconds: int = None,
        polling_interval_seconds: int = None
    ) -> Dict[str, Any]:
        """
        Poll for analysis results until completion.
        
        Args:
            operation_location: URL to poll for operation status
            operation_id: ID of the operation (for logging purposes)
            timeout_seconds: Maximum time to wait for results
            polling_interval_seconds: Time between polling attempts
            
        Returns:
            Final analysis result
        """
        if not self.session:
            raise RuntimeError("Connector not initialized. Call initialize() first.")
        
        timeout = timeout_seconds or self.timeout
        interval = polling_interval_seconds or self.polling_interval
        
        logger.debug(f"Polling for results at {operation_location} with timeout {timeout}s and interval {interval}s (Operation ID: {operation_id})")
        
        start_time = asyncio.get_event_loop().time()
        
        while True:
            if asyncio.get_event_loop().time() - start_time > timeout:
                raise TimeoutError(
                    f"Analysis operation timed out after {timeout} seconds"
                )
            
            # Poll the operation location with retry
            @self._retry_on_error
            async def _poll():
                async with self.session.get(
                    url=operation_location,
                    headers=self._request_headers()
                ) as poll_response:
                    await self._raise_for_status_with_detail(poll_response)
                    return await poll_response.json()
            
            result = await _poll()
            status = result.get("status", "").lower()
            
            logger.debug(f"Polling status: {status}")
            
            if status == "succeeded":
                logger.info("Analysis completed successfully")
                return result
            elif status in ["failed", "canceled"]:
                error_msg = result.get("error", {})
                raise RuntimeError(
                    f"Analysis operation {status}: {error_msg}"
                )
            
            # Wait before next poll
            await asyncio.sleep(interval)
    
    def extract_content(
        self,
        analysis_result: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Extract content from analysis result.
        
        Args:
            analysis_result: Result from analyze operation
            
        Returns:
            Dictionary with extracted content including text, markdown, tables, etc.
        """
        extracted = {
            "text": "",
            "markdown": "",
            "tables": [],
            "pages": [],
            "fields": {}
        }
        
        result = analysis_result.get("result", {})
        contents = result.get("contents", [])
        
        if not contents:
            return extracted
        
        # Get first content item (usually the document)
        content = contents[0]
        
        # Extract text and markdown
        extracted["text"] = content.get("text", "")
        extracted["markdown"] = content.get("markdown", "")
        
        # Extract fields if present
        extracted["fields"] = content.get("fields", {})
        
        # Extract pages
        pages = content.get("pages", [])
        for page in pages:
            page_info = {
                "page_number": page.get("pageNumber"),
                "text": page.get("text", ""),
                "markdown": page.get("markdown", "")
            }
            extracted["pages"].append(page_info)
        
        # Extract tables
        tables = content.get("tables", [])
        for table in tables:
            table_data = {
                "row_count": table.get("rowCount"),
                "column_count": table.get("columnCount"),
                "cells": table.get("cells", [])
            }
            extracted["tables"].append(table_data)
        
        return extracted
    
    async def get_result_file(
        self,
        operation_id: str,
        file_path: str
    ) -> bytes:
        """
        Get a file associated with the result of an analysis operation.
        
        This retrieves files such as extracted figures/images that are
        referenced in analysis results.
        
        See: https://learn.microsoft.com/en-us/rest/api/contentunderstanding/
             content-analyzers/get-result-file?view=rest-contentunderstanding-2025-11-01
        
        Args:
            operation_id: The operation identifier from the analysis result.
            file_path: The file path (e.g., "figures/1.1").
            
        Returns:
            The file content as bytes.
        """
        if not self.session:
            raise RuntimeError("Connector not initialized. Call initialize() first.")
        
        url = self._get_results_file_url(operation_id, file_path)
        
        logger.debug(
            f"Retrieving result file: operation_id={operation_id}, "
            f"file_path={file_path}, url={url}"
        )
        
        @self._retry_on_error
        async def _get():
            async with self.session.get(
                url=url,
                headers=self._request_headers()
            ) as response:
                await self._raise_for_status_with_detail(response)
                return await response.read()
        
        file_bytes = await _get()
        
        logger.info(
            f"Retrieved result file '{file_path}' ({len(file_bytes)} bytes) "
            f"for operation {operation_id}"
        )
        return file_bytes

    async def cleanup(self) -> None:
        """Cleanup connector resources."""
        if self.session:
            await self.session.close()
            self.session = None
        self.headers = None
        logger.info(f"Cleaned up ContentUnderstandingConnector '{self.name}'")
