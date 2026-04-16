"""控制台渲染模块 - Markdown 内容生成 + Rich 终端输出"""
from datetime import datetime
from pathlib import Path

from rich.console import Console
from rich.markdown import Markdown
from rich.table import Table as RichTable
from rich.panel import Panel
from rich.text import Text

# ANSI 颜色（降级/备用）
RED = "\033[91m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
CYAN = "\033[96m"
BOLD = "\033[1m"
DIM = "\033[2m"
RESET = "\033[0m"

_console = Console(soft_wrap=False)

# ─────────────────────────────────────────────────────────────────────────────
# Markdown 报告构建器
# ─────────────────────────────────────────────────────────────────────────────

class MarkdownReport:
    """统一收集所有报告内容，最后一次性生成 Markdown 文本"""

    def __init__(self):
        self._lines: list[str] = []

    def heading(self, text: str, level: int = 1):
        self._lines.append(f"{'#' * level} {text}")

    def subheading(self, text: str):
        self._lines.append(f"\n## {text}\n")

    def bold(self, text: str):
        self._lines.append(f"**{text}**")

    def text(self, text: str):
        self._lines.append(text)

    def empty(self):
        self._lines.append("")

    def divider(self, char: str = "─", width: int = 72):
        self._lines.append(char * width)

    def bullet(self, text: str, indent: int = 0):
        self._lines.append(f"{'  ' * indent}- {text}")

    def table_header(self, cols: list[str]):
        self._lines.append("| " + " | ".join(cols) + " |")
        self._lines.append("| " + " | ".join(["---"] * len(cols)) + " |")

    def table_row(self, cells: list[str]):
        self._lines.append("| " + " | ".join(str(c) for c in cells) + " |")

    def code(self, text: str, lang: str = ""):
        self._lines.append(f"```{lang}" if lang else "```")
        self._lines.append(text)
        self._lines.append("```")

    def link(self, text: str, url: str):
        self._lines.append(f"[{text}]({url})")

    def build(self) -> str:
        return "\n".join(self._lines).strip() + "\n"


# ─────────────────────────────────────────────────────────────────────────────
# 终端渲染（使用 rich）
# ─────────────────────────────────────────────────────────────────────────────

def _console_print(md_text: str):
    """在终端渲染 Markdown"""
    _console.print(Markdown(md_text))


def _console_panel(content: str, title: str = "", style: str = "cyan"):
    """打印一个 Panel（用于 info / error 等简短消息）"""
    from rich.panel import Panel
    _console.print(Panel(content, title=title, style=style, expand=False))


# ─────────────────────────────────────────────────────────────────────────────
# 工具函数
# ─────────────────────────────────────────────────────────────────────────────

def _fmt_amount(val) -> str:
    try:
        v = float(val)
    except (TypeError, ValueError):
        return str(val)
    if v >= 1e8:
        return f"{v / 1e8:.2f}亿"
    elif v >= 1e4:
        return f"{v / 1e4:.2f}万"
    return f"{v:.2f}"


def _fmt_volume(val) -> str:
    try:
        v = float(val)
    except (TypeError, ValueError):
        return str(val)
    if v >= 1e8:
        return f"{v / 1e8:.2f}亿股"
    elif v >= 1e4:
        return f"{v / 1e4:.2f}万手"
    return f"{v:.0f}手"


# ─────────────────────────────────────────────────────────────────────────────
# 各模块渲染函数（只追加内容到 report，不打印）
# ─────────────────────────────────────────────────────────────────────────────

def render_top_gainers(df, report: MarkdownReport = None) -> MarkdownReport:
    """渲染涨幅榜"""
    if report is None:
        report = MarkdownReport()

    report.heading("📈 A股今日涨幅榜", 2)

    if df is None or df.empty:
        report.text("*（非交易时间或数据获取失败）*")
        return report

    report.table_header(["排名", "代码", "名称", "最新价", "涨跌幅", "成交额"])
    for rank, row in df.iterrows():
        pct = row["pct_change"]
        sign = "+" if pct > 0 else ""
        report.table_row([
            rank,
            row["code"],
            row["name"],
            f"{row['price']:.2f}",
            f"{sign}{pct:.2f}%",
            _fmt_amount(row["amount"]),
        ])
    report.empty()
    return report


def render_topic_analysis(mentions: dict, stock_df=None,
                          report: MarkdownReport = None) -> MarkdownReport:
    """渲染话题中提及的股票分析"""
    if report is None:
        report = MarkdownReport()

    report.heading("💬 话题异动关联分析", 2)

    if not mentions:
        report.text("*（暂无话题提及的股票）*")
        return report

    code_name = {}
    if stock_df is not None:
        for _, row in stock_df.iterrows():
            code_name[row["code"]] = row["name"]

    for topic_id, data in mentions.items():
        topic = data["topic"]
        codes = data["codes"]
        group = topic.get("group_name", "未知星球")
        created = topic.get("created_at", "")
        text_preview = topic.get("text", "")[:150].replace("\n", " ")

        report.bold(f"[{group}]  {created}")
        report.text(f"> {text_preview}...")

        if codes:
            labels = []
            for c in codes:
                name = code_name.get(c, "")
                labels.append(f"{name}(`{c}`)" if name else f"`{c}`")
            report.text(f"▸ 提及股票：{', '.join(labels)}")
        else:
            report.text("▸ 未识别到股票代码")
        report.empty()

    return report


def render_llm_interpretation(code: str, name: str, interpretation: str,
                               report: MarkdownReport = None) -> MarkdownReport:
    """渲染 LLM 解读结果"""
    if report is None:
        report = MarkdownReport()

    label = f"{name}({code})" if name else code
    report.heading(f"🤖 LLM 解读：{label}", 2)
    report.code(interpretation.strip())
    report.empty()
    return report


def render_news(news_list: list[dict],
                report: MarkdownReport = None) -> MarkdownReport:
    """渲染新闻列表"""
    if report is None:
        report = MarkdownReport()

    report.heading("📰 相关新闻", 2)

    if not news_list:
        report.text("*（暂无相关新闻）*")
        return report

    for i, news in enumerate(news_list, 1):
        title = news.get("title", "无标题")
        source = news.get("source", "")
        time_str = news.get("time", "")
        url = news.get("url", "")

        meta = " | ".join(p for p in [source, time_str] if p)
        report.bold(f"{i}. {title}")
        if meta:
            report.text(f"   *{meta}*")
        if url:
            report.link("原文链接", url)
        report.empty()

    return report


def render_sector_analysis(sector_results, report: MarkdownReport = None) -> MarkdownReport:
    """渲染板块分类统计"""
    if report is None:
        report = MarkdownReport()

    report.subheading("🏷️ 板块热度榜")

    if not sector_results:
        report.text("*（暂无板块数据）*")
        return report

    # ── Markdown 表格：板块总览 ──────────────────────────────────
    report.table_header(["板块", "提及次数", "股票数", "核心标的"])
    for r in sector_results:
        emoji = "📊"
        if r.stocks:
            top_stocks = r.stocks[:3]
            labels = []
            for s in top_stocks:
                if s.name:
                    labels.append(f"{s.name}(`{s.code}`)")
                else:
                    labels.append(f"`{s.code}`")
            core = ", ".join(labels)
        else:
            core = "-"
        report.table_row([
            f"{emoji} **{r.name}**",
            f"**{r.total_mentions}**",
            len(r.stocks),
            core,
        ])
    report.empty()

    # ── 各板块详情（按提及次数降序）───────────────────────────
    from sectors.classifier import get_sector_emoji
    for r in sector_results:
        emoji = get_sector_emoji(r.name)
        report.bold(f"**{emoji} {r.name}**（共 {r.total_mentions} 次提及 / {len(r.stocks)} 只股票）")

        if r.stocks:
            report.table_header(["股票", "代码", "提及次数", "触发关键词"])
            for s in r.stocks[:10]:  # 最多显示10只
                label = s.name if s.name else s.code
                keywords = "、".join(s.mentions[:5])
                report.table_row([
                    label,
                    f"`{s.code}`",
                    s.weight,
                    keywords,
                ])
        else:
            report.text("  无识别到具体股票")
        report.empty()

    return report


def render_summary(gainers_count: int, hot_codes: list, topic_count: int,
                   report: MarkdownReport = None) -> MarkdownReport:
    """渲染总结"""
    if report is None:
        report = MarkdownReport()

    report.heading("📊 今日异动总结", 2)
    report.bold("统计概览")
    report.bullet(f"涨幅榜股票数：**{gainers_count}**")
    report.bullet(f"话题扫描数量：**{topic_count}**")

    if hot_codes:
        report.bold("\n🔥 热门交叉股票（涨幅榜中被话题提及）")
        report.text("  " + "、".join(f"`{c}`" for c in hot_codes[:10]))
    else:
        report.text("\n*暂无热门交叉股票*")

    report.empty()
    report.divider()
    report.text(f"生成时间：`{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`")
    return report


def render_error(msg: str):
    _console_panel(msg, title="❌ 错误", style="red")


def render_info(msg: str):
    _console_panel(msg, title="ℹ️", style="dim")


# ─────────────────────────────────────────────────────────────────────────────
# 终端打印（主入口统一调用一次，打印完整报告）
# ─────────────────────────────────────────────────────────────────────────────

def print_report(report: MarkdownReport):
    """将完整 Markdown 报告打印到终端"""
    _console_print(report.build())


# ─────────────────────────────────────────────────────────────────────────────
# 报告持久化
# ─────────────────────────────────────────────────────────────────────────────

def save_report(md_content: str, output_dir: Path = None):
    """将 Markdown 报告保存到本地文件系统

    Args:
        md_content: Markdown 文本
        output_dir: 输出目录，默认 ~/.astock-analyzer/output/
    """
    if output_dir is None:
        output_dir = Path.home() / ".astock-analyzer" / "output"

    output_dir.mkdir(parents=True, exist_ok=True)

    filename = datetime.now().strftime("%Y%m%d_%H%M%S") + ".md"
    filepath = output_dir / filename

    filepath.write_text(md_content, encoding="utf-8")
    _console_panel(
        f"报告已保存至\n`{filepath}`",
        title="💾 已保存",
        style="green",
    )
