#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ENV_FILE="deploy/.env.test"
COMPOSE_FILE="deploy/docker-compose.single.yml"
PORT="${ASTOCK_TEST_PORT:-8080}"

docker_cmd() {
  if docker info >/dev/null 2>&1; then
    docker "$@"
    return
  fi
  if command -v sudo >/dev/null 2>&1 && sudo docker info >/dev/null 2>&1; then
    sudo docker "$@"
    return
  fi
  echo "错误：Docker 未安装或未启动。请先运行 ./scripts/install-docker.sh" >&2
  exit 1
}

if [[ ! -f "$ENV_FILE" ]]; then
  cp deploy/.env.test.example "$ENV_FILE"
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a
PORT="${ASTOCK_TEST_PORT:-8080}"

echo "==> 构建并启动单容器测试环境（端口 ${PORT}）..."
docker_cmd compose -f "$COMPOSE_FILE" up -d --build

for _ in $(seq 1 60); do
  if curl -sf "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then
    echo "单容器环境已就绪: http://127.0.0.1:${PORT}/"
    exit 0
  fi
  sleep 2
done

echo "错误：等待健康检查超时" >&2
exit 1
