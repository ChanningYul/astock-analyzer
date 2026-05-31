# 测试环境种子数据

## 方式一：启动后自动同步（推荐）

一键脚本会在服务就绪后尝试导入 L1 行情数据：

```bash
./scripts/test-env-seed.sh
# 或
make test-seed
```

等价于在容器内执行：

```bash
python scripts/sync_all.py --only market --top-n 100 --no-llm
```

需要容器能访问外网（AKShare 数据源）。

## 方式二：离线 DuckDB 快照

若希望无网络也能演示 UI，可将脱敏后的 DuckDB 放到本目录：

```
deploy/seed/astock.duckdb
```

然后执行：

```bash
./scripts/test-env-seed.sh --from-file
```

脚本会把快照复制进 Docker volume。注意：

- 文件可能较大，默认不随仓库提交
- 请确保数据已脱敏且符合合规要求

## 数据档位说明

| 档位 | 命令 | 依赖 |
|------|------|------|
| L0 | 仅启动 compose | 无 |
| L1 | `--only market --no-llm` | 外网 AKShare |
| L2 | `--only all`（不含 LLM） | 外网 + 可选 ZSXQ_TOKEN |
| L3 | 去掉 `--no-llm` | 另需 LLM_API_KEY |
