"""
Startup and initialization logic for the application.
"""
import logging
from opentelemetry import trace

from app.dependencies import (
    close_all,
    initialize_blob_storage,
    initialize_cosmos,
    initialize_executor_catalog,
    start_execution_runner,
    stop_execution_runner,
)
from app.settings import get_settings

logger = logging.getLogger("contentflow.api.startup")


class InsecureConfigurationError(RuntimeError):
    """The API refuses to start with an insecure configuration."""


def validate_security_configuration() -> None:
    settings = get_settings()
    errors = settings.validate_security()
    if errors:
        for error in errors:
            logger.critical(f"Security configuration error: {error}")
        raise InsecureConfigurationError("; ".join(errors))
    if not settings.AUTH_ENABLED:
        logger.warning("AUTHENTICATION IS DISABLED (development environment). Never use this configuration in Azure.")
    if not settings.CORS_ALLOW_ORIGINS:
        logger.info("No CORS origins configured; cross-origin browser access is disabled.")


async def startup_tasks():
    """Run all startup tasks"""
    logger.info("Starting application initialization tasks...")

    has_errors = False
    for task in (initialize_cosmos, initialize_blob_storage, initialize_executor_catalog, start_execution_runner):
        logger.info(f"Running startup task: {task.__name__}")
        try:
            await task()
        except Exception as e:
            has_errors = True
            logger.error(f"Error in startup task {task.__name__}: {type(e).__name__}")
            logger.exception(e)

    if has_errors:
        logger.warning("⚠️ Application initialization completed with errors")
    else:
        logger.info("✅ Application initialization completed")


async def startup():
    tracer = trace.get_tracer("contentflow-api.startup")
    with tracer.start_as_current_span("startup"):
        logger.info("Application is starting up...")
        validate_security_configuration()
        await startup_tasks()


async def shutdown():
    logger.info("Application is shutting down; draining in-flight executions...")
    try:
        await stop_execution_runner()
    finally:
        await close_all()
