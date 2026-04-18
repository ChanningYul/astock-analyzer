# astock-analyzer

A股异动分析工具。从数据采集、交叉分析、AI解读到推送的完整闭环。

## 架构（6层模块化）

```
main.py                      # 主入口，命令行参数解析 + 流水线调度
├── fetchers/                # 数据获取层
│   ├── akshare_fetcher.py   # AKShare获取A股实时行情（涨幅榜、K线）
│   └── news_fetcher.py      # 东方财富财经新闻（全市场 + 个股）
├── extractors/              # 信息抽取层
│   └── stock_extractor.py   # Trie树从文本中识别股票代码/名称
├── storage/                 # 数据存储层
│   └── database.py          # 读取知识星球SQLite（~/.quantaly/quantaly.db）
├── interpreters/            # AI解读层
│   └── llm_interpreter.py   # 智谱GLM-4-Flash生成异动分析
├── display/                 # 渲染输出层
│   └── renderer.py          # Rich终端美化 + Markdown报告生成
├── pushers/                 # 推送层
│   └── feishu_pusher.py     # 飞书自定义机器人Webhook推送
└── sectors/                 # 板块分类模块
    └── classifier.py        # 13个行业板块，预编译正则匹配
```

## 数据流

```
AKShare行情 ──→ 涨幅榜TopN
知识星球SQLite ──→ 话题扫描 ──→ 股票代码提取（Trie树）
                          ↓ 交叉分析 ↓
                    热门交叉股票
                    ┌─────┼─────┐
                LLM解读  板块分类  新闻聚合
                    └─────┼─────┘
                   Markdown报告
                    ┌─────┴─────┐
                 终端输出    飞书推送
```

## 运行方式

```bash
# 基础运行（涨幅前10 + 最近7天话题 + LLM解读）
python main.py --llm

# 自定义参数
python main.py -n 20 -d 14 --llm --push

# 不使用LLM解读
python main.py --no-llm
```

### 命令行参数

- `-n, --top`: 涨幅榜前N只（默认10）
- `-d, --days`: 扫描话题天数（默认7）
- `--llm / --no-llm`: 启用/禁用LLM解读（默认启用）
- `--push`: 推送结果到飞书
- `--push-webhook`: 飞书webhook URL
- `--output-dir`: 报告输出目录
- `--no-save`: 不保存Markdown文件

## 数据源

| 数据源 | 用途 | 接口 |
|--------|------|------|
| AKShare | A股实时行情、历史K线 | akshare库 |
| 知识星球 | 社区讨论话题 | SQLite（~/.quantaly/quantaly.db） |
| 东方财富 | 财经新闻 | AKShare封装 |
| 智谱AI | 异动解读分析 | GLM-4-Flash API |

### 知识星球权重

- 28855458518111（调研纪要）→ 权重2
- 51111221541414（黑马调研）→ 权重1

## 板块分类（13个）

算力核心（光模块、PCB、液冷、存储、算力芯片、算力租赁）、能源金属、小金属、商业航天、化工、绿电（光伏、风电）、算电协同、电力设备、人形机器人

## 技术栈

- Python 3.11+，依赖：akshare、pandas、rich、requests
- SQLite（WAL模式）存储知识星球数据
- Trie树优化股票名称匹配（O(n)复杂度）
- 句子级精确匹配 + 日期过滤避免误识别

## 配置

环境变量在 `.env` 文件中：
- `ZHIPU_API_KEY` - 智谱AI API密钥
- `FEISHU_WEBHOOK_URL` - 飞书Webhook地址（可选）

## 已知待改进

- 星球ID/权重硬编码在 `storage/database.py`，建议移到配置文件
- 缺少单元测试
- print/logger混用，建议统一logging
