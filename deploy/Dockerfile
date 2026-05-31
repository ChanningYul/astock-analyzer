# astock-analyzer 测试/演示环境镜像（多阶段构建）

FROM node:22-alpine AS frontend-build

WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build


FROM python:3.12-slim AS python-base

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ app/
COPY fetchers/ fetchers/
COPY extractors/ extractors/
COPY interpreters/ interpreters/
COPY sectors/ sectors/
COPY storage/ storage/
COPY scripts/ scripts/

ENV ASTOCK_DATA_DIR=/app/data \
    ASTOCK_DUCKDB_PATH=/app/data/astock.duckdb \
    ASTOCK_LOG_DIR=/app/log \
    LEGACY_ZSXQ_DB_PATH=/app/data/quantaly.db

RUN mkdir -p /app/data /app/log


FROM python-base AS api

COPY --from=frontend-build /app/frontend/dist /app/frontend/dist

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --retries=12 --start-period=20s \
    CMD curl -f http://127.0.0.1:8000/api/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]


FROM nginx:1.27-alpine AS web

RUN apk add --no-cache curl

COPY deploy/nginx/default.conf /etc/nginx/conf.d/default.conf
COPY --from=frontend-build /app/frontend/dist /usr/share/nginx/html

HEALTHCHECK --interval=10s --timeout=5s --retries=12 --start-period=10s \
    CMD curl -f http://127.0.0.1/api/health || exit 1


FROM python-base AS single

RUN apt-get update \
    && apt-get install -y --no-install-recommends nginx \
    && rm -rf /var/lib/apt/lists/* \
    && rm -f /etc/nginx/sites-enabled/default

COPY --from=frontend-build /app/frontend/dist /usr/share/nginx/html
COPY deploy/nginx/single.conf /etc/nginx/conf.d/default.conf
COPY deploy/entrypoint-single.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

EXPOSE 80

HEALTHCHECK --interval=10s --timeout=5s --retries=12 --start-period=25s \
    CMD curl -f http://127.0.0.1/api/health || exit 1

ENTRYPOINT ["/entrypoint.sh"]
