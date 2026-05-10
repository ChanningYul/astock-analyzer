"""LLM 异动解读模块 - 调用智谱 GLM API 生成股票异动分析

对涨幅榜中与话题交叉的股票，收集相关帖子内容，
通过 LLM 从信息面、资金面、技术面多维度生成异动解读。
"""
import json
import logging
import time
from typing import Optional

import pandas as pd
import requests

from app.config import settings

logger = logging.getLogger(__name__)

# OpenAI 兼容协议
MAX_TOKENS = 1024
TIMEOUT_SECONDS = 120

SYSTEM_PROMPT = """\
你是一位专业的A股市场分析师，擅长从多个维度解读个股异动。你的分析原则：

1. 信息面优先：优先根据知识星球投研内容判断异动原因，信息不可靠时明确标注"未经证实"
2. 多维度分析：从信息面、资金面、技术面三个角度综合判断，信息不足的维度简要说明
3. 板块联动：关注同板块是否集体异动，区分"个股事件驱动"和"板块逻辑驱动"
4. 独立判断：对社区讨论中的观点保持审慎，区分"事实"和"推测"
5. 风险意识：始终提示潜在风险，包括追高风险、信息滞后风险、流动性风险"""


def _build_user_prompt(
    stock_code: str,
    stock_name: str,
    related_posts: list[dict],
    pct_change: Optional[float],
    price: Optional[float],
    sector_name: Optional[str] = None,
    sector_peers: Optional[list[str]] = None,
    top_gainers_context: Optional[str] = None,
) -> str:
    """构建用户提示词"""
    lines = [f"请对以下A股异动进行解读分析："]
    lines.append("")

    # ── 基础行情 ──
    lines.append("## 个股行情")
    lines.append(f"- 股票名称：{stock_name}")
    lines.append(f"- 股票代码：{stock_code}")
    if pct_change is not None:
        sign = "+" if pct_change > 0 else ""
        lines.append(f"- 当日涨跌幅：{sign}{pct_change:.2f}%")
    if price is not None:
        lines.append(f"- 最新价格：{price:.2f}元")

    # ── 板块上下文 ──
    if sector_name:
        lines.append(f"- 所属板块：{sector_name}")
    if sector_peers:
        lines.append(f"- 同板块异动股：{', '.join(sector_peers[:5])}")

    # ── 涨幅榜上下文 ──
    if top_gainers_context:
        lines.append("")
        lines.append("## 涨幅榜概况")
        lines.append(top_gainers_context)

    # ── 相关投研 ──
    lines.append("")
    if related_posts:
        lines.append(f"## 相关投研（共{len(related_posts)}条，来自知识星球）")
        lines.append("（注：以下内容来自知识星球研报/社区讨论，可能包含未经证实的信息，请审慎参考）")
        for i, post in enumerate(related_posts[:5], 1):
            text = post.get("text", "").strip()
            created = post.get("created_at", "")
            source = post.get("group_name", "")
            if text:
                preview = text[:300].replace("\n", " ")
                meta = f"（{source} {created}）" if source else ""
                lines.append(f"{i}. {preview} {meta}")
    else:
        lines.append("## 相关投研")
        lines.append("暂无相关知识星球投研")

    # ── 输出要求 ──
    lines.append("")
    lines.append("## 输出要求")
    lines.append("请按以下结构输出分析（整体400字以内）：")
    lines.append("")
    lines.append("**异动原因分析**")
    lines.append("- 信息面：是否有公告、政策、行业事件等直接催化")
    lines.append("- 资金面：结合涨幅和成交情况判断资金参与程度")
    lines.append("- 技术面：价格所处的关键技术位置")
    lines.append("- 板块联动：同板块表现如何，是个股独立行情还是板块共振")
    lines.append("")
    lines.append("**综合研判**")
    lines.append("一句话概括本次异动的核心驱动因素")
    lines.append("")
    lines.append("**风险提示**")
    lines.append("需关注的主要风险")

    return "\n".join(lines)


def _call_llm(system_prompt: str, user_prompt: str) -> Optional[str]:
    """调用 LLM API（OpenAI 兼容协议）

    Args:
        system_prompt: 系统提示词（角色设定）
        user_prompt:   用户提示词（分析内容）

    Returns:
        LLM 返回的文本，失败时返回 None
    """
    api_key = settings.llm_api_key
    if not api_key:
        return None

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    session = requests.Session()
    session.trust_env = False

    payload = {
        "model": settings.llm_model_name,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "max_tokens": MAX_TOKENS,
        "temperature": 0.3,
    }

    try:
        started_at = time.time()
        logger.info(
            '发起 LLM 请求: model=%s url=%s prompt_chars=%s timeout=%ss',
            settings.llm_model_name,
            settings.llm_api_url,
            len(system_prompt) + len(user_prompt),
            TIMEOUT_SECONDS,
        )
        resp = session.post(
            settings.llm_api_url,
            headers=headers,
            json=payload,
            timeout=TIMEOUT_SECONDS,
        )
        resp.raise_for_status()

        data = resp.json()

        # OpenAI 兼容格式：choices[0].message.content
        choices = data.get("choices", [])
        if choices:
            message = choices[0].get("message", {})
            content = message.get("content", "")
            if content:
                logger.info('LLM 请求完成: model=%s elapsed=%.2fs content_chars=%s', settings.llm_model_name, time.time() - started_at, len(content))
                return content.strip()

        logger.warning("LLM 返回格式异常: %s", str(data)[:200])
        return None

    except requests.exceptions.Timeout:
        logger.warning("LLM API 请求超时 (%ss): model=%s", TIMEOUT_SECONDS, settings.llm_model_name)
        return None
    except requests.exceptions.HTTPError as e:
        logger.warning("LLM API 返回错误: %s %s", e.response.status_code, e.response.text[:200])
        return None
    except (requests.exceptions.RequestException, json.JSONDecodeError, KeyError) as e:
        logger.warning("LLM API 调用异常: %s", e)
        return None


def _format_output(
    stock_code: str,
    stock_name: str,
    related_posts: list[dict],
    pct_change: Optional[float],
    llm_analysis: Optional[str],
) -> str:
    """格式化最终输出文本"""
    if pct_change is not None:
        sign = "+" if pct_change > 0 else ""
        change_line = f"涨跌幅：{sign}{pct_change:.2f}%"
    else:
        change_line = "涨跌幅：暂无数据"

    if related_posts:
        summaries = []
        for post in related_posts[:5]:
            text = post.get("text", "").strip()
            if text:
                summaries.append(f"  - {text[:100].replace(chr(10), ' ')}")
        research_section = "\n".join(summaries) if summaries else "  （暂无有效内容）"
    else:
        research_section = "  （暂无相关投研）"

    if llm_analysis:
        analysis_section = llm_analysis
    else:
        analysis_section = "（需配置API KEY）"

    return (
        f"【{stock_name}({stock_code}) 异动解读】\n"
        f"{change_line}\n"
        f"相关投研：\n{research_section}\n"
        f"{analysis_section}"
    )


def _build_gainers_context(gainers_df: Optional[pd.DataFrame]) -> Optional[str]:
    """从涨幅榜中提取简要上下文"""
    if gainers_df is None or gainers_df.empty:
        return None
    lines = []
    for _, row in gainers_df.head(5).iterrows():
        name = row.get("name", "")
        code = row.get("code", "")
        pct = row.get("pct_change", 0)
        sign = "+" if isinstance(pct, (int, float)) and pct > 0 else ""
        lines.append(f"- {name}({code}) {sign}{pct}%")
    return "\n".join(lines)


def stock_interpret(
    stock_code: str,
    stock_name: str,
    related_posts: list[dict],
    stock_df: Optional[pd.DataFrame] = None,
    sector_name: Optional[str] = None,
    sector_peers: Optional[list[str]] = None,
) -> str:
    """对单只股票生成 LLM 异动解读

    Args:
        stock_code:   6位股票代码
        stock_name:   股票名称
        related_posts: 相关帖子列表
        stock_df:     涨幅榜 DataFrame（需含 code, pct_change, price 列）
        sector_name:  所属板块名称（可选）
        sector_peers: 同板块其他异动股名称列表（可选）

    Returns:
        格式化的异动解读字符串
    """
    # ── 1. 从 stock_df 提取行情数据 ──
    pct_change = None
    price = None

    if stock_df is not None and not stock_df.empty:
        match = stock_df[stock_df["code"] == stock_code]
        if not match.empty:
            row = match.iloc[0]
            pct_change = row.get("pct_change")
            price = row.get("price")
            try:
                pct_change = float(pct_change) if pd.notna(pct_change) else None
            except (TypeError, ValueError):
                pct_change = None
            try:
                price = float(price) if pd.notna(price) else None
            except (TypeError, ValueError):
                price = None

    # ── 2. 检查 API Key ──
    api_key = settings.llm_api_key
    if not api_key:
        return _format_output(stock_code, stock_name, related_posts, pct_change, None)

    # ── 3. 构建上下文并调用 LLM ──
    gainers_context = _build_gainers_context(stock_df)
    user_prompt = _build_user_prompt(
        stock_code=stock_code,
        stock_name=stock_name,
        related_posts=related_posts,
        pct_change=pct_change,
        price=price,
        sector_name=sector_name,
        sector_peers=sector_peers,
        top_gainers_context=gainers_context,
    )
    logger.info("正在解读 %s(%s)...", stock_name, stock_code)
    llm_analysis = _call_llm(SYSTEM_PROMPT, user_prompt)

    # ── 4. 格式化输出 ──
    return _format_output(stock_code, stock_name, related_posts, pct_change, llm_analysis)


# ── 模块自测 ──
if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )

    mock_gainers = pd.DataFrame({
        "code": ["600519", "300750", "002594", "601012", "000858"],
        "name": ["贵州茅台", "宁德时代", "比亚迪", "隆基绿能", "五粮液"],
        "price": [1856.00, 234.50, 298.00, 18.50, 156.30],
        "pct_change": [5.23, 8.17, 6.44, 4.89, 3.21],
    })

    mock_posts = [
        {
            "text": "贵州茅台发布2024年报，营收同比增长18%，净利润超预期。茅台1935系列增速亮眼，直营渠道占比提升至45%。",
            "created_at": "2025-04-15",
            "group_name": "调研纪要",
        },
        {
            "text": "白酒板块集体拉升，茅台领涨，机构看好消费复苏主线。北向资金今日净买入白酒板块超20亿。",
            "created_at": "2025-04-15",
            "group_name": "黑马调研",
        },
    ]

    print("=" * 60)
    print("测试 LLM 异动解读（智谱 GLM-5.1）")
    print("=" * 60)

    # 测试：无 API Key 时的降级输出
    result = stock_interpret("600519", "贵州茅台", mock_posts, mock_gainers, sector_name="白酒", sector_peers=["五粮液"])
    print(result)

    print("\n" + "=" * 60)

    # 测试：无相关帖子
    result2 = stock_interpret("300750", "宁德时代", [], mock_gainers, sector_name="新能源电池")
    print(result2)

    print("\n" + "=" * 60)

    # 测试：无 stock_df
    result3 = stock_interpret("000001", "平安银行", mock_posts[:1], None)
    print(result3)
