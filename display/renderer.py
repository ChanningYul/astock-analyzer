"""控制台渲染模块 - 格式化输出异动解读结果"""
from datetime import datetime

# ANSI 颜色
RED = "\033[91m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
CYAN = "\033[96m"
BOLD = "\033[1m"
DIM = "\033[2m"
RESET = "\033[0m"

DIVIDER = "─" * 72
THICK_DIVIDER = "━" * 72


def _pct_color(val: float) -> str:
    if val > 0:
        return RED
    elif val < 0:
        return GREEN
    return RESET


def _fmt_amount(val) -> str:
    """格式化成交额：亿 / 万"""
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
    """格式化成交量"""
    try:
        v = float(val)
    except (TypeError, ValueError):
        return str(val)
    if v >= 1e8:
        return f"{v / 1e8:.2f}亿股"
    elif v >= 1e4:
        return f"{v / 1e4:.2f}万手"
    return f"{v:.0f}手"


def render_top_gainers(df) -> None:
    """渲染涨幅榜"""
    print()
    print(f"{BOLD}{CYAN}  📈  A股今日涨幅榜 TOP {len(df)}{RESET}")
    print(f"{DIM}{DIVIDER}{RESET}")
    header = f"  {'排名':>4}  {'代码':<8}  {'名称':<10}  {'最新价':>8}  {'涨跌幅':>8}  {'成交额':>10}"
    print(f"{BOLD}{header}{RESET}")
    print(f"{DIM}{DIVIDER}{RESET}")

    for rank, row in df.iterrows():
        pct = row["pct_change"]
        color = _pct_color(pct)
        sign = "+" if pct > 0 else ""
        line = (
            f"  {rank:>4}  {row['code']:<8}  {row['name']:<10}"
            f"  {row['price']:>8.2f}  "
            f"{color}{sign}{pct:>7.2f}%{RESET}  "
            f"{_fmt_amount(row['amount']):>10}"
        )
        print(line)

    print(f"{DIM}{DIVIDER}{RESET}")


def render_topic_analysis(mentions: dict, stock_df=None) -> None:
    """渲染话题中提及的股票分析

    Args:
        mentions: dict of {topic_id: {"topic": topic_dict, "codes": [codes]}}
        stock_df: stock list DataFrame for name lookup
    """
    if not mentions:
        print(f"\n{DIM}  暂无话题提及的股票{RESET}")
        return

    # Build code->name map
    code_name = {}
    if stock_df is not None:
        for _, row in stock_df.iterrows():
            code_name[row["code"]] = row["name"]

    print()
    print(f"{BOLD}{CYAN}  💬  话题异动关联分析{RESET}")
    print(f"{DIM}{THICK_DIVIDER}{RESET}")

    for topic_id, data in mentions.items():
        topic = data["topic"]
        codes = data["codes"]
        print(f"\n{BOLD}  [{topic.get('group_name', '未知星球')}]{RESET}  "
              f"{DIM}{topic.get('created_at', '')}{RESET}")
        text_preview = topic.get("text", "")[:120].replace("\n", " ")
        print(f"  {text_preview}...")

        if codes:
            code_strs = []
            for c in codes:
                name = code_name.get(c, "")
                label = f"{CYAN}{c}{RESET}" if not name else f"{CYAN}{name}({c}){RESET}"
                code_strs.append(label)
            print(f"  {YELLOW}▸ 提及股票:{RESET} {'  '.join(code_strs)}")
        else:
            print(f"  {DIM}▸ 未识别到股票代码{RESET}")

    print(f"\n{DIM}{THICK_DIVIDER}{RESET}")


def render_summary(gainers_count: int, hot_codes: list, topic_count: int) -> None:
    """渲染总结"""
    print()
    print(f"{BOLD}{CYAN}  📊  今日异动总结{RESET}")
    print(f"{DIM}{DIVIDER}{RESET}")
    print(f"  涨幅榜股票数: {gainers_count}")
    print(f"  话题扫描数量: {topic_count}")
    if hot_codes:
        print(f"  {YELLOW}★ 热门提及代码:{RESET} {', '.join(hot_codes[:10])}")
    else:
        print(f"  {DIM}暂无热门提及{RESET}")
    print(f"{DIM}{DIVIDER}{RESET}")
    print(f"{DIM}  生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}{RESET}")
    print()


def render_llm_interpretation(code: str, name: str, interpretation: str) -> None:
    """格式化输出 LLM 解读结果

    Args:
        code: 股票代码
        name: 股票名称
        interpretation: LLM 生成的解读文本
    """
    label = f"{name}({code})" if name else code
    print()
    print(f"{BOLD}{CYAN}  🤖  LLM 解读: {label}{RESET}")
    print(f"{DIM}{DIVIDER}{RESET}")
    for line in interpretation.strip().splitlines():
        print(f"  {line}")
    print(f"{DIM}{DIVIDER}{RESET}")


def render_news(news_list: list[dict]) -> None:
    """格式化输出新闻列表

    Args:
        news_list: list of dict with keys: title, source, time, url (optional)
    """
    if not news_list:
        print(f"\n{DIM}  暂无相关新闻{RESET}")
        return

    print()
    print(f"{BOLD}{CYAN}  📰  相关新闻{RESET}")
    print(f"{DIM}{DIVIDER}{RESET}")
    for i, news in enumerate(news_list, 1):
        title = news.get("title", "无标题")
        source = news.get("source", "")
        time_str = news.get("time", "")
        url = news.get("url", "")

        meta_parts = [p for p in [source, time_str] if p]
        meta = f" ({' | '.join(meta_parts)})" if meta_parts else ""
        print(f"  {YELLOW}{i}.{RESET} {title}{DIM}{meta}{RESET}")
        if url:
            print(f"     {DIM}{url}{RESET}")
    print(f"{DIM}{DIVIDER}{RESET}")


def render_error(msg: str) -> None:
    print(f"\n{RED}  ✗ 错误: {msg}{RESET}\n")


def render_info(msg: str) -> None:
    print(f"{DIM}  → {msg}{RESET}")
