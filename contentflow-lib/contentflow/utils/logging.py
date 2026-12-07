"""
Logging setup for the ContentFlow API.
"""
import logging
import os
from azure.monitor.opentelemetry import configure_azure_monitor

from .secrets import redact_text


class SensitiveDataFilter(logging.Filter):
    """Masks tokens, keys, SAS signatures and SSN-like values before records are emitted."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        redacted = redact_text(message)
        if redacted != message:
            record.msg = redacted
            record.args = None
        return True


def _add_sensitive_data_filter(target_logger: logging.Logger) -> None:
    for handler in target_logger.handlers:
        if not any(isinstance(f, SensitiveDataFilter) for f in handler.filters):
            handler.addFilter(SensitiveDataFilter())

class CustomConsoleColoredFormatter(logging.Formatter):
    
    grey = '\x1b[38;21m'
    blue = '\x1b[38;5;39m'
    yellow = '\x1b[38;5;226m'
    red = '\x1b[38;5;196m'
    bold_red = '\x1b[31;1m'
    reset = '\x1b[0m'

    format_str = "%(asctime)s - %(name)s - %(levelname)s - %(message)s (%(filename)s:%(lineno)d)"

    FORMATS = {
        logging.DEBUG: grey + format_str + reset,
        logging.INFO: blue + format_str + reset,
        logging.WARNING: yellow + format_str + reset,
        logging.ERROR: red + format_str + reset,
        logging.CRITICAL: bold_red + format_str + reset
    }

    def format(self, record):
        log_fmt = self.FORMATS.get(record.levelno)
        formatter = logging.Formatter(log_fmt)
        return redact_text(formatter.format(record))
    
    
class CustomAppInsightsFormatter(logging.Formatter):

    format_str = "%(levelname)s: %(message)s (%(name)s)"

    def format(self, record):
        formatter = logging.Formatter(self.format_str)
        return redact_text(formatter.format(record))
    

def setup_logging(log_level: str = "DEBUG"):
    # Create a logger
    logger = logging.getLogger()
    
    # Clear any existing handlers to prevent duplicates
    logger.handlers.clear()
    
    if log_level == "DEBUG":
        logger.setLevel(logging.DEBUG)
    else:
        logger.setLevel(logging.INFO)
    
    # Only add handler if none exist
    if not logger.handlers:
        # Create a console handler and set the formatter
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(CustomConsoleColoredFormatter())

        # Add the console handler to the logger
        logger.addHandler(console_handler)
    
    
    # # Disable the App Insights VERY verbose logger
    logging.getLogger('azure.core').setLevel(logging.WARNING)
    logging.getLogger('openai').setLevel(logging.WARNING)
    logging.getLogger('azure.identity').setLevel(logging.WARNING)
    logging.getLogger('httpcore').setLevel(logging.WARNING)
    logging.getLogger('agent_framework').setLevel(logging.INFO)
    logging.getLogger('httpx').setLevel(logging.WARNING)
    logging.getLogger('urllib3.connectionpool').setLevel(logging.INFO)
    logging.getLogger('uvicorn').setLevel(logging.INFO)
    logging.getLogger('azure.cosmos').setLevel(logging.WARNING)
    logging.getLogger('msal.token_cache').setLevel(logging.WARNING)
    logging.getLogger('azure.monitor.opentelemetry').setLevel(logging.ERROR)
    logging.getLogger('opentelemetry').setLevel(logging.ERROR)
    logging.getLogger('asyncio').setLevel(logging.ERROR)
    
    # Configure OpenTelemetry to use Azure Monitor with the 
    # APPLICATIONINSIGHTS_CONNECTION_STRING environment variable.
    if os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING", ""):
        configure_azure_monitor(logger_name="contentflow", logging_formatter=CustomAppInsightsFormatter())
    else:
        logger.warning("APPLICATIONINSIGHTS_CONNECTION_STRING is empty. Skipping Azure Monitor configuration.")

    for target in (logger, logging.getLogger("contentflow")):
        _add_sensitive_data_filter(target)
