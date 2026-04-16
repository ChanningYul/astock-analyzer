"""A股异动解读 MVP - 主入口

从 AKShare 获取涨幅榜，从知识星球数据库提取话题，
交叉分析话题中提及的股票与市场异动的关联。
"""
import argparse
import logging
from collections import Counter
from datetime import datetime

from fetchers.akshare_fetcher import get_top_gainers, get_stock_list
from fetchers.news_fetcher import get_stock_news
from extractors.stock_extractor import extract_stock_codes
from storage.database import get_topics, get_posts_by_stock
from interpreters.llm_interpreter import stock_interpret
from pushers.feishu_pusher import FeishuPusher
from display.renderer import (
    render_top_gainers,
    render_topic_analysis,
    render_summary,
    render_llm_interpretation,
    render_news,
    render_error,
    render_info,
    DIM,
    RESET,
    BOLD,
)

logger = logging.getLogger(__name__)


def run(
    n: int = 10,
    days: int = 7,
    use_llm: bool = True,
    push: bool = False,
    push_webhook: str = "",
):
    """主流程"""
    interpretations: dict[str, str] = {}
    all_news: list[dict] = []

    # ── 1. 获取涨幅榜 ──
    render_info("正在获取A股涨幅榜...")
    try:
        gainers_df = get_top_gainers(n=n)
    except Exception as e:
        render_error(f"获取涨幅榜失败: {e}")
        gainers_df = None

    if gainers_df is not None and not gainers_df.empty:
        render_top_gainers(gainers_df)
    else:
        print("\n  (涨幅榜数据为空，可能是非交易时间)")

    # ── 2. 加载股票列表（用于名称匹配）──
    render_info("正在加载股票代码表...")
    try:
        stock_df = get_stock_list()
    except Exception as e:
        render_error(f"加载股票列表失败: {e}")
        stock_df = None

    # ── 3. 从知识星球话题中提取股票代码 ──
    render_info(f"正在扫描最近 {days} 天的知识星球话题...")
    try:
        topics = get_topics(days=days)
    except Exception as e:
        render_error(f"读取话题失败: {e}")
        topics = []

    mentions: dict = {}
    all_mentioned_codes: list = []

    for t in topics:
        text = t.get("text", "")
        if not text:
            continue
        codes = extract_stock_codes(text, stock_df)
        if codes:
            mentions[t["topic_id"]] = {"topic": t, "codes": codes}
            all_mentioned_codes.extend(codes)

    render_topic_analysis(mentions, stock_df)

    # ── 4. 交叉对比：涨幅榜中也在话题里被提及的 ──
    hot_codes = []
    if gainers_df is not None and not gainers_df.empty:
        gainers_codes = set(gainers_df["code"].tolist())
        mentioned_set = set(all_mentioned_codes)
        hot_codes = sorted(gainers_codes & mentioned_set)
        if hot_codes:
            print(f"\n  🔥 涨幅榜中被话题提及的股票: {', '.join(hot_codes)}")
        else:
            print(f"\n  {DIM}(涨幅榜与话题提及暂无交叉){RESET}")

    # ── 5. 话题热度排名 ──
    if all_mentioned_codes:
        counter = Counter(all_mentioned_codes)
        top_mentioned = counter.most_common(10)
        print(f"\n  {BOLD}话题提及热度 TOP 10:{RESET}")
        for code, cnt in top_mentioned:
            name = ""
            if stock_df is not None:
                matches = stock_df[stock_df["code"] == code]["name"]
                if not matches.empty:
                    name = matches.iloc[0]
            label = f"{name}({code})" if name else code
            print(f"    {label:<20}  提及 {cnt} 次")

    # ── 6. LLM 解读（热门交叉股票）──
    target_codes = hot_codes if hot_codes else (
        gainers_df["code"].tolist()[:5] if gainers_df is not None and not gainers_df.empty else []
    )
    if use_llm and target_codes:
        render_info(f"正在进行 LLM 异动解读 ({len(target_codes)} 只)...")
        for code in target_codes:
            name = ""
            if stock_df is not None:
                matches = stock_df[stock_df["code"] == code]["name"]
                if not matches.empty:
                    name = matches.iloc[0]

            # 获取相关帖子作为上下文
            try:
                related_posts = get_posts_by_stock(code, days=days)
            except Exception as e:
                logger.warning("获取 %s 相关帖子失败: %s", code, e)
                related_posts = []

            try:
                result = stock_interpret(code, name, related_posts, gainers_df)
                render_llm_interpretation(code, name, result)
                interpretations[code] = result
            except Exception as e:
                logger.warning("解读 %s(%s) 失败: %s", name, code, e)
                render_error(f"解读 {name}({code}) 失败: {e}")

    # ── 7. 相关新闻获取 ──
    if target_codes:
        render_info("正在获取相关新闻...")
        for code in target_codes[:5]:
            try:
                news_df = get_stock_news(code, days=3)
                if not news_df.empty:
                    for _, row in news_df.head(3).iterrows():
                        all_news.append({
                            "title": row.get("title", ""),
                            "source": "东方财富",
                            "time": row.get("date", ""),
                            "url": row.get("url", ""),
                        })
            except Exception as e:
                logger.warning("获取 %s 新闻失败: %s", code, e)

        render_news(all_news)

    # ── 8. 总结 ──
    render_summary(
        gainers_count=len(gainers_df) if gainers_df is not None else 0,
        hot_codes=hot_codes,
        topic_count=len(topics),
    )

    # ── 9. 飞书推送 ──
    if push and push_webhook:
        _push_report(push_webhook, gainers_df, hot_codes, interpretations, all_news)


def _push_report(
    webhook_url: str,
    gainers_df,
    hot_codes: list[str],
    interpretations: dict[str, str],
    news_list: list[dict],
):
    """将分析报告推送到飞书"""
    pusher = FeishuPusher(webhook_url=webhook_url)

    # 构建报告正文
    lines = []
    if hot_codes:
        lines.append("**热门交叉股票：** " + "、".join(hot_codes[:10]))
    else:
        lines.append("暂无交叉热门股票")

    if interpretations:
        lines.append("\n**LLM 解读：**")
        for code, text in interpretations.items():
            lines.append(f"- {text[:200]}")

    if news_list:
        lines.append("\n**相关新闻：**")
        for news in news_list[:5]:
            lines.append(f"- {news.get('title', '')}")

    content = "\n".join(lines)

    # 异动股票列表
    stock_list = []
    if gainers_df is not None and not gainers_df.empty and hot_codes:
        for _, row in gainers_df.iterrows():
            if row["code"] in hot_codes:
                stock_list.append({
                    "code": row["code"],
                    "name": row["name"],
                    "pct_change": row.get("pct_change", "-"),
                })

    title = f"A股异动日报 {datetime.now().strftime('%Y-%m-%d')}"
    render_info("正在推送到飞书...")
    success = pusher.send_daily_report(title=title, content=content, stock_list=stock_list)
    if success:
        render_info("飞书推送成功")
    else:
        render_info("飞书推送失败")


def main():
    parser = argparse.ArgumentParser(description="A股异动解读 MVP")
    parser.add_argument("-n", "--top", type=int, default=10, help="涨幅榜前N只 (default: 10)")
    parser.add_argument("-d", "--days", type=int, default=7, help="扫描话题天数 (default: 7)")
    parser.add_argument("--llm", action="store_true", default=True,
                        help="调用 LLM 生成解读 (default: True，如无 API key 自动跳过)")
    parser.add_argument("--no-llm", dest="llm", action="store_false",
                        help="禁用 LLM 解读")
    parser.add_argument("--push", action="store_true", default=False,
                        help="推送结果到飞书 (default: False)")
    parser.add_argument("--push-webhook", type=str, default="",
                        help="飞书 webhook URL")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )

    run(n=args.top, days=args.days, use_llm=args.llm, push=args.push,
        push_webhook=args.push_webhook)


if __name__ == "__main__":
    main()
