"""Structured audit events for security-relevant operations."""

import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional

audit_logger = logging.getLogger("contentflow.audit")


def audit(action: str, principal: Optional[Any] = None, outcome: str = "success",
          resource_type: Optional[str] = None, resource_id: Optional[str] = None, **details: Any) -> None:
    """Emit an audit event. Exported to Application Insights with queryable custom dimensions."""
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "action": action,
        "outcome": outcome,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "caller_object_id": getattr(principal, "object_id", None),
        "caller_client_app_id": getattr(principal, "client_app_id", None),
        "caller_name": getattr(principal, "display_name", None),
        "caller_is_application": getattr(principal, "is_application", None),
        **details,
    }
    audit_logger.info(
        "AUDIT %s", json.dumps(event, default=str),
        extra={
            "audit_action": action,
            "audit_outcome": outcome,
            "audit_resource_type": resource_type or "",
            "audit_resource_id": resource_id or "",
            "audit_caller_object_id": event["caller_object_id"] or "",
            "audit_caller_client_app_id": event["caller_client_app_id"] or "",
        },
    )
