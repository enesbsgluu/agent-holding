# Render web service (free plan) for the public demo. Build context: the repository root.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FASTEMBED_CACHE_PATH=/app/.fastembed \
    HOLDING_GEMINI_MODEL=gemini-3.5-flash-lite

# The free plan gives 512 MB and a fraction of one core. As measured in CI (six uncached questions), the
# defaults reached the limit; one thread everywhere, two malloc arenas and the lean embedding model
# peaked at 388 MiB. The same vectors come out. CI holds the image to a ceiling (scripts/demo_memory.sh).
ENV HOLDING_EMBED_LEAN=1 \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    MALLOC_ARENA_MAX=2

WORKDIR /app
COPY . .
RUN pip install -e ".[web,otel,embed]"
# the query embedding model is fetched at build time, so no visitor waits for the download
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5')"
RUN useradd --create-home --uid 10001 web && mkdir -p /app/.cache && chown -R web /app
USER web

# Render sets PORT; the demo binds to it
CMD uvicorn agent_holding.web:app --host 0.0.0.0 --port ${PORT:-10000} --proxy-headers --forwarded-allow-ips "*"
