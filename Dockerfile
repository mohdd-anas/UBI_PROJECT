# syntax=docker/dockerfile:1
# Single image: API + worker + built SPA. Host-agnostic; the platform only supplies $PORT and env vars.

# ---- 1. Frontend build ----
FROM node:20-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY frontend/ ./
RUN npm run build

# ---- 2. Runtime ----
FROM python:3.12-slim AS runtime
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-osd \
 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

# Many hosts (e.g. Hugging Face Spaces) run containers as uid 1000.
RUN useradd --create-home --uid 1000 app
WORKDIR /app/backend
ENV PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/app/venv \
    PATH="/app/venv/bin:$PATH" \
    EMBED_CACHE_DIR=/app/models \
    PORT=7860

COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev

# Bake the local embedding model into the image so startup needs no download.
ARG EMBED_MODEL=BAAI/bge-small-en-v1.5
RUN python -c "from fastembed import TextEmbedding; TextEmbedding(model_name='${EMBED_MODEL}', cache_dir='/app/models')"

COPY backend/ ./
COPY --from=frontend /frontend/dist ./app/static
RUN chown -R app:app /app
USER app
EXPOSE 7860
CMD ["./start.sh"]
