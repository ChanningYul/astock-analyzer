"""东方财富直连 API：个股资金流向（日级/分钟级）+ 行业板块排名。零鉴权。"""
from __future__ import annotations

import logging
from datetime import date

import pandas as pd

from fetchers._common import create_eastmoney_session, normalize_code, safe_float

logger = logging.getLogger(__name__)

_session = create_eastmoney_session()

# 个股日级资金流向
_FUND_FLOW_DAY_URL = "https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get"
# 个股分钟级资金流向
_FUND_FLOW_MIN_URL = "https://push2.eastmoney.com/api/qt/stock/fflow/kline/get"
# 行业板块排名
_INDUSTRY_RANK_URL = "https://push2.eastmoney.com/api/qt/clist/get"


def _em_code(code: str) -> str:
    """东财市场编码: 0.深 1.沪"""
    c = normalize_code(code)
    if c.startswith(("6", "9")):
        return f"1.{c}"
    return f"0.{c}"


def get_individual_fund_flow(code: str, days: int = 5) -> pd.DataFrame:
    """个股日级资金流向（主力/大单/中单/小单净流入）。

    返回 DataFrame: trade_date, main_net, large_net, medium_net, small_net
    """
    sec_id = _em_code(code)
    params = {
        "secid": sec_id,
        "fields1": "f1,f2,f3,f7",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65",
        "klt": "101",  # 日K
        "lmt": str(days),
        "ut": "b3110a39b2c54e6faa24cb8e4a0abfa3",
    }
    try:
        resp = _session.get(_FUND_FLOW_DAY_URL, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except Exception:
        logger.warning("东财日级资金流请求失败: %s", code, exc_info=True)
        return pd.DataFrame()

    klines = data.get("data", {}).get("klines", [])
    if not klines:
        return pd.DataFrame()

    rows = []
    for line in klines:
        parts = line.split(",")
        if len(parts) < 7:
            continue
        rows.append({
            "stock_code": normalize_code(code),
            "trade_date": parts[0],
            "main_net": safe_float(parts[1]),       # 主力净流入
            "small_net": safe_float(parts[2]),       # 小单净流入
            "medium_net": safe_float(parts[3]),      # 中单净流入
            "large_net": safe_float(parts[4]),       # 大单净流入
            "super_large_net": safe_float(parts[5]), # 超大单净流入
        })

    logger.info("东财资金流: %s 获取 %d 天数据", code, len(rows))
    return pd.DataFrame(rows)


def get_individual_fund_flow_minute(code: str) -> pd.DataFrame:
    """个股分钟级资金流向。

    返回 DataFrame: time, main_net, large_net, medium_net, small_net
    """
    sec_id = _em_code(code)
    params = {
        "secid": sec_id,
        "fields1": "f1,f2,f3,f7",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65",
        "klt": "1",  # 1分钟
        "lmt": "240",
        "ut": "b3110a39b2c54e6faa24cb8e4a0abfa3",
    }
    try:
        resp = _session.get(_FUND_FLOW_MIN_URL, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except Exception:
        logger.warning("东财分钟资金流请求失败: %s", code, exc_info=True)
        return pd.DataFrame()

    klines = data.get("data", {}).get("klines", [])
    if not klines:
        return pd.DataFrame()

    rows = []
    for line in klines:
        parts = line.split(",")
        if len(parts) < 7:
            continue
        rows.append({
            "stock_code": normalize_code(code),
            "time": parts[0],
            "main_net": safe_float(parts[1]),
            "small_net": safe_float(parts[2]),
            "medium_net": safe_float(parts[3]),
            "large_net": safe_float(parts[4]),
            "super_large_net": safe_float(parts[5]),
        })

    return pd.DataFrame(rows)


def get_industry_ranking() -> pd.DataFrame:
    """东财行业板块涨跌排名。

    返回 DataFrame: name, pct_change, rise_count, fall_count, main_net, lead_stock
    """
    params = {
        "pn": "1",
        "pz": "100",
        "po": "1",
        "np": "1",
        "ut": "bd1d9ddb04089700cf9c27f6f7426281",
        "fltt": "2",
        "invt": "2",
        "fid": "f3",
        "fs": "m:90+t:2+f:!50",
        "fields": "f2,f3,f4,f8,f12,f14,f104,f105,f128,f136,f140",
    }
    try:
        resp = _session.get(_INDUSTRY_RANK_URL, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except Exception:
        logger.warning("东财行业排名请求失败", exc_info=True)
        return pd.DataFrame()

    items = data.get("data", {}).get("diff", [])
    if not items:
        return pd.DataFrame()

    rows = []
    for item in items:
        rows.append({
            "name": item.get("f14", ""),
            "code": item.get("f12", ""),
            "pct_change": safe_float(item.get("f3")),
            "rise_count": item.get("f104", 0),
            "fall_count": item.get("f105", 0),
            "main_net": safe_float(item.get("f62")),  # 主力净流入
            "lead_stock": item.get("f128", ""),        # 领涨股
            "lead_pct": safe_float(item.get("f140")),  # 领涨股涨幅
        })

    logger.info("东财行业排名: 获取 %d 个行业", len(rows))
    return pd.DataFrame(rows)


if __name__ == "__main__":
    print("=== 个股日级资金流 ===")
    df = get_individual_fund_flow("600519", days=5)
    print(df)

    print("\n=== 行业板块排名 ===")
    ind = get_industry_ranking()
    print(ind.head(10).to_string())
