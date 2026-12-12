"""
Queue client for managing task messages in Azure Storage Queue.

This module provides a wrapper around Azure Storage Queue for sending
and receiving processing tasks.
"""
import json
import logging
from typing import Optional, List
from azure.storage.queue import QueueClient, QueueMessage
from azure.identity import ChainedTokenCredential
from azure.core.exceptions import ResourceNotFoundError

from contentflow.utils import get_azure_credential, make_safe_json

from app.models import TaskMessage, ContentProcessingTask, InputSourceTask, TaskType

logger = logging.getLogger("contentflow.worker.queue_client")


class TaskQueueClient:
    """
    Client for managing task messages in Azure Storage Queue.
    
    This client provides methods to:
    - Send tasks to the queue
    - Receive tasks from the queue
    - Delete processed messages
    - Update message visibility
    """
    
    def __init__(
        self,
        queue_url: str,
        queue_name: str,
        credential: Optional[ChainedTokenCredential] = None,
        client: Optional[QueueClient] = None,
        poison_client: Optional[QueueClient] = None,
    ):
        """
        Initialize the task queue client.
        
        Args:
            queue_url: Azure Storage account queue URL
            queue_name: Name of the queue
            credential: Azure credential (uses DefaultAzureCredential if not provided)
            client: Optional pre-built queue client (used by tests)
            poison_client: Optional pre-built client for the poison queue (used by tests)
        """
        self.queue_url = queue_url
        self.queue_name = queue_name
        self.poison_queue_name = f"{queue_name}-poison"
        
        if client is None:
            self.credential = credential or get_azure_credential()
            self.client = QueueClient.from_queue_url(
                queue_url=f"{queue_url}/{queue_name}",
                credential=self.credential
            )
        else:
            self.credential = credential
            self.client = client
        
        self._poison_client = poison_client
        # None = not checked yet; the poison queue is optional and never created by the worker.
        # An injected work-queue client without a poison client means "no poison queue".
        self._poison_queue_exists: Optional[bool] = None
        if client is not None and poison_client is None:
            self._poison_queue_exists = False
        
        logger.info(f"Initialized TaskQueueClient for queue: {queue_name}")
    
    async def ensure_queue_exists(self):
        """Ensure the queue exists, create if it doesn't"""
        try:
            # Check if queue exists
            properties = self.client.get_queue_properties()
            logger.info(f"Queue '{self.queue_name}' exists with {properties.approximate_message_count} messages")
        except ResourceNotFoundError:
            # Create queue if it doesn't exist
            logger.info(f"Creating queue: {self.queue_name}")
            self.client.create_queue()
    
    def send_content_processing_task(
        self,
        task: ContentProcessingTask,
        visibility_timeout: Optional[int] = None
    ) -> str:
        """
        Send a content processing task to the queue.
        
        Args:
            task: ContentProcessingTask to send
            visibility_timeout: Optional visibility timeout in seconds
            
        Returns:
            Message ID
        """
        message = TaskMessage(
            task_type=TaskType.CONTENT_PROCESSING,
            payload=make_safe_json(task.model_dump())
        )
        return self._send_message(message, visibility_timeout)
    
    def send_input_source_task(
        self,
        task: InputSourceTask,
        visibility_timeout: Optional[int] = None
    ) -> str:
        """
        Send an input source loading task to the queue.
        
        Args:
            task: InputSourceTask to send
            visibility_timeout: Optional visibility timeout in seconds
            
        Returns:
            Message ID
        """
        message = TaskMessage(
            task_type=TaskType.INPUT_SOURCE_LOADING,
            payload=task.model_dump()
        )
        return self._send_message(message, visibility_timeout)
    
    def _send_message(
        self,
        message: TaskMessage,
        visibility_timeout: Optional[int] = None
    ) -> str:
        """
        Send a message to the queue.
        
        Args:
            message: TaskMessage to send
            visibility_timeout: Optional visibility timeout in seconds
            
        Returns:
            Message ID
        """
        message_text = json.dumps(message.model_dump())
        
        result = self.client.send_message(
            content=message_text,
            visibility_timeout=visibility_timeout
        )
        
        logger.debug(f"Sent message to queue: {result.id}")
        return result.id
    
    def receive_messages(
        self,
        max_messages: int = 1,
        visibility_timeout: int = 300
    ) -> List[QueueMessage]:
        """
        Receive messages from the queue.
        
        Args:
            max_messages: Maximum number of messages to receive
            visibility_timeout: Visibility timeout in seconds
            
        Returns:
            List of QueueMessage objects
        """
        messages = self.client.receive_messages(
            max_messages=max_messages,
            visibility_timeout=visibility_timeout
        )
        
        return list(messages)
    
    def parse_message(self, message: QueueMessage) -> tuple[TaskType, dict]:
        """
        Parse a queue message into a task.
        
        Args:
            message: QueueMessage from the queue
            
        Returns:
            Tuple of (TaskType, task_payload_dict)
        """
        try:
            # Parse message content
            message_data = json.loads(message.content)
            
            # Extract task type and payload
            task_type = TaskType(message_data["task_type"])
            payload = message_data["payload"]
            
            return task_type, payload
            
        except Exception as e:
            logger.error(f"Failed to parse message {message.id}: {e}")
            raise
    
    def delete_message(self, message: QueueMessage):
        """
        Delete a message from the queue after successful processing.
        
        Args:
            message: QueueMessage to delete
        """
        try:
            self.client.delete_message(message.id, message.pop_receipt)
            logger.debug(f"Deleted message: {message.id}")
        except Exception as e:
            logger.error(f"Failed to delete message {message.id}: {e}")
            raise
    
    def update_message_visibility(
        self,
        message: QueueMessage,
        visibility_timeout: int
    ) -> QueueMessage:
        """
        Update message visibility timeout (e.g., to extend processing time).
        
        Every update returns a new pop receipt; callers must use it for the next update or delete.
        
        Args:
            message: QueueMessage to update
            visibility_timeout: New visibility timeout in seconds
            
        Returns:
            Updated QueueMessage (carries the new pop receipt)
        """
        try:
            updated = self.client.update_message(
                message.id,
                message.pop_receipt,
                visibility_timeout=visibility_timeout
            )
            logger.debug(f"Updated message visibility: {message.id} ({visibility_timeout}s)")
            return updated
        except Exception as e:
            logger.error(f"Failed to update message visibility {message.id}: {e}")
            raise
    
    def _get_poison_client(self) -> Optional[QueueClient]:
        """The client for ``<queue>-poison`` if that queue exists, otherwise None (checked once)."""
        if self._poison_queue_exists is None:
            try:
                if self._poison_client is None:
                    self._poison_client = QueueClient.from_queue_url(
                        queue_url=f"{self.queue_url}/{self.poison_queue_name}",
                        credential=self.credential
                    )
                self._poison_client.get_queue_properties()
                self._poison_queue_exists = True
                logger.info(f"Poison queue '{self.poison_queue_name}' found; exhausted messages are moved there")
            except ResourceNotFoundError:
                self._poison_queue_exists = False
                logger.info(f"No poison queue '{self.poison_queue_name}'; exhausted messages are deleted")
            except Exception as e:
                # Don't cache transient errors; deleting the message is still safe because the
                # vault execution record keeps the failure and the content identifiers.
                logger.warning(f"Could not check poison queue '{self.poison_queue_name}': {e}")
                return None
        return self._poison_client if self._poison_queue_exists else None
    
    def dead_letter_message(self, message: QueueMessage, reason: str) -> bool:
        """
        Remove a message that will never succeed from the work queue.
        
        The message is copied to ``<queue>-poison`` when that queue exists (it is optional and
        never created by the worker), then deleted.
        
        Returns:
            True if the message was copied to the poison queue, False if it was only deleted
        """
        moved = False
        poison = self._get_poison_client()
        if poison is not None:
            try:
                poison.send_message(content=message.content)
                moved = True
            except Exception as e:
                logger.warning(f"Failed to copy message {message.id} to poison queue: {e}")
        self.delete_message(message)
        logger.warning(
            f"Dead-lettered message {message.id} ({'moved to ' + self.poison_queue_name if moved else 'deleted'}): {reason}"
        )
        return moved
    
    def get_queue_length(self) -> int:
        """
        Get approximate number of messages in the queue.
        
        Returns:
            Approximate message count
        """
        try:
            properties = self.client.get_queue_properties()
            return properties.approximate_message_count
        except Exception as e:
            logger.error(f"Failed to get queue properties: {e}")
            return 0
