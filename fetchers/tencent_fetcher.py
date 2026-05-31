"""腾讯财经行情接口：PE/PB/市值/换手率/涨跌停价。88 字段 GBK 编码，零鉴权。"""
from __future__ import annotations

import logging
from datetime import date

from fetchers._common import fetch_gbk, market_prefix, normalize_code, prefixed_code

logger = logging.getLogger(__name__)

_TENCENT_QUOTE_URL = "https://qt.gtimg.cn/q="

# 关键字段索引（88 字段，~分隔）
# 参考 a-stock-data 的字段映射
_FIELD_MAP = {
    1: "name",           # 股票名称
    3: "code",           # 股票代码
    4: "close_price",    # 收盘价/现价
    5: "yesterday_close", # 昨收
    6: "open_price",     # 开盘价
    7: "volume",         # 成交量（手）
    8: "outer_vol",      # 外盘
    9: "inner_vol",      # 内盘
    10: "bid1_price",    # 买一价
    11: "bid1_vol",      # 买一量
    12: "bid2_price",
    13: "bid2_vol",
    14: "bid3_price",
    15: "bid3_vol",
    16: "bid4_price",
    17: "bid4_vol",
    18: "bid5_price",
    19: "bid5_vol",
    20: "ask1_price",    # 卖一价
    21: "ask1_vol",
    22: "ask2_price",
    23: "ask2_vol",
    24: "ask3_price",
    25: "ask3_vol",
    26: "ask4_price",
    27: "ask4_vol",
    28: "ask5_price",
    29: "ask5_vol",
    30: "last_trade",    # 最近成交
    31: "timestamp",
    32: "avg_price",     # 均价
    33: "high_price",
    34: "low_price",
    38: "pct_change",    # 涨跌幅
    39: "pe_ttm",        # PE(TTM)
    40: "unknown_40",
    41: "turnover",      # 成交额（万）
    42: "turnover_rate", # 换手率%
    43: "amplitude",     # 振幅%
    44: "total_market_cap",  # 总市值（亿）
    45: "float_market_cap",  # 流通市值（亿）
    46: "pb",            # PB
    47: "limit_up_price",    # 涨停价
    48: "limit_down_price",  # 跌停价
}


def get_quote_batch(codes: list[str]) -> dict[str, dict]:
    """批量获取行情：PE/PB/市值/换手率/涨跌停价。

    最多支持约 600 只/次（URL 长度限制）。
    返回 {code: {field: value}} 格式。
    """
    if not codes:
        return {}

    prefixed = [prefixed_code(c) for c in codes]
    url = _TENCENT_QUOTE_URL + ",".join(prefixed)

    try:
        raw = fetch_gbk(url)
    except Exception:
        logger.warning("腾讯财经行情请求失败", exc_info=True)
        return {}

    result: dict[str, dict] = {}
    for block in raw.split(";"):
        block = block.strip()
        if not block or "~" not in block:
            continue
        parts = block.split("~")
        if len(parts) < 50:
            continue

        raw_code = parts[3] if len(parts) > 3 else ""
        if not raw_code:
            continue
        code = normalize_code(raw_code)

        quote: dict = {"code": code}
        for idx, field_name in _FIELD_MAP.items():
            if idx < len(parts):
                quote[field_name] = parts[idx]

        # 数值类型转换
        for key in ("pe_ttm", "pb", "total_market_cap", "float_market_cap",
                     "turnover_rate", "pct_change", "amplitude",
                     "limit_up_price", "limit_down_price",
                     "close_price", "open_price", "high_price", "low_price",
                     "yesterday_close", "volume", "turnover"):
            val = quote.get(key)
            if val is not None and val != "":
                try:
                    quote[key] = float(val)
                except (ValueError, TypeError):
                    quote[key] = None
            else:
                quote[key] = None

        # 重命名字段对齐
        quote["trade_date"] = date.today().isoformat()
        result[code] = quote

    logger.info("腾讯财经: 获取 %d/%d 只行情", len(result), len(codes))
    return result


def get_index_quote(index_code: str) -> dict:
    """获取指数行情。指数代码: sh000001(上证), sz399001(深成指), sz399006(创业板)。"""
    url = _TENCENT_QUOTE_URL + index_code
    try:
        raw = fetch_gbk(url)
    except Exception:
        logger.warning("腾讯指数行情失败: %s", index_code, exc_info=True)
        return {}

    if "~" not in raw:
        return {}
    parts = raw.split("~")
    if len(parts) < 50:
        return {}

    return {
        "code": index_code,
        "name": parts[1] if len(parts) > 1 else "",
        "close_price": float(parts[4]) if len(parts) > 4 and parts[4] else None,
        "pct_change": float(parts[38]) if len(parts) > 38 and parts[38] else None,
        "volume": float(parts[7]) if len(parts) > 7 and parts[7] else None,
        "turnover": float(parts[41]) if len(parts) > 41 and parts[41] else None,
    }


if __name__ == "__main__":
    print("=== 腾讯财经批量行情 ===")
    quotes = get_quote_batch(["600519", "000001", "300750"])
    for code, q in quotes.items():
        print(f"{code} {q.get('name')} PE={q.get('pe_ttm')} PB={q.get('pb')} "
              f"市值={q.get('total_market_cap')}亿 涨停={q.get('limit_up_price')}")

    print("\n=== 指数行情 ===")
    idx = get_index_quote("sh000001")
    print(f"上证指数: {idx}")
