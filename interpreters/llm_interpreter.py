"""LLM 异动解读模块 - 调用 MiniMax API 生成股票异动分析

对涨幅榜中与话题交叉的股票，收集相关帖子内容，
通过 LLM 生成异动原因分析和风险提示。
"""
import os
import json
import logging
from typing import Optional

import pandas as pd
import requests

logger = logging.getLogger(__name__)

# MiniMax API 配置（兼容 Anthropic Messages 协议）
API_URL = "https://api.minimaxi.com/anthropic/v1/messages"
MODEL_NAME = "MiniMax-M2.1-highspeed"
MAX_TOKENS = 500
TIMEOUT_SECONDS = 30


def _build_prompt(
    stock_code: str,
    stock_name: str,
    related_posts: list[dict],
    pct_change: Optional[float],
    price: Optional[float],
) -> str:
    """构建发送给 LLM 的 prompt

    Args:
        stock_code: 6位股票代码
        stock_name: 股票名称
        related_posts: 相关帖子列表，每个元素含 text/created_at 等字段
        pct_change: 涨跌幅（百分比数值）
        price: 最新价

    Returns:
        拼接好的 prompt 字符串
    """
    # 基本信息
    lines = [
        f"请对以下A股异动进行专业解读分析：\n",
        f"股票名称：{stock_name}",
        f"股票代码：{stock_code}",
    ]

    if pct_change is not None:
        sign = "+" if pct_change > 0 else ""
        lines.append(f"当日涨跌幅：{sign}{pct_change:.2f}%")
    if price is not None:
        lines.append(f"最新价格：{price:.2f}元")

    # 相关资讯摘要
    if related_posts:
        lines.append(f"\n相关资讯（共{len(related_posts)}条）：")
        for i, post in enumerate(related_posts[:5], 1):  # 最多取5条，避免prompt过长
            text = post.get("text", "").strip()
            created = post.get("created_at", "")
            source = post.get("group_name", "")
            if text:
                preview = text[:200].replace("\n", " ")
                meta = f"（{source} {created}）" if source else ""
                lines.append(f"  {i}. {preview} {meta}")
    else:
        lines.append("\n相关资讯：暂无相关话题讨论")

    # 输出格式要求
    lines.append(
        "\n请按以下格式输出解读（保持简洁，整体不超过300字）：\n"
        "1. 异动原因：结合资讯和市场情况分析可能的原因\n"
        "2. 风险提示：如有需关注的风险因素"
    )

    return "\n".join(lines)


def _call_llm(prompt: str) -> Optional[str]:
    """调用 MiniMax API（兼容 Anthropic Messages 协议）

    Args:
        prompt: 用户提示词

    Returns:
        LLM 返回的文本，失败时返回 None
    """
    api_key = os.environ.get("MINIMAX_API_KEY", "")
    if not api_key:
        return None

    headers = {
        "Content-Type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }

    payload = {
        "model": MODEL_NAME,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": MAX_TOKENS,
    }

    try:
        resp = requests.post(
            API_URL,
            headers=headers,
            json=payload,
            timeout=TIMEOUT_SECONDS,
        )
        resp.raise_for_status()

        data = resp.json()

        # Anthropic Messages 协议返回格式：{"content": [{"type": "text", "text": "..."}]}
        content_blocks = data.get("content", [])
        if content_blocks:
            # 拼接所有 text 类型的 content block
            return "\n".join(
                block["text"]
                for block in content_blocks
                if block.get("type") == "text"
            ).strip()

        return None

    except requests.exceptions.Timeout:
        logger.warning("LLM API 请求超时 (%ss)", TIMEOUT_SECONDS)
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
    """格式化最终输出文本

    Args:
        stock_code: 股票代码
        stock_name: 股票名称
        related_posts: 相关帖子
        pct_change: 涨跌幅
        llm_analysis: LLM 生成的分析文本（可能为 None）

    Returns:
        格式化后的解读字符串
    """
    # 涨跌幅行
    if pct_change is not None:
        sign = "+" if pct_change > 0 else ""
        change_line = f"涨跌幅：{sign}{pct_change:.2f}%"
    else:
        change_line = "涨跌幅：暂无数据"

    # 相关资讯摘要
    if related_posts:
        summaries = []
        for post in related_posts[:5]:
            text = post.get("text", "").strip()
            if text:
                summaries.append(f"  - {text[:100].replace(chr(10), ' ')}")
        news_section = "\n".join(summaries) if summaries else "  （暂无有效内容）"
    else:
        news_section = "  （暂无相关资讯）"

    # 异动原因（LLM 生成或降级占位）
    if llm_analysis:
        analysis_section = llm_analysis
    else:
        analysis_section = "（需配置API KEY）"

    return (
        f"【{stock_name}({stock_code}) 异动解读】\n"
        f"{change_line}\n"
        f"相关资讯：\n{news_section}\n"
        f"异动原因：{analysis_section}"
    )


def stock_interpret(
    stock_code: str,
    stock_name: str,
    related_posts: list[dict],
    stock_df: Optional[pd.DataFrame] = None,
) -> str:
    """对单只股票生成 LLM 异动解读

    从 stock_df 中查找该股票的行情数据，结合相关帖子内容，
    调用 MiniMax API 生成异动解读文本。

    Args:
        stock_code: 6位股票代码，如 "600519"
        stock_name: 股票名称，如 "贵州茅台"
        related_posts: 与该股票相关的帖子列表，
            每个元素为 dict，含 text, created_at, group_name 等字段
        stock_df: 涨幅榜 DataFrame（需含 code, pct_change, price 列），
            用于获取涨跌幅和价格；为 None 则跳过行情数据

    Returns:
        格式化的异动解读字符串

    Example:
        >>> posts = [{"text": "茅台提价利好", "created_at": "2025-01-01", "group_name": "投资圈"}]
        >>> result = stock_interpret("600519", "贵州茅台", posts, gainers_df)
        >>> print(result)
        【贵州茅台(600519) 异动解读】
        涨跌幅：+5.23%
        相关资讯：
          - 茅台提价利好
        异动原因：...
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
            # 确保数值类型
            try:
                pct_change = float(pct_change) if pd.notna(pct_change) else None
            except (TypeError, ValueError):
                pct_change = None
            try:
                price = float(price) if pd.notna(price) else None
            except (TypeError, ValueError):
                price = None

    # ── 2. 检查 API Key ──
    api_key = os.environ.get("MINIMAX_API_KEY", "")
    if not api_key:
        # 无 API Key，直接返回占位文本
        return _format_output(stock_code, stock_name, related_posts, pct_change, None)

    # ── 3. 构建 prompt 并调用 LLM ──
    prompt = _build_prompt(stock_code, stock_name, related_posts, pct_change, price)
    logger.info("正在解读 %s(%s)...", stock_name, stock_code)
    llm_analysis = _call_llm(prompt)

    # ── 4. 格式化输出 ──
    return _format_output(stock_code, stock_name, related_posts, pct_change, llm_analysis)


# ── 模块自测 ──
if __name__ == "__main__":
    import sys

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )

    # 模拟涨幅榜数据
    mock_gainers = pd.DataFrame({
        "code": ["600519", "300750"],
        "name": ["贵州茅台", "宁德时代"],
        "price": [1856.00, 234.50],
        "pct_change": [5.23, 8.17],
    })

    # 模拟相关帖子
    mock_posts = [
        {
            "text": "贵州茅台发布2024年报，营收同比增长18%，净利润超预期",
            "created_at": "2025-04-15",
            "group_name": "价值投资圈",
        },
        {
            "text": "白酒板块集体拉升，茅台领涨，机构看好消费复苏主线",
            "created_at": "2025-04-15",
            "group_name": "A股实战圈",
        },
    ]

    print("=" * 60)
    print("测试 LLM 异动解读")
    print("=" * 60)

    # 测试：无 API Key 时的降级输出
    result = stock_interpret("600519", "贵州茅台", mock_posts, mock_gainers)
    print(result)

    print("\n" + "=" * 60)

    # 测试：无相关帖子
    result2 = stock_interpret("300750", "宁德时代", [], mock_gainers)
    print(result2)

    print("\n" + "=" * 60)

    # 测试：无 stock_df
    result3 = stock_interpret("000001", "平安银行", mock_posts[:1], None)
    print(result3)
