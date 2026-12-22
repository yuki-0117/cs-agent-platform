# 單一映像：api 與 mcp server 共用，以不同 command 啟動
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data

WORKDIR /app
COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY app ./app
COPY mcp_server ./mcp_server
COPY eval ./eval
COPY improve ./improve
COPY skills ./skills
COPY data/kb ./data/kb

# 非 root 執行（治理：最小權限）
RUN useradd --create-home --uid 10001 agent && mkdir -p /data && chown -R agent:agent /data /app
USER agent

EXPOSE 8000 8100
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request,os; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8000')+'/healthz')"

CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000"]
