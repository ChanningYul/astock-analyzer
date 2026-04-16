# astock-analyzer

**A股异动解读** — 从行情数据、知识星球讨论到 LLM 智能解读的完整流水线。

## 项目结构

```
astock-analyzer/
├── main.py                    # 主入口，完整流水线
├── requirements.txt           # Python 依赖
│
├── fetchers/                  # 数据获取层
│   ├── akshare_fetcher.py     # A股实时行情（AKShare）
│   └── news_fetcher.py        # 个股新闻抓取
│
├── extractors/                # 信息抽取
│   └── stock_extractor.py     # 从文本中提取股票代码
│
├── storage/                   # 数据存储
│   └── database.py           # 读取 quantaly 的 SQLite 数据库
│
├── interpreters/              # LLM 解读层
│   └── llm_interpreter.py    # 调用 LLM 对异动股票生成解读
│
├── display/                   # 终端渲染
│   └── renderer.py
│
├── pushers/                   # 推送层
│   └── feishu_pusher.py       # 飞书 Webhook 推送
│
└── vendor/
    └── zsxq-collector/         # 归档：知识星球数据采集器（原 quantaly 项目）
        ├── main.go
        ├── go.mod / go.sum
        ├── collector/          # API 采集逻辑
        ├── store/              # SQLite 持久化
        └── config/             # 配置管理
```

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

需要 `ZSXQ_TOKEN` 环境变量（知识星球 access token）和 LLM API Key（用于异动解读）。

### 2. 采集知识星球数据（首次运行）

需要先运行 `vendor/zsxq-collector/` 中的 Go 程序采集数据到 SQLite：

```bash
cd vendor/zsxq-collector
go build -o zsxq-collector .

# 列出已加入的星球
ZSXQ_TOKEN=your_token ./zsxq-collector groups

# 采集所有星球的话题
ZSXQ_TOKEN=your_token ./zsxq-collector collect

# 采集评论
ZSXQ_TOKEN=your_token ./zsxq-collector comments

# 查看统计
ZSXQ_TOKEN=your_token ./zsxq-collector stats
```

数据默认保存到 `~/.quantaly/quantaly.db`。

### 3. 运行 A股异动解读

```bash
# 基础使用（涨幅前10 + 最近7天话题 + LLM解读）
python main.py --llm

# 自定义参数
python main.py -n 20 -d 14 --llm --push --push-webhook "https://open.feishu.cn/..."

# 跳过 LLM 解读
python main.py --no-llm
```

## 流水线说明

```
AKShare 行情 ──→ 涨幅榜 Top N
                           │
知识星球 SQLite ──→ 话题扫描 ──→ 股票代码提取
        │                              │
        │  (交叉分析)                   │
        └─────── ← ← ← ← ← ← ← ← ← ← ←
                        │
               热门交叉股票
                        │
                        ├──→ LLM 异动解读
                        ├──→ 相关新闻
                        └──→ 飞书推送
```

## vendor/zsxq-collector（归档说明）

此目录是原 [quantaly](https://github.com/chenhg5/quantaly) 项目的 Go 源码，已归档到此仓库不再维护。

**为什么归档？**
- Python 项目（`astock-analyzer`）通过 `storage/database.py` 直接读取 quantaly 的 SQLite 数据库
- 知识采集功能已由 quantaly 的 Go 程序完成，数据格式稳定
- 合并到本仓库后统一管理，避免两个仓库来回切换

**如需修改知识星球采集逻辑**，请在本目录内修改 Go 代码，重新编译即可：

```bash
cd vendor/zsxq-collector
go build -o zsxq-collector .
```

## 配置

| 环境变量 | 说明 |
|---------|------|
| `ZSXQ_TOKEN` | 知识星球 access token（用于 Go 采集程序） |
| `OPENAI_API_KEY` | OpenAI API Key（用于 LLM 解读） |
| `ANTHROPIC_API_KEY` | Anthropic API Key（可替代 OpenAI） |
| `FEISHU_WEBHOOK_URL` | 飞书机器人 Webhook（用于推送） |

## 技术栈

- **数据采集（归档）**: Go 1.23 + SQLite (WAL mode)
- **行情数据**: [AKShare](https://github.com/akfamily/akshare)
- **LLM**: OpenAI / Anthropic API
- **推送**: 飞书自定义机器人 Webhook
