# agent-holding: the CLI and the evaluations in one image.
#   docker build -t agent-holding .
#   docker run --rm agent-holding ask "Why did Hershey's net sales grow in 2010?"
#   docker run --rm agent-holding eval --gate
# Live models: pass GEMINI_API_KEY or ANTHROPIC_API_KEY with -e at run time; no key is baked into the image.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
RUN useradd --create-home --uid 10001 holding

# the package is installed editable from /app/src
COPY pyproject.toml README.md LICENSE NOTICE ./
COPY src ./src
RUN pip install -e ".[otel,vector]"     # editable: the code finds config/ and data/ next to src/

COPY config ./config
COPY data ./data
COPY skills ./skills
COPY scripts ./scripts
COPY results ./results

# the evaluations write results/, .cache/, config/retrieval.json and the README tables
RUN mkdir -p /app/.cache && chown -R holding:holding /app/results /app/.cache /app/config /app/README.md
USER holding

ENTRYPOINT ["holding"]
CMD ["--help"]
