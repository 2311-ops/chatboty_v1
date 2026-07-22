# syntax=docker/dockerfile:1

FROM python:3.12-slim AS builder

RUN pip install --no-cache-dir uv==0.5.11

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /build

# Install dependencies first so this layer is cached when only app code changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

COPY README.md ./
COPY app ./app
RUN uv sync --frozen --no-dev

# Pre-warm the local embedding model cache at build time so the container
# never needs network access to Hugging Face Hub at runtime/startup.
RUN mkdir -p /build/fastembed_cache && \
    /build/.venv/bin/python -c "from fastembed import TextEmbedding; TextEmbedding(model_name='BAAI/bge-small-en-v1.5', cache_dir='/build/fastembed_cache')"


FROM python:3.12-slim AS runtime

# LibreOffice Calc (headless PDF export) + fontconfig + a metrically
# Times-New-Roman-compatible open font (Liberation Serif) - proprietary
# fonts are never bundled into the repository/image.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libreoffice-calc \
        fontconfig \
        fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --system app && useradd --system --gid app --create-home --home-dir /home/app app

WORKDIR /app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/home/app \
    DATA_DIR=/app/data \
    OUTPUT_DIR=/app/outputs \
    KNOWLEDGE_DIR=/app/private_assets/knowledge \
    TEMPLATE_PATH="/app/private_assets/templates/Ethiopia tender.xlsx" \
    APPROVED_FACTS_DIR=/app/private_assets/approved_facts

COPY --from=builder /build/.venv /app/.venv
COPY --from=builder /build/fastembed_cache /app/data/fastembed_cache
COPY app ./app
COPY scripts ./scripts

RUN mkdir -p /app/data /app/outputs /app/private_assets && \
    chown -R app:app /app/data /app/outputs /app/private_assets /home/app

USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5).status == 200 else 1)"

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
