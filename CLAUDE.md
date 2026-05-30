# astock-analyzer

A股市场信息分析系统。当前项目已从单一命令行流水线，扩展为 `FastAPI + DuckDB + Vite` 的 Web 化架构，同时保留原有 CLI 分析链路与部分兼容模块。

## 当前状态

### 主架构（最新）

```
app/                         # Web 后端主目录
├── main.py                  # FastAPI 入口，注册 API / CORS / 启动初始化
├── config.py                # .env 加载与路径、Token、API Key 配置
├── database.py              # SQLAlchemy + DuckDB 连接与 Session 管理
├── models.py                # 核心数据表模型
├── schemas.py               # API 请求/响应 schema
├── sync_tasks.py            # 异步同步任务（K线 / 板块 / 知识星球 / 全量）
└── services/                # 业务服务层
    ├── market_service.py    # A股行情同步、股票列表、个股详情
    ├── zsxq_service.py      # 知识星球登录、分组配置、话题同步
    ├── analysis_service.py  # 板块映射、异动分析
    └── common.py            # 通用工具函数

frontend/                    # Vite 前端
├── index.html               # 单页入口
├── package.json             # 前端脚本
├── vite.config.js           # Vite 配置（含 /api、/ws 代理）
└── src/
    ├── app.js               # 路由入口（#/ 知识星球当日流，#/stocks 股票看板，#/data 数据管理）
    ├── research-feed.js     # 知识星球按日 + 板块/个股分类
    ├── stocks.js            # 股票看板页
    ├── data-sources.js      # 数据管理页
    ├── shared.js            # API 与公共 UI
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

## 最新改动总结

相对旧版 `CLAUDE.md`，当前项目已经发生以下核心变化：

1. 新增 `app/` 后端，提供基于 FastAPI 的 Web API，不再只依赖 CLI 输出。
2. 新增 `frontend/` 前端，支持浏览器查看股票列表、板块筛选、交易日切换和个股详情展开。
3. 数据存储从“仅依赖外部 SQLite 读取”升级为“DuckDB 主库 + 兼容旧 SQLite 导入”。
4. 知识星球接入从固定读取本地 SQLite，升级为优先走官方 API 拉取，失败时再回退旧库导入。
5. 新增知识星球登录辅助流程：生成二维码、手动粘贴 `zsxq_access_token`、保存到系统配置。
6. 分组配置从硬编码目标星球，升级为数据库持久化管理 `zsxq_groups`。
7. 新增分析结果持久化表，前后端可直接查询历史分析、板块映射和个股详情。
8. `requirements.txt` 已新增 `fastapi`、`uvicorn`、`sqlalchemy`、`duckdb`、`duckdb-engine`、`pydantic`、`qrcode` 等 Web 化依赖。
9. A 股行情与东方财富行业/概念板块数据默认通过 **AKShare** 拉取，无需 Tushare Token；板块增量 TTL 由 `ASTOCK_AKSHARE_SECTOR_TTL_HOURS`（及兼容项 `ASTOCK_TUSHARE_SECTOR_TTL_HOURS`）控制。

## 后端架构

### API 入口

`app/main.py` 暴露以下几类接口：

- 健康检查：`GET /api/health`
- 仪表盘：`GET /api/dashboard`
- 知识星球状态与登录：`/api/zsxq/status`、`/api/zsxq/token`、`/api/zsxq/login/qrcode`
- 知识星球分组配置：`/api/zsxq/groups`、`/api/zsxq/groups/refresh`
- 数据同步（异步，WebSocket 进度）：
  - `GET /api/data/sources`：三类数据源统计与任务状态
  - `POST /api/sync/market`：当日 K 线（股票列表 + 行情快照）
  - `POST /api/sync/sectors`：板块数据（东财成分 + 投研话题映射）
  - `POST /api/sync/zsxq`：知识星球话题
  - `POST /api/sync/all`：以上三步串联
  - `GET /api/sync/current?sync_type=market|sectors|zsxq|all`：查询进行中任务
  - `POST /api/sync/analysis`：板块映射 + LLM 异动分析（独立分析链路）
- 展示查询：`/api/trade-dates`、`/api/sectors`、`/api/stocks`、`/api/stocks/{code}`
- 知识星球当日流：`GET /api/research/daily-meta`、`GET /api/research/daily-posts`（按上海时区日历日与板块/个股归类）；热门个股检索：`GET /api/stocks/search?q=`

### 服务职责

- `MarketService`
  - 同步股票主数据
  - 通过 AKShare **优先新浪财经**、失败回退东财，同步涨幅榜快照到 `market_bars`
  - 提供交易日列表、股票排行、个股详情
- `ZsxqService`
  - 管理 token 状态
  - 生成知识星球登录二维码
  - 拉取星球列表并保存分组配置
  - 同步话题到 `research_items`
  - 无 token 或 API 失败时，从旧 SQLite 回补
- `AnalysisService`
  - 初始化板块目录
  - 通过 AKShare **优先新浪财经**、失败回退东财，同步行业/概念板块成分到 `stock_sector_map`
  - 根据近期投研内容重建股票-板块映射（话题分类器）
  - 结合行情、投研、LLM 输出异动分析
  - 持久化到 `stock_analysis`

## 数据模型

当前 DuckDB 中的核心表：

- `sync_settings`：系统配置与 token 状态
- `zsxq_groups`：知识星球分组、启用状态、权重、最近同步时间
- `stock_profiles`：股票基础资料
- `sectors`：板块目录
- `stock_sector_map`：股票与板块映射
- `market_bars`：行情快照 / K 线基础数据
- `research_items`：知识星球投研资讯
- `stock_analysis`：异动分析结果
- `auth_sessions`：扫码登录会话

## 数据流

### Web 主流程

```
AKShare（新浪优先）行情快照 / 股票列表 ──→ market_bars / stock_profiles
AKShare（新浪优先）行业·概念板块成分 ──→ stock_sector_map（source 为 akshare_*）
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

## 运行方式

### 安装依赖

```bash
pip install -r requirements.txt
cd frontend && npm install
```

### 启动后端

```bash
uvicorn app.main:app --reload
```

默认地址：`http://127.0.0.1:8000`

### 启动前端

```bash
cd frontend
npm run dev
```

### 离线同步

```bash
# 全量（含 LLM 异动分析）
python scripts/sync_all.py --days 7 --top-n 50
python scripts/sync_all.py --days 14 --top-n 100 --no-llm

# 独立流程
python scripts/sync_all.py --only market --top-n 200
python scripts/sync_all.py --only sectors --days 14 --akshare-full
python scripts/sync_all.py --only zsxq --days 7
```

### 保留的旧版 CLI

```bash
python main.py --llm
python main.py -n 20 -d 14 --llm --push
python main.py --no-llm
```

## 前端功能

- **知识星球当日流**（`#/`，`frontend/src/research-feed.js`）
  - 默认首页：选择日期（默认服务端上海时区「今天」）、板块/个股两级 tab、帖子按发布时间倒序
  - 本地「热门」置顶与默认分类：优先热门中有帖子的分类里 `last_published_at` 最新者
- **股票看板**（`#/stocks`，`frontend/src/stocks.js`）
  - 仪表盘统计展示
  - 全量同步快捷入口（`/api/sync/all`）
  - 板块筛选、交易日切换、股票列表与行内异动解读
  - 知识星球 token 缺失时展示登录引导
- **数据管理**（`#/data`，`frontend/src/data-sources.js`）
  - 三类数据源独立展示统计
  - 分别手动触发 K 线 / 板块 / 知识星球同步
  - 各流程独立进度条，可并行执行

## 配置

环境变量从项目根目录 `.env` 读取，关键项如下：

- `ASTOCK_DATA_DIR`：数据目录，默认 `data/`
- `ASTOCK_DUCKDB_PATH`：DuckDB 文件路径，默认 `data/astock.duckdb`
- `LEGACY_ZSXQ_DB_PATH`：旧知识星球 SQLite 路径，默认 `data/quantaly`
- `ZSXQ_LOGIN_URL`：知识星球登录页，默认 `https://wx.zsxq.com/`
- `ZSXQ_TOKEN`：知识星球 access token
- `ASTOCK_AKSHARE_SECTOR_TTL_HOURS`：AKShare 板块成分缓存时间（小时），默认 24
- `ASTOCK_TUSHARE_SECTOR_TTL_HOURS`：兼容旧名，与上一项等价
- `ZHIPU_API_KEY`：智谱 API Key
- `FEISHU_WEBHOOK_URL`：飞书机器人 Webhook

## 数据源

| 数据源 | 当前用途 | 接入方式 |
|--------|----------|----------|
| AKShare | 列表/快照/日线/板块成分：**优先新浪财经**，失败回退东方财富 | `akshare` Python 库（无需 Token） |
| 知识星球 API | 星球列表、话题同步 | `requests` + Cookie Token |
| 旧 SQLite | 知识星球回补导入 | `storage/database.py` / `sqlite3` |
| 智谱AI | 个股异动解读 | `interpreters/llm_interpreter.py` |

## vendor 目录说明

`vendor/zsxq-collector/` 是归档的 Go 版知识星球采集器，当前用途主要有两类：

- 作为旧 SQLite 数据来源的 schema 参考
- 保留原始采集逻辑，便于后续对照或迁移

`storage/database.py` 目前也已从读取 `~/.quantaly/quantaly.db` 调整为默认读取项目内 `data/quantaly.db`，但仍保留对旧 schema 的兼容解析逻辑。

## 技术栈

- Python 3.11+
- FastAPI + SQLAlchemy
- DuckDB + duckdb-engine
- AKShare + pandas
- requests + qrcode
- Vite 原生前端
- 兼容保留 Rich / Markdown / 飞书推送链路

## 现状与待改进

- 旧版 CLI 文档和当前 Web 架构曾长期不一致，本文件已按现状修正。
- `app/` 与旧 `main.py` 流水线并存，后续可考虑收敛为统一入口。
- 目前知识星球登录仍是“扫码打开官网 + 手动粘贴 token”，尚未实现自动回填。
- 旧 SQLite 默认路径与注释历史上有多次变更，后续建议统一配置说明。
- 项目仍缺少系统化单元测试和接口测试。
