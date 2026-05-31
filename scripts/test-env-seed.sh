#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

COMPOSE_FILE="deploy/docker-compose.test.yml"
SEED_DB="deploy/seed/astock.duckdb"
FROM_FILE=0
SYNC_ARGS=(--only market --top-n 100 --no-llm)

usage() {
  cat <<'EOF'
用法: ./scripts/test-env-seed.sh [选项]

选项:
  --from-file    从 deploy/seed/astock.duckdb 复制离线快照（若存在）
  --full         执行 market + sectors + zsxq（仍跳过 LLM）
  --with-llm     全量同步并启用 LLM（需配置 LLM_API_KEY）
  -h, --help     显示帮助
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --from-file)
      FROM_FILE=1
      shift
      ;;
    --full)
      SYNC_ARGS=(--only all --top-n 100 --no-llm)
      shift
      ;;
    --with-llm)
      SYNC_ARGS=(--only all --top-n 100)
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "未知参数: $1" >&2
      usage
      exit 1
      ;;
  esac
done

docker_cmd() {
  if docker info >/dev/null 2>&1; then
    docker "$@"
    return
  fi
  if command -v sudo >/dev/null 2>&1 && sudo docker info >/dev/null 2>&1; then
    sudo docker "$@"
    return
  fi
  echo "错误：Docker 未安装或未启动" >&2
  exit 1
}

compose_cmd() {
  docker_cmd compose -f "$COMPOSE_FILE" "$@"
}

if [[ "$FROM_FILE" -eq 1 ]]; then
  if [[ ! -f "$SEED_DB" ]]; then
    echo "错误：未找到 $SEED_DB，请参考 deploy/seed/README.md" >&2
    exit 1
  fi
  echo "==> 导入离线 DuckDB 快照..."
  compose_cmd cp "$SEED_DB" api:/app/data/astock.duckdb
  echo "离线快照已导入"
  exit 0
fi

echo "==> 在容器内执行同步: python scripts/sync_all.py ${SYNC_ARGS[*]}"
compose_cmd exec -T api python scripts/sync_all.py "${SYNC_ARGS[@]}"
echo "种子数据同步完成"
