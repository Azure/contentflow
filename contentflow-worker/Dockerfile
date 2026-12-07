# ContentFlow Worker - Multi-processing Content Processing Engine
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

# Switch to Worker directory
WORKDIR /app/contentflow-worker

# Copy Worker requirements
COPY contentflow-worker/requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy worker code
COPY contentflow-worker/ .

# # Set Python path to include contentflow-lib
# ENV PYTHONPATH="/app:/app/contentflow-lib:${PYTHONPATH}"

# Environment variables (can be overridden)
ENV WORKER_NAME=contentflow-worker
ENV NUM_PROCESSING_WORKERS=4
ENV NUM_SOURCE_WORKERS=2
ENV LOG_LEVEL=INFO

# Run as an unprivileged user
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin contentflow
USER 10001

# Run the worker
CMD ["python", "main.py"]
