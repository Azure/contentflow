# ContentFlow API - Dockerfile for Azure Container Apps deployment
FROM python:3.13-slim

# Set working directory
WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    g++ \
    && rm -rf /var/lib/apt/lists/*

# Keep packaging tools current (security fixes)
RUN pip install --no-cache-dir --upgrade pip setuptools

# Copy contentflow-lib first (shared dependency)
COPY contentflow-lib /app/contentflow-lib

# Install contentflow-lib
WORKDIR /app/contentflow-lib
RUN pip install --no-cache-dir -e .

# Headless Chromium for the web_scraper executor (Playwright), in a shared path readable by the non-root user.
# libatomic1 is required by Playwright's bundled Node driver on Debian 13.
# Build with --build-arg INSTALL_BROWSER=false to skip it when web scraping isn't used.
ARG INSTALL_BROWSER=true
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN if [ "$INSTALL_BROWSER" = "true" ]; then \
        apt-get update && apt-get install -y --no-install-recommends libatomic1 \
        && python -m playwright install --with-deps --only-shell chromium \
        && rm -rf /var/lib/apt/lists/*; \
    fi

# Switch to API directory
WORKDIR /app/contentflow-api

# Copy API requirements
COPY contentflow-api/requirements.txt .

# Install API dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy API code
COPY contentflow-api/ .

# Environment variables (can be overridden at runtime)
ENV PYTHONUNBUFFERED=1
ENV API_SERVER_HOST=0.0.0.0
ENV API_SERVER_PORT=8090

# Expose port
EXPOSE 8090

# Run as an unprivileged user
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin contentflow
USER 10001

# Health check (anonymous liveness endpoint)
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8090/healthz', timeout=5).status == 200 else 1)" || exit 1

# Run the API server
CMD ["python", "main.py"]
