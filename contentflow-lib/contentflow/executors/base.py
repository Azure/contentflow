"""
Base executor for document processing workflows.

This module provides the base class for all document processing executors,
integrating with the Microsoft Agent Framework's Executor pattern while
maintaining compatibility with doc-proc-lib's Document model and providing
dict-based configuration support.
"""

import hashlib
import logging
import os
from abc import ABC, abstractmethod
from typing import Any, Dict, Optional, List, Union
from typing_extensions import Never
from datetime import datetime

from agent_framework import Executor, handler, WorkflowContext

from contentflow.utils.secure_condition_evaluator import SecureConditionEvaluator
from contentflow.utils.secrets import KEYVAULT_REFERENCE_PREFIX, resolve_keyvault_reference
from contentflow.utils.settings_parsing import parse_json_setting, parse_list_setting, unescape_setting

from ..models import Content, ContentIdentifier, ExecutorLogEntry

logger = logging.getLogger("contentflow.executors.base")

class BaseExecutor(Executor, ABC):
    """
    Base executor for content processing workflows.
    
    This executor adapts the Agent Framework's Executor pattern, providing a 
    consistent interface for content processing operations within workflows 
    with dict-based configuration.
    
    Key Features:
    - Dict-based configuration with environment variable resolution
    - Error handling and logging
    - Execution statistics tracking
    - Integration with workflow context
    - Execution of processing conditions per content item
    - Abstract method for content processing logic
    
    Configuration:
        Executors can be configured via a settings dict that supports:
        - Environment variable substitution: "${ENV_VAR_NAME}"
        - Nested configuration
        - Type-safe parameter access
        
    Configuration Parameters:
        - enabled (bool): Whether the executor is active (default: True)
        - condition (str): Condition to evaluate before processing each content item
        - fail_pipeline_on_error (bool): Whether to halt the pipeline on errors (default: True,
          the same default as the executor catalog)
        - debug_mode (bool): Enable detailed debug logging (default: False)
    
    Example:
        ```python
        class MyContentProcessor(BaseExecutor):
            def __init__(self, settings: Dict[str, Any] = None):
                super().__init__(
                    id="my_processor",
                    settings=settings,
                )
                
                # Access settings with defaults
                self.output_field = self.get_setting("output_field", default="result")
                self.max_retries = self.get_setting("max_retries", default=3)
            
            async def process_input(
                    self,
                    input: Union[Content, List[Content]],
                    ctx: WorkflowContext[Union[Content, List[Content]], Union[Content, List[Content]]]
                ) -> Union[Content, List[Content]]:
                # Your processing logic
                content.summary_data["processed"] = True
                return content
        ```
    """
    
    def __init__(
        self,
        id: str,
        settings: Optional[Dict[str, Any]] = None,
        **kwargs
    ):
        """
        Initialize the base executor.
        
        Args:
            id: Unique identifier for this executor
            settings: Configuration dict for the executor
            **kwargs: Additional executor configuration
        """
        super().__init__(id=id)
        
        self.settings = settings or {}
        
        self.enabled = self.settings.get("enabled", True)
        self.condition = self.settings.get("condition", None)
        if self.condition:
            self.condition = self.condition.strip()
        
        self.fail_pipeline_on_error = self.settings.get("fail_pipeline_on_error", True)
        self.debug_mode = self.settings.get("debug_mode", False)
        self.params = kwargs
        
        self.condition_evaluator = SecureConditionEvaluator()
        self._parsed_conditions: Dict[str, Any] = {}
        
        # Outgoing routes set by the pipeline factory when this executor has conditional edges:
        # list of (target_id, condition or None, is_default). None means "send everything".
        self._output_routes: Optional[List[tuple]] = None
        
        if self.debug_mode:
            logger.debug(
                f"Initialized BaseExecutor: {id} "
                f"(enabled: {self.enabled})"
            )
    
    def _resolve_setting_value(self, value: Any) -> Any:
        """
        Resolve a setting value, supporting secret and environment variable references.
        
        - ``${keyvault:<secret-name>}`` (optionally ``/<version>``) resolves the secret from the
          Key Vault at ``AZURE_KEY_VAULT_URL`` using the workload identity. Resolution failures
          raise instead of falling back to the literal reference.
        - ``${ENV_VAR_NAME}`` resolves an environment variable.
        
        Args:
            value: The setting value to resolve
            
        Returns:
            Resolved setting value
        """
        if isinstance(value, str) and value.startswith('${') and value.endswith('}'):
            reference = value[2:-1].strip()
            if reference.startswith(KEYVAULT_REFERENCE_PREFIX):
                return resolve_keyvault_reference(reference[len(KEYVAULT_REFERENCE_PREFIX):])
            
            env_var_name = value[2:-1]
            resolved_value = os.getenv(env_var_name)
            
            if resolved_value is None:
                logger.warning(
                    f"Environment variable '{env_var_name}' not set for executor '{self.id}'"
                )
                return value
            
            return resolved_value
        
        return value
    
    def get_setting(
        self,
        setting_key: str,
        default: Any = None,
        required: bool = False,
        strip: bool = True,
        unescape: bool = False,
    ) -> Any:
        """
        Get a setting value with optional default and environment variable resolution.
        
        Args:
            setting_key: Setting key to retrieve
            default: Default value if not found
            required: Whether this setting is required
            strip: Strip surrounding whitespace from string values (default). Set to False for
                settings where whitespace is meaningful, such as separators; a whitespace-only
                value (for example a newline) is then kept instead of being treated as empty.
            unescape: Interpret backslash escapes typed as text (``\\n``, ``\\t``, ``\\r``,
                ``\\\\``) in string values.
            
        Returns:
            Setting value or default
            
        Raises:
            ValueError: If required setting is missing
        """
        value = self.settings.get(setting_key, default)
        
        if value is None and required:
            raise ValueError(
                f"Required setting '{setting_key}' not found for executor '{self.id}'"
            )
        
        if isinstance(value, str) and strip:
            value = value.strip()
        if value == "":
            if required:
                raise ValueError(
                    f"Required setting '{setting_key}' is empty for executor '{self.id}'"
                )
            return default
        
        if isinstance(value, str) and value.strip().startswith("${") and value.strip().endswith("}"):
            return self._resolve_setting_value(value.strip())
        
        if unescape and isinstance(value, str):
            value = unescape_setting(value)
        
        return self._resolve_setting_value(value)
    
    def get_list_setting(
        self,
        setting_key: str,
        default: Any = None,
        required: bool = False,
        strip: bool = True,
        unescape: bool = False,
        keep_empty: bool = False,
    ) -> Optional[List[Any]]:
        """
        Get a list setting given as a YAML list, a JSON array or comma-separated text.
        
        Args:
            setting_key: Setting key to retrieve
            default: Default value (list or comma-separated text) if not set
            required: Whether this setting is required
            strip: Strip whitespace around each item
            unescape: Interpret backslash escapes in items (``\\n``, ``\\,`` for a literal comma)
            keep_empty: Keep empty items
            
        Returns:
            A list, or None when the setting is not set and there is no default
        """
        value = self.get_setting(setting_key, default=default, required=required, strip=False)
        items = parse_list_setting(value, strip=strip, unescape=unescape, keep_empty=keep_empty)
        if items is None and default is not None and value is not default:
            items = parse_list_setting(default, strip=strip, unescape=unescape, keep_empty=keep_empty)
        if required and not items:
            raise ValueError(f"Required setting '{setting_key}' is empty for executor '{self.id}'")
        return items
    
    def get_json_setting(
        self,
        setting_key: str,
        default: Any = None,
        required: bool = False,
        expected: type = dict,
    ) -> Any:
        """
        Get a mapping (or list) setting given as YAML or as JSON text.
        
        ``None``, empty text and the strings ``"None"``/``"null"`` mean not set.
        
        Raises:
            ValueError: If the value is not valid JSON or not of the expected type, or a required
                setting is missing.
        """
        value = self.get_setting(setting_key, default=default, required=required)
        parsed = parse_json_setting(value, setting_name=f"{self.id}.{setting_key}", expected=expected)
        if parsed is None and required:
            raise ValueError(f"Required setting '{setting_key}' is empty for executor '{self.id}'")
        return parsed
    
    def try_extract_nested_field_from_content(
        self,
        content: Content,
        field_path: str
    ) -> Any:
        """
        Extract a nested field value from a Content item's data.
        
        Args:
            content: Content item to extract from
            field_path: Dot-separated path to the field; numeric segments index into lists
        Returns:
            Extracted field value or None if not found
        """
        fields = field_path.split('.')
        current_value = content.data
        
        for field in fields:
            if isinstance(current_value, dict) and field in current_value:
                current_value = current_value[field]
            elif isinstance(current_value, list) and field.isdigit() and int(field) < len(current_value):
                # Numeric path segments index into lists (e.g. excel_output.tables.1.data)
                current_value = current_value[int(field)]
            else:
                return None
        
        return current_value
    
    
    def generate_sha1_hash(self, input_string: str) -> str:
        """
        Generate a SHA1 hash from a given string.
        
        Args:
            input_string: String to hash
            
        Returns:
            SHA1 hash as hexadecimal string
        """
        encoded_string = input_string.encode('utf-8')
        sha1_hash = hashlib.sha1()
        sha1_hash.update(encoded_string)
        return sha1_hash.hexdigest()
    
    def evaluate_condition(self, content: Content, condition: str) -> bool:
        """
        Evaluate a executor's condition against a specific document.
        
        Args:
            content_id: The ID of the content being evaluated
            content_data: The content data to evaluate the condition against
            condition: The condition to evaluate

        Returns:
            bool: True if the condition is met or no condition is set, False otherwise
            
        Raises:
            Exception: If condition evaluation fails
        """
        if not content or not content.id or not condition or not self.condition_evaluator:
            return True  # No condition means always process
        
        try:
            # Create evaluation context with content data
            evaluation_data = {}

            # Add content item to evaluation context
            evaluation_data.update(content.model_dump())
            
            # Evaluate the condition (parsed once per executor)
            condition_group = self._parsed_conditions.get(condition)
            if condition_group is None:
                condition_group = self.condition_evaluator.parse_condition_string(condition)
                self._parsed_conditions[condition] = condition_group
            result = self.condition_evaluator.evaluate(condition_group, evaluation_data)
            logger.debug(f"{self.id}: Evaluated condition {condition} with result {result} for document {content.id.canonical_id}")
                
            return result
            
        except Exception as e:
            logger.error(f"Error evaluating condition for document {content.id.canonical_id}: {e}")
            raise Exception(f"Failed to evaluate condition '{condition}': {str(e)}")
    
    def set_output_routes(self, routes: Optional[List[tuple]]) -> None:
        """
        Configure per-item routing for this executor's outgoing edges.
        
        Set by the pipeline factory when at least one outgoing edge has a condition. Each route is
        ``(target_id, condition, is_default)``: ``condition`` None sends every item, a condition
        string sends the items that match it, and a default route receives the items that match
        none of the conditional routes. For list messages every route receives a (possibly empty)
        list so joins downstream still complete; a single item is only sent to matching routes.
        """
        self._output_routes = routes or None
    
    def _route_matches(self, content: Content, condition: str) -> bool:
        try:
            return self.evaluate_condition(content, condition)
        except Exception as e:
            logger.error(f"{self.id}: edge condition '{condition}' failed for "
                         f"{content.id.canonical_id if content.id else 'unknown'}: {e}")
            raise
    
    async def _send_downstream(
        self,
        content: Union[Content, List[Content]],
        ctx: WorkflowContext[Union[Content, List[Content]], Union[Content, List[Content]]]
    ) -> None:
        """Send content to the next executors, applying conditional edge routes when configured."""
        if not self._output_routes:
            await ctx.send_message(content)
            return
        
        items = content if isinstance(content, list) else [content]
        conditional = [(t, c) for t, c, is_default in self._output_routes if c and not is_default]
        matched_any = [False] * len(items)
        per_target: Dict[str, List[Content]] = {}
        for target_id, condition in conditional:
            selected = []
            for index, item in enumerate(items):
                if self._route_matches(item, condition):
                    selected.append(item)
                    matched_any[index] = True
            per_target[target_id] = selected
        
        for target_id, condition, is_default in self._output_routes:
            if is_default:
                selected = [item for index, item in enumerate(items) if not matched_any[index]]
            elif condition:
                selected = per_target[target_id]
            else:
                selected = items
            if isinstance(content, list):
                await ctx.send_message(list(selected), target_id=target_id)
            elif selected:
                await ctx.send_message(selected[0], target_id=target_id)
            if self.debug_mode:
                logger.debug(f"{self.id}: routed {len(selected)} of {len(items)} item(s) to '{target_id}'")
    
    def _record_failure(self, input: Union[Content, List[Content]], start_time: datetime, error: Exception) -> None:
        """Add a failed log entry to items that pass through after a non-fatal executor error."""
        for item in (input if isinstance(input, list) else [input]):
            if not isinstance(item, Content):
                continue
            if any(log.executor_id == self.id for log in item.executor_logs):
                continue
            item.executor_logs.append(ExecutorLogEntry(
                executor_id=self.id,
                start_time=start_time,
                end_time=datetime.now(),
                status="failed",
                details={},
                errors=[str(error)],
            ))
    
    @handler
    async def handle_content(
        self,
        input: Union[Content, List[Content]],
        ctx: WorkflowContext[Union[Content, List[Content]], Union[Content, List[Content]]]
    ) -> None:
        """
        Main handler for content processing.
        
        This is the entry point called by the Agent Framework workflow engine.
        It orchestrates the content processing lifecycle including error handling,
        logging, and statistics tracking.
        
        Args:
            input: The content or list of contents to process
            ctx: The workflow execution context
        """
        
        ##########################################
        # Skip processing if executor is disabled
        if not self.enabled:
            if self.debug_mode:
                logger.info(f"Executor {self.id} is disabled, skipping execution.")
            
            # Send the original input unmodified downstream
            await self._send_downstream(input, ctx)
            
            # Yield the original input as output of this executor
            await ctx.yield_output(input)
            return
        
        ###########################################
        # Start processing
        
        start_time = datetime.now()
        
        try:
            if self.debug_mode:
                logger.debug(f"{self.id}: Processing input: {input.id if isinstance(input, Content) else f'{len(input)} content item(s)'}")
            
            filtered_inputs = []
            skipped_inputs = []
            
            # Step 1: Check and evaluate condition if set
            if not self.condition in [None, ""] and input is not None:
                if isinstance(input, Content):
                    should_process = self.evaluate_condition(input, self.condition)
                    if not should_process:
                        logger.debug(f"{self.id}: Skipping content {input.id.canonical_id} due to condition not met.")
                        
                        # Pass through the original document if condition not met
                        await self._send_downstream(input, ctx)
                        await ctx.yield_output(input)
                        return
                else:
                    # For list of contents, filter based on condition
                    for content in input:
                        should_process = self.evaluate_condition(content, self.condition)
                        if should_process:
                            filtered_inputs.append(content)
                        else:
                            logger.debug(f"{self.id}: Skipping content {content.id.canonical_id} due to condition not met.")
                            skipped_inputs.append(content)
                    
            
            # Call the abstract process_input method
            if filtered_inputs: # some inputs passed the condition
                processed_content = await self.process_input(filtered_inputs, ctx)
                # merge back skipped inputs
                if isinstance(processed_content, Content):
                    processed_content = [processed_content] + skipped_inputs
                else:
                    processed_content.extend(skipped_inputs)
            elif not skipped_inputs: # no filtering applied
                processed_content = await self.process_input(input, ctx)
            else: # all inputs were skipped
                logger.debug(f"{self.id}: Skipping all input contents due to condition not met.")
                processed_content = input # pass through original inputs
                
            # Validate output
            if not isinstance(processed_content, Content) and not (isinstance(processed_content, list) and all(isinstance(ci, Content) for ci in processed_content)):
                raise TypeError(
                    f"{self.id}: must return a Content instance or a list of Content instances, "
                    f"got {type(processed_content)}"
                )
            
            # Update statistics
            elapsed = (datetime.now() - start_time).total_seconds()
            
            # Send the processed content item(s) downstream
            await self._send_downstream(processed_content, ctx)
            
            logger.info(
                    f"{self.id}: completed processing {1 if isinstance(input, Content) else f'{len(input)} input content item(s)'} "
                    f" and produced {1 if isinstance(processed_content, Content) else f'{len(processed_content)} output content item(s)'} "
                    f"in {elapsed:.2f}s"
                )
            
            # Yield the processed content item(s) as output
            await ctx.yield_output(processed_content)
            
        except Exception as e:
            elapsed = (datetime.now() - start_time).total_seconds()
            
            logger.error(
                f"{self.id}: failed processing input {input.id if isinstance(input, Content) else f'{len(input)} content item(s)'} "
                f"after {elapsed:.2f}s: {str(e)}",
                exc_info=True
            )
            
            if self.fail_pipeline_on_error:
                raise e
            else:
                # Pass through the original content if the error is not fatal; record the failure on the items
                self._record_failure(input, start_time, e)
                await self._send_downstream(input, ctx)
                await ctx.yield_output(input)
    
    async def cleanup(self) -> None:
        """
        Release resources created while the pipeline ran (for example temporary files).
        
        Called by ``PipelineExecutor`` when a run finishes and when it is closed. The default
        implementation does nothing; executors that create resources override it.
        """
        return None
    
    @abstractmethod
    async def process_input(
        self,
        input: Union[Content, List[Content]],
        ctx: WorkflowContext[Union[Content, List[Content]], Union[Content, List[Content]]]
    ) -> Union[Content, List[Content]]:
        """
        Process a single content item or a list of content items.
        
        This method must be implemented by subclasses to define the
        specific content processing logic.
        
        Args:
            input: The content item or list of content items to process
            ctx: The workflow execution context providing access to:
                - Shared state
                - Message passing capabilities
        
        Returns:
            The processed content item or a list of processed content items
            
        Raises:
            Exception: If processing fails and fail_on_error is True
        """
        raise NotImplementedError("Subclasses must implement process_input method")
    
    def __repr__(self) -> str:
        return (
            f"{self.__class__.__name__}(id='{self.id}', "
            f"enabled={self.enabled}"
        )