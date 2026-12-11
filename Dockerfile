# The chat page for a server: Python, the CPU build of PyTorch and the E5 search model.
# Built by compose.prod.yaml, or for Cloud Run (docs/cloud-run.md). The index is not inside:
# it is restored into PostgreSQL.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 HF_HOME=/opt/huggingface TZ=Europe/Berlin
WORKDIR /app

# CPU-only PyTorch is about 5 times smaller than the default build with GPU support.
RUN pip install "torch==2.15.0" --index-url https://download.pytorch.org/whl/cpu
COPY pyproject.toml README.md ./
COPY deploy/constraints.txt deploy/
COPY src ./src
RUN pip install ".[embeddings,llm,web]" -c deploy/constraints.txt
# The model that embedded the index, downloaded once at build time (about 470 MB).
RUN python -c "from sentence_transformers import SentenceTransformer as S; S('intfloat/multilingual-e5-small')"

RUN useradd --system --uid 10001 --no-create-home bot && mkdir /data && chown bot /data
USER bot
ENV HF_HUB_OFFLINE=1 INSURANCE_BOT_WEB_USAGE_PATH=/data/web_usage.sqlite
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s \
  CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/health', timeout=4)"]
CMD ["python", "-m", "insurance_bot.web.production"]
