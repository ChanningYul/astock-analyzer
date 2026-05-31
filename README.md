# astock-analyzer

A股市场信息分析系统。当前项目已从单一命令行流水线，扩展为 `FastAPI + DuckDB + Vite` 的 Web 化架构，同时保留原有 CLI 分析链路与部分兼容模块。

## 项目概览

系统围绕以下目标构建：

- 同步 A 股日线行情与股票基础资料
- 抓取知识星球投研内容并提取相关股票
- 自动进行板块归类与异动分析
- 基于行情、K 线与知识星球投研生成 LLM 解读
- 通过 Web 页面展示仪表盘、股票列表和个股详情

## 当前架构

### 主架构（最新）

```
app/                         # Web 后端主目录
├── main.py                  # FastAPI 入口，注册 API / CORS / 启动初始化
├── config.py                # .env 加载与路径、Token、API Key 配置
├── database.py              # SQLAlchemy + DuckDB 连接与 Session 管理
├── models.py                # 核心数据表模型
├── schemas.py               # API 请求/响应 schema
└── services/                # 业务服务层
    ├── market_service.py    # A股行情同步、股票列表、个股详情
    ├── zsxq_service.py      # 知识星球登录、分组配置、话题同步
    ├── analysis_service.py  # 板块映射、异动分析
    └── common.py            # 通用工具函数

frontend/                    # Vite 前端
├── index.html               # 单页入口
├── package.json             # 前端脚本
├── vite.config.js           # Vite 配置
└── src/
    ├── main.js              # 页面渲染、状态管理、API 调用
    └── style.css            # 样式

scripts/
└── sync_all.py              # 后端离线全量同步脚本
```

### 兼容保留（旧流水线）

```
main.py                      # 原命令行分析入口
fetchers/                    # AKShare（东方财富）行情与股票列表
extractors/                  # 股票代码/名称提取
storage/                     # 旧知识星球 SQLite 读取
interpreters/                # LLM 解读
display/                     # 终端与 Markdown 渲染
pushers/                     # 飞书推送
sectors/                     # 板块分类
vendor/zsxq-collector/       # 归档的 Go 采集器与 SQLite schema 参考
```

## 最新改动

相对旧版 CLI-only 结构，当前版本新增了以下核心能力：

1. 新增 `app/` 后端，提供 FastAPI Web API。
2. 新增 `frontend/` 前端，支持浏览器直接查看结果。
3. 数据存储升级为 `DuckDB` 主库，并保留旧 SQLite 导入兼容。
4. 知识星球同步支持官方 API 拉取，失败时回退本地旧库导入。
5. 新增扫码登录引导与 `zsxq_access_token` 手动保存流程。
6. 新增 `zsxq_groups`、`stock_analysis` 等持久化数据表。
7. 新增 `scripts/sync_all.py`，支持不经过前端直接全量同步。
8. A 股默认数据源为 **AKShare**（东方财富），无需 Tushare Token；重建板块映射接口返回中板块同步统计字段为 `boards`。

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
cd frontend && npm install
```

### 2. 配置环境变量

项目启动时会自动读取根目录 `.env` 文件。常用配置如下：

| 环境变量 | 说明 |
|---------|------|
| `ASTOCK_DATA_DIR` | 数据目录，默认 `data/` |
| `ASTOCK_DUCKDB_PATH` | DuckDB 文件路径，默认 `data/astock.duckdb` |
| `LEGACY_ZSXQ_DB_PATH` | 旧知识星球 SQLite 路径，默认 `data/quantaly.db` |
| `ZSXQ_LOGIN_URL` | 知识星球登录页，默认 `https://wx.zsxq.com/` |
| `ZSXQ_TOKEN` | 知识星球 access token |
| `ASTOCK_AKSHARE_SECTOR_TTL_HOURS` | AKShare 东方财富板块成分缓存时间（小时），默认 24；<=0 表示每次全量刷新成分 |
| `ASTOCK_TUSHARE_SECTOR_TTL_HOURS` | 兼容旧环境变量名，效果与 `ASTOCK_AKSHARE_SECTOR_TTL_HOURS` 相同 |
| `LLM_API_KEY` | LLM API Key；未设置时回退读取 `ZHIPU_API_KEY` |
| `LLM_API_URL` | LLM OpenAI 兼容接口地址，默认智谱 `chat/completions` 地址 |
| `LLM_MODEL_NAME` | LLM 模型名，默认 `glm-5.1` |
| `ZHIPU_API_KEY` | 兼容旧配置的智谱 API Key |
| `FEISHU_WEBHOOK_URL` | 飞书机器人 Webhook |

### 3. 启动后端

```bash
uvicorn app.main:app --reload
```

默认地址：`http://127.0.0.1:8000`

### 4. 启动前端

```bash
cd frontend
npm run dev
```

### 5. 离线同步数据

```bash
# 全量（含 LLM 异动分析）
python scripts/sync_all.py --days 7 --top-n 50
python scripts/sync_all.py --days 14 --top-n 100 --no-llm

# 独立流程
python scripts/sync_all.py --only market --top-n 200
python scripts/sync_all.py --only sectors --days 14 --akshare-full
python scripts/sync_all.py --only zsxq --days 7
```

### 6. 保留的旧版 CLI

```bash
python main.py --llm
python main.py -n 20 -d 14 --llm --push
python main.py --no-llm
```

## 测试环境一键部署（Docker）

适用于 Ubuntu 等 Linux 本机或 CI：单端口 `8080` 访问前后端，DuckDB 数据持久化在 Docker volume。

### 前置：安装 Docker（Ubuntu 24.04 示例）

```bash
./scripts/install-docker.sh
```

安装后若提示加入 `docker` 组，重新登录 shell 可免 `sudo`；否则脚本会自动尝试 `sudo docker`。

### 一键启动（双容器：API + Nginx，推荐）

```bash
make test-up
# 或
./scripts/test-env-up.sh
```

首次运行会自动从 `deploy/.env.test.example` 生成 `deploy/.env.test`。

- 页面：<http://127.0.0.1:8080/>
- 健康检查：<http://127.0.0.1:8080/api/health>

### 导入种子数据（可选）

```bash
make test-seed
# 或 ./scripts/test-env-seed.sh
```

默认同步 L1 行情（`market`，跳过 LLM，需外网 AKShare）。更多档位见 `deploy/seed/README.md`。

### 常用命令

| 命令 | 说明 |
|------|------|
| `make test-down` | 停止测试环境 |
| `make test-logs` | 查看容器日志 |
| `make test-single-up` | 单容器简化版（Nginx + Uvicorn 同镜像） |
| `make test-single-down` | 停止单容器环境 |

### 目录说明

```
deploy/
├── Dockerfile                  # 多阶段：frontend / api / web / single
├── docker-compose.test.yml     # 双容器测试栈（默认）
├── docker-compose.single.yml   # 单容器简化栈
├── nginx/                      # 反代与 WebSocket 配置
├── .env.test.example           # 环境变量模板
└── seed/                       # 可选离线 DuckDB 快照
```

CI 会在 push/PR 时运行 `.github/workflows/test-env-smoke.yml`，验证 build、health 与首页可访问。

## API 概览

`app/main.py` 当前提供以下主要接口：

- `GET /api/health`：健康检查
- `GET /api/dashboard`：仪表盘汇总数据
- `GET /api/zsxq/status`：知识星球 token 状态
- `POST /api/zsxq/token`：保存知识星球 token
- `POST /api/zsxq/login/qrcode`：生成登录二维码
- `GET /api/zsxq/groups`：获取分组配置
- `POST /api/zsxq/groups/refresh`：从知识星球刷新分组
- `GET /api/data/sources`：三类数据源统计与任务状态
- `POST /api/sync/market`：异步同步当日 K 线（股票列表 + 行情快照）
- `POST /api/sync/sectors`：异步同步板块数据（东财成分 + 投研映射）
- `POST /api/sync/zsxq`：异步同步知识星球话题
- `POST /api/sync/all`：串联以上三步
- `GET /api/sync/current?sync_type=market|sectors|zsxq|all`：查询进行中同步任务
- `POST /api/sync/analysis`：生成 LLM 异动分析（独立分析链路）
- `GET /api/trade-dates`：获取交易日列表
- `GET /api/sectors`：获取板块列表
- `GET /api/stocks`：获取股票排行
- `GET /api/stocks/{code}`：获取个股详情

## 核心数据流

### Web 主流程

```
AKShare（新浪优先，东财回退）行情快照 / 股票列表 ──→ market_bars / stock_profiles
AKShare（新浪优先，东财回退）行业·概念板块成分 ──→ stock_sector_map（source 为 akshare_*）
知识星球 API ─────→ research_items / zsxq_groups
        │                │
        └─ 失败回退 ──→ 旧 SQLite 导入

research_items + stock_profiles
          └──────────────→ 话题板块分类 ──→ stock_sector_map

market_bars + research_items + stock_sector_map + LLM
          └──────────────────────────→ stock_analysis

前端页面 ──→ Dashboard / Stocks / Stock Detail API
```

### 旧版 CLI 流程

```
AKShare 行情 + 知识星球 SQLite + 板块分类 + LLM 解读
                    └──────────────→ Markdown / 终端 / 飞书
```

## 前端功能

- **股票看板**（`#/`）：板块筛选、交易日切换、股票列表、行内异动解读、全量同步快捷入口
- **数据管理**（`#/data`）：三类数据源（K 线 / 板块 / 知识星球）独立统计与手动同步，各流程可并行执行
- 知识星球 token 缺失时展示登录引导

## 核心数据表

当前 DuckDB 中的核心表包括：

- `sync_settings`：系统配置与 token 状态
- `zsxq_groups`：知识星球分组、权重、启用状态
- `stock_profiles`：股票基础资料
- `sectors`：板块目录
- `stock_sector_map`：股票与板块映射
- `market_bars`：行情快照 / K 线基础数据
- `research_items`：知识星球投研资讯
- `stock_analysis`：异动分析结果
- `auth_sessions`：扫码登录会话

## 数据源

| 数据源 | 当前用途 | 接入方式 |
|--------|----------|----------|
| AKShare | A 股列表、实时快照、日线、行业/概念板块成分：**优先新浪财经**，失败回退东方财富 | `akshare` Python 库（无需 Token） |
| 知识星球 API | 星球列表、话题同步 | `requests` + Cookie Token |
| 旧 SQLite | 知识星球回补导入 | `storage/database.py` / `sqlite3` |
| 智谱AI | 个股异动解读 | `interpreters/llm_interpreter.py` |

## vendor 目录说明

`vendor/zsxq-collector/` 是归档的 Go 版知识星球采集器，当前用途主要有两类：

- 作为旧 SQLite 数据来源的 schema 参考
- 保留原始采集逻辑，便于后续对照或迁移

`storage/database.py` 当前默认读取项目内 `data/quantaly.db`，但仍保留对旧 schema 的兼容解析逻辑。

## 技术栈

- Python 3.11+
- FastAPI + SQLAlchemy
- DuckDB + duckdb-engine
- AKShare + pandas
- requests + qrcode
- Vite 原生前端
- 兼容保留 Rich / Markdown / 飞书推送链路

## 现状与待改进

- `app/` 与旧 `main.py` 流水线并存，后续可考虑收敛为统一入口。
- 目前知识星球登录仍是“扫码打开官网 + 手动粘贴 token”，尚未实现自动回填。
- 旧 SQLite 默认路径与历史注释有差异，后续建议统一配置说明。
- 项目仍缺少系统化单元测试和接口测试。
