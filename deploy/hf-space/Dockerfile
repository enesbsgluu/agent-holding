# Hugging Face Space (Docker SDK) for the public demo.
# The Space builds this file; it installs agent-holding from GitHub at a pinned commit.
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*

ARG REF=main
RUN git clone https://github.com/enesbsgluu/agent-holding /app && git -C /app checkout "$REF"
WORKDIR /app
RUN pip install --no-cache-dir -e ".[web,otel,vector,embed]"

# Spaces run as uid 1000; the embedding model is downloaded at build time so no visitor waits for it
RUN useradd -m -u 1000 user && mkdir -p /app/.cache && chown -R user /app
USER user
ENV HOME=/home/user FASTEMBED_CACHE_PATH=/home/user/fastembed HOLDING_GEMINI_MODEL=gemini-3.5-flash-lite
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5')"

EXPOSE 7860
CMD ["uvicorn", "agent_holding.web:app", "--host", "0.0.0.0", "--port", "7860", "--proxy-headers", "--forwarded-allow-ips", "*"]
