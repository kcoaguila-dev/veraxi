FROM python:3.12-slim

# Set working directory
WORKDIR /app

# Set Python path so `backend` module can be imported
ENV PYTHONPATH=/app

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# Install system dependencies (OpenCV/Docling only when requested via INSTALL_EXTRAS).
# libpango/libcairo/libgdk-pixbuf are WeasyPrint's runtime libraries: the
# artifact Office/PDF export (backend/services/office_export.py) needs them
# in every image, not just the extras builds.
ARG INSTALL_EXTRAS=""
# hadolint ignore=DL3008
RUN apt-get update && \
    if echo "$INSTALL_EXTRAS" | grep -Eq "ocr|full"; then \
        apt-get install -y --no-install-recommends ripgrep libgl1 libglib2.0-0 libmagic1 libpango-1.0-0 libpangoft2-1.0-0 libcairo2 libgdk-pixbuf-2.0-0 libffi8 shared-mime-info; \
    else \
        apt-get install -y --no-install-recommends ripgrep libmagic1 libpango-1.0-0 libpangoft2-1.0-0 libcairo2 libgdk-pixbuf-2.0-0 libffi8 shared-mime-info; \
    fi && \
    rm -rf /var/lib/apt/lists/*

# Install third-party python dependencies first so code edits don't invalidate the 8GB layer
COPY pyproject.toml /app/backend/pyproject.toml
WORKDIR /app/backend
# hadolint ignore=DL3013
RUN if [ -n "$INSTALL_EXTRAS" ]; then pip install --no-cache-dir ".[${INSTALL_EXTRAS}]"; else pip install --no-cache-dir .; fi
WORKDIR /app
RUN python -m spacy download xx_ent_wiki_sm && python -m spacy download en_core_web_sm
RUN if echo "$INSTALL_EXTRAS" | grep -Eq "browser|full"; then playwright install --with-deps chromium; fi

# Copy the backend source after dependencies are cached
COPY . /app/backend/
RUN pip install --no-cache-dir --no-deps /app/backend

# Create non-root user with explicit numeric UID for security
RUN useradd -m -u 10001 appuser && chown -R appuser:appuser /app
USER 10001

# Cloud Run ignores EXPOSE, but we keep it for local documentation
EXPOSE 8080

# Start server (Reads $PORT from Cloud Run, defaults to 8000 locally)
CMD ["sh", "-c", "uvicorn backend.api_gateway:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips=${TRUSTED_PROXY_HOSTS:-127.0.0.1}"]
