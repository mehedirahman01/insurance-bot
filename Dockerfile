# The chat page for a server: Python, ONNX Runtime and the E5 search model.
# Built by compose.prod.yaml, or for Cloud Run (docs/cloud-run.md). The index is not inside:
# it is restored into PostgreSQL.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 TZ=Europe/Berlin
WORKDIR /app

# The official ONNX files of the E5 model that embedded the index (470 MB), pinned and checked.
# ONNX Runtime needs no PyTorch, which Cloud Run took over a minute to load.
COPY deploy/fetch_model.py deploy/
RUN python deploy/fetch_model.py /opt/e5
COPY pyproject.toml README.md ./
COPY deploy/constraints.txt deploy/
COPY src ./src
RUN pip install ".[onnx,llm,web]" -c deploy/constraints.txt

RUN useradd --system --uid 10001 --no-create-home bot && mkdir /data && chown bot /data
USER bot
ENV INSURANCE_BOT_E5_ONNX_DIR=/opt/e5 ORT_DISABLE_TELEMETRY=1 \
    INSURANCE_BOT_WEB_USAGE_PATH=/data/web_usage.sqlite
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s \
  CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/health', timeout=4)"]
CMD ["python", "-m", "insurance_bot.web.production"]
