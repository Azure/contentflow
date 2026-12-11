"""
Main application entry point for the ContentFlow API.
"""

from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from contentflow.utils import setup_logging

from app.core.security import (
    UPLOAD_ROUTE_PATTERNS,
    BodySizeLimitMiddleware,
    SecurityHeadersMiddleware,
    register_exception_handlers,
)
from app.dependencies import get_execution_runner, is_cosmos_ready
from app.routers import (
    auth_router,
    content_router,
    executors_router,
    health_router,
    pipelines_router,
    vaults_router,
)
from app.settings import get_settings
from app.startup import shutdown, startup


@asynccontextmanager
async def lifespan(app: FastAPI):
    await startup()
    yield
    await shutdown()


def initialize_api_application() -> FastAPI:
    settings = get_settings()
    # Collection routes are registered with and without the trailing slash, so no request is redirected
    app = FastAPI(**settings.get_fastapi_attributes(), lifespan=lifespan, redirect_slashes=False)

    register_exception_handlers(app)

    # CORS: explicit allowlist only. With no configured origins, no CORS headers are emitted and
    # browsers block cross-origin calls (fail closed).
    if settings.CORS_ALLOW_ORIGINS:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.CORS_ALLOW_ORIGINS,
            allow_credentials=settings.CORS_ALLOW_CREDENTIALS,
            allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
            expose_headers=["Location", "Retry-After", "X-Correlation-ID"],
            max_age=600,
        )
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.MAX_REQUEST_BODY_BYTES,
                       exempt_post_paths=UPLOAD_ROUTE_PATTERNS)
    app.add_middleware(SecurityHeadersMiddleware)

    app.include_router(health_router, prefix="/api")
    app.include_router(auth_router, prefix="/api")
    app.include_router(pipelines_router, prefix="/api")
    app.include_router(executors_router, prefix="/api")
    app.include_router(content_router, prefix="/api")
    if settings.FEATURE_VAULTS_ENABLED:
        app.include_router(vaults_router, prefix="/api")

    @app.get("/", include_in_schema=False)
    async def root():
        return {"service": "ContentFlow API"}

    @app.get("/healthz", include_in_schema=False)
    async def liveness():
        """Anonymous liveness probe: the process is serving requests."""
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    async def readiness():
        """Anonymous readiness probe: dependencies initialised and the execution runner alive."""
        runner = get_execution_runner()
        runner_ok = not get_settings().EXECUTION_RUNNER_ENABLED or (runner is not None and runner.is_running)
        ready = is_cosmos_ready() and runner_ok
        return JSONResponse({"status": "ready" if ready else "not_ready"}, status_code=200 if ready else 503)

    return app


app_settings = get_settings()

setup_logging(app_settings.LOG_LEVEL)

app: FastAPI = initialize_api_application()

if __name__ == "__main__":
    uvicorn.run("main:app",
                reload=app_settings.DEBUG and app_settings.is_development,
                host=app_settings.API_SERVER_HOST,
                port=app_settings.API_SERVER_PORT,
                workers=app_settings.API_SERVER_WORKERS,
                use_colors=True,
                timeout_graceful_shutdown=app_settings.EXECUTION_DRAIN_SECONDS + 30,
                log_config=None)  # Disable uvicorn's default logging config
