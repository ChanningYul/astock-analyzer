#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ENV_FILE="deploy/.env.test"
COMPOSE_FILE="deploy/docker-compose.test.yml"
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

compose_cmd() {
  docker_cmd compose -f "$COMPOSE_FILE" "$@"
}

if [[ ! -f "$ENV_FILE" ]]; then
  cp deploy/.env.test.example "$ENV_FILE"
  echo "已生成 $ENV_FILE（来自 example）"
fi

# shellcheck disable=SC1090
set -a
source "$ENV_FILE"
set +a
PORT="${ASTOCK_TEST_PORT:-8080}"

echo "==> 构建并启动测试环境（端口 ${PORT}）..."
compose_cmd up -d --build

echo "==> 等待服务就绪..."
for _ in $(seq 1 60); do
  if curl -sf "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then
    echo
    echo "测试环境已就绪："
    echo "  页面: http://127.0.0.1:${PORT}/"
    echo "  健康: http://127.0.0.1:${PORT}/api/health"
    echo
    echo "可选：导入 L1 行情种子数据"
    echo "  ./scripts/test-env-seed.sh"
    exit 0
  fi
  sleep 2
done

echo "错误：等待健康检查超时，请查看日志：docker compose -f $COMPOSE_FILE logs" >&2
exit 1
