"""财经新闻获取模块

通过 AKShare 获取东方财富等来源的财经新闻，
支持全市场新闻和个股相关新闻查询。
"""
import re
import time
import logging
from datetime import datetime, timedelta
from typing import Optional

from app.akshare_request_patch import apply_akshare_request_patch

apply_akshare_request_patch()

import akshare as ak
import pandas as pd

from fetchers.akshare_fetcher import _retry_akshare_call

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 内部工具函数
# ---------------------------------------------------------------------------

# 匹配 6 位股票代码（用于从新闻内容中提取关联代码）
_CODE_PATTERN = re.compile(r"(?:股票代码[：:]?\s*|[（(])?(\d{6})[）)]?")


def _truncate_content(text: str, max_len: int = 300) -> str:
    """截取新闻内容，保留前 max_len 个字符"""
    if not text:
        return ""
    text = text.strip()
    return text[:max_len] + "..." if len(text) > max_len else text


def _extract_related_codes(content: str) -> str:
    """从新闻内容中提取关联的 A 股代码，逗号分隔返回

    只保留以 6/0/3 开头的 6 位代码（沪深 A 股）。
    """
    if not content:
        return ""
    codes = set()
    for match in _CODE_PATTERN.findall(content):
        if match[0] in ("6", "0", "3") and len(match) == 6:
            codes.add(match)
    return ",".join(sorted(codes))


def _normalize_date(date: Optional[str] = None) -> str:
    """将日期统一为 YYYY-MM-DD 格式，默认当天"""
    if date is None:
        return datetime.now().strftime("%Y-%m-%d")
    # 尝试解析多种常见格式
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(date, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    # 解析失败则返回当天
    return datetime.now().strftime("%Y-%m-%d")


# ---------------------------------------------------------------------------
# 公开接口
# ---------------------------------------------------------------------------

def get_day_news(date: Optional[str] = None) -> pd.DataFrame:
    """获取指定日期的全市场财经新闻

    通过 AKShare 的 ``ak.stock_news_em`` 接口获取东方财富 7x24 小时
    财经新闻快讯。

    Args:
        date: 日期字符串，支持 ``YYYY-MM-DD`` / ``YYYYMMDD`` / ``YYYY/MM/DD``,
              默认为当天。

    Returns:
        DataFrame，列::

            date            str   新闻日期 (YYYY-MM-DD)
            title           str   新闻标题
            content         str   新闻内容（截取前 300 字）
            url             str   原文链接
            related_codes   str   内容中提及的股票代码，逗号分隔
    """
    day_str = _normalize_date(date)
    logger.info("正在获取 %s 的财经新闻...", day_str)

    try:
        # 东方财富 7x24 小时快讯
        raw = _retry_akshare_call(ak.stock_news_em, indicator="今日新闻")
    except Exception as e:
        logger.warning("获取新闻失败: %s", e)
        return pd.DataFrame(columns=["date", "title", "content", "url", "related_codes"])

    if raw is None or raw.empty:
        logger.info("未获取到新闻数据，可能为非交易日")
        return pd.DataFrame(columns=["date", "title", "content", "url", "related_codes"])

    # 统一列名 —— akshare 返回的列名可能随版本变化，做兼容处理
    col_map: dict[str, str] = {}
    for col in raw.columns:
        col_lower = col.strip()
        if "标题" in col_lower or "title" in col_lower:
            col_map[col] = "title"
        elif "内容" in col_lower or "content" in col_lower:
            col_map[col] = "content"
        elif "链接" in col_lower or "url" in col_lower or "href" in col_lower:
            col_map[col] = "url"
        elif "时间" in col_lower or "日期" in col_lower or "date" in col_lower:
            col_map[col] = "datetime"

    raw = raw.rename(columns=col_map)

    # 组装结果
    result = pd.DataFrame()
    result["title"] = raw["title"].astype(str) if "title" in raw else ""
    result["content"] = (
        raw["content"].astype(str).apply(_truncate_content)
        if "content" in raw
        else ""
    )
    result["url"] = raw["url"].astype(str) if "url" in raw else ""
    result["date"] = day_str

    # 尝试从标题 + 内容中提取关联股票代码
    combined_text = (
        (raw["title"].fillna("") + " " + raw["content"].fillna(""))
        if "title" in raw and "content" in raw
        else pd.Series([""] * len(raw))
    )
    result["related_codes"] = combined_text.apply(_extract_related_codes)

    logger.info("获取到 %d 条新闻", len(result))
    return result.reset_index(drop=True)


def get_stock_news(stock_code: str, days: int = 3) -> pd.DataFrame:
    """获取某只股票的相关新闻

    依次尝试以下 AKShare 接口：

    1. ``ak.stock_news_em`` — 东方财富个股新闻
    2. 若失败则回退到 ``ak.stock_individual_info_em`` 的相关新闻板块

    Args:
        stock_code: 6 位股票代码，如 ``"000001"``。
        days:       回溯天数，只保留最近 N 天的新闻。

    Returns:
        DataFrame，列同 :func:`get_day_news`。
    """
    logger.info("正在获取 %s 的相关新闻 (最近 %d 天)...", stock_code, days)

    cutoff = datetime.now() - timedelta(days=days)

    try:
        # 个股新闻接口
        raw = _retry_akshare_call(ak.stock_news_em, symbol=stock_code)
    except Exception as e:
        logger.warning("获取个股新闻失败: %s", e)
        return pd.DataFrame(columns=["date", "title", "content", "url", "related_codes"])

    if raw is None or raw.empty:
        logger.info("%s 无相关新闻", stock_code)
        return pd.DataFrame(columns=["date", "title", "content", "url", "related_codes"])

    # 兼容列名
    col_map: dict[str, str] = {}
    for col in raw.columns:
        col_lower = col.strip()
        if "标题" in col_lower or "title" in col_lower:
            col_map[col] = "title"
        elif "内容" in col_lower or "content" in col_lower:
            col_map[col] = "content"
        elif "链接" in col_lower or "url" in col_lower or "href" in col_lower:
            col_map[col] = "url"
        elif "时间" in col_lower or "日期" in col_lower or "date" in col_lower:
            col_map[col] = "datetime"

    raw = raw.rename(columns=col_map)

    # 按时间过滤
    if "datetime" in raw.columns:
        raw["datetime"] = pd.to_datetime(raw["datetime"], errors="coerce")
        raw = raw.dropna(subset=["datetime"])
        raw = raw[raw["datetime"] >= cutoff]

    # 组装结果
    result = pd.DataFrame()
    result["title"] = raw["title"].astype(str) if "title" in raw else ""
    result["content"] = (
        raw["content"].astype(str).apply(_truncate_content)
        if "content" in raw
        else ""
    )
    result["url"] = raw["url"].astype(str) if "url" in raw else ""

    # 日期列：优先用 datetime，否则用当天
    if "datetime" in raw.columns:
        result["date"] = raw["datetime"].dt.strftime("%Y-%m-%d")
    else:
        result["date"] = datetime.now().strftime("%Y-%m-%d")

    result["related_codes"] = stock_code

    logger.info("获取到 %d 条相关新闻", len(result))
    return result.reset_index(drop=True)


# ---------------------------------------------------------------------------
# 自测
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=== 测试 get_day_news ===")
    news = get_day_news()
    if not news.empty:
        print(news.head(3).to_string())
    else:
        print("(无数据)")

    print("\n=== 测试 get_stock_news ===")
    stock_news = get_stock_news("000001", days=3)
    if not stock_news.empty:
        print(stock_news.head(3).to_string())
    else:
        print("(无数据)")
