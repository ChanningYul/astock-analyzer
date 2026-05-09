"""AKShare 行情数据获取模块"""
import time
import json
import logging
import hashlib
from pathlib import Path
from functools import lru_cache
from datetime import datetime

from app.akshare_request_patch import apply_akshare_request_patch

apply_akshare_request_patch()

import akshare as ak
import pandas as pd

logger = logging.getLogger(__name__)


# 本地缓存路径
CACHE_DIR = Path.home() / ".astock-analyzer"
CACHE_DIR.mkdir(exist_ok=True)
STOCK_LIST_CACHE = CACHE_DIR / "stock_list.json"


def _normalize_code(raw_code: str) -> str:
    """统一股票代码格式：去掉 sh/sz 前缀，返回 6 位纯数字"""
    code = raw_code.strip().lower()
    for prefix in ("sh", "sz", "bj", "shsse", "szse", "bjse"):
        if code.startswith(prefix):
            code = code[len(prefix):]
    return code.zfill(6)


def _retry_akshare_call(func, *args, max_retries=3, delay=2, **kwargs):
    """带重试的 AKShare 调用"""
    last_err = None
    for attempt in range(max_retries):
        try:
            return func(*args, **kwargs)
        except Exception as e:
            last_err = e
            if attempt < max_retries - 1:
                time.sleep(delay)
            continue
    raise last_err


def get_stock_list(force_refresh=False) -> pd.DataFrame:
    """获取全市场股票代码→名称映射
    
    Returns:
        DataFrame with columns: code (6位数字), name
    """
    # 检查缓存
    if not force_refresh and STOCK_LIST_CACHE.exists():
        try:
            with open(STOCK_LIST_CACHE, "r", encoding="utf-8") as f:
                data = json.load(f)
            df = pd.DataFrame(data)
            if len(df) > 5000:
                logger.info("Loaded %d stocks from cache", len(df))
                return df
        except Exception:
            pass
    
    logger.info("Fetching stock list from AKShare...")
    df = _retry_akshare_call(ak.stock_info_a_code_name)
    df.columns = ["code", "name"]
    df["code"] = df["code"].apply(_normalize_code)
    df = df.drop_duplicates(subset=["code"])
    
    # 保存缓存
    STOCK_LIST_CACHE.write_text(df.to_json(force_ascii=False, orient="records"), encoding="utf-8")
    logger.info("Saved %d stocks to cache", len(df))
    
    return df


def get_top_gainers(n: int = 10, retry_delay: int = 3) -> pd.DataFrame:
    """获取当日涨幅前N股票
    
    Returns:
        DataFrame with columns:
            code (6位数字), name, price, pct_change, volume, amount
    """
    logger.info("Fetching top %d gainers...", n)
    
    # 获取全市场行情
    df = _retry_akshare_call(ak.stock_zh_a_spot, delay=retry_delay)
    
    # 处理涨跌幅列（可能是字符串带%）
    df["涨跌幅"] = pd.to_numeric(df["涨跌幅"], errors="coerce")
    
    # 过滤掉ST、涨跌停等极端情况，取涨幅最大的N只
    df_sorted = df.dropna(subset=["涨跌幅", "代码"]).nlargest(n, "涨跌幅")
    
    # 统一代码格式
    df_sorted["code"] = df_sorted["代码"].apply(_normalize_code)
    
    # 选择需要的列并重命名
    result = df_sorted[["code", "名称", "最新价", "涨跌幅", "成交量", "成交额"]].copy()
    result.columns = ["code", "name", "price", "pct_change", "volume", "amount"]
    result = result.reset_index(drop=True)
    result.index = result.index + 1  # 排名从1开始
    result.index.name = "rank"
    
    return result


def get_stock_history(code: str, days: int = 30) -> pd.DataFrame:
    """获取单只股票历史K线
    
    Args:
        code: 6位股票代码
        days: 获取最近多少天
    """
    end = datetime.now().strftime("%Y%m%d")
    start = (datetime.now() - pd.Timedelta(days=days)).strftime("%Y%m%d")
    
    df = _retry_akshare_call(
        ak.stock_zh_a_hist,
        symbol=code,
        period="daily",
        start_date=start,
        end_date=end,
        adjust="qfq"
    )
    
    return df


if __name__ == "__main__":
    # 测试
    print("=== 测试 get_stock_list ===")
    stocks = get_stock_list()
    print(f"股票总数: {len(stocks)}")
    print(stocks.head())
    
    print("\n=== 测试 get_top_gainers ===")
    top10 = get_top_gainers(10)
    print(top10)
