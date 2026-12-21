FROM node:22-bookworm-slim AS web
WORKDIR /web
COPY frontend-next/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend-next/ ./
RUN npm run build

FROM python:3.13-slim
ENV PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    HOST=127.0.0.1 YUN_ERP_DATA_DIR=/var/lib/yun-erp
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN python -m pip install --no-cache-dir -r backend/requirements.txt \
    && mkdir -p /var/lib/yun-erp && chown 10001:10001 /var/lib/yun-erp
COPY backend/ backend/
COPY LICENSE NOTICE ./
COPY extension/ extension/
COPY --from=web /web/dist/ frontend-next/dist/
USER 10001:10001
HEALTHCHECK --interval=10s --timeout=4s --start-period=25s --retries=5 \
    CMD ["python", "-c", "from urllib.request import urlopen; import json,os; port=os.environ.get('PORT','5000'); assert json.load(urlopen(f'http://127.0.0.1:{port}/api/health', timeout=3))['data']['service']=='yun-erp-api'"]
CMD ["python", "backend/serve.py", "--no-browser"]
