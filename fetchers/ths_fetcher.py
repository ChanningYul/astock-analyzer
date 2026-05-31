"""同花顺直连 API：当日强势股热点（题材归因）+ 沪深股通北向资金。零鉴权。"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime

import pandas as pd

from fetchers._common import normalize_code, retry_get, safe_float

logger = logging.getLogger(__name__)

_THS_HOT_URL = "http://zx.10jqka.com.cn/event/api/getharden/date/{date}/orderby/date/orderway/desc/charset/GBK/"
_NORTHBOUND_URL = "https://data.hexin.cn/market/hsgtApi/method/dayChart/"


def get_hot_stocks(trade_date: str | None = None) -> pd.DataFrame:
    """同花顺当日强势股 + 题材归因 reason tags。

    零鉴权，约 73ms 响应。
    返回 DataFrame: code, name, reason_tags, close, pct_change, turnover_rate
    """
    dt = trade_date or date.today().strftime("%Y%m%d")
    url = _THS_HOT_URL.format(date=dt)

    try:
        resp = retry_get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        # 响应可能是 GBK
        try:
            text = resp.content.decode("gbk", errors="replace")
        except Exception:
            text = resp.text
        data = json.loads(text)
    except Exception:
        logger.warning("同花顺热点请求失败: %s", dt, exc_info=True)
        return pd.DataFrame()

    items = data.get("data", [])
    if isinstance(items, dict):
        items = items.get("list", [])
    if not items:
        logger.info("同花顺热点: %s 无数据", dt)
        return pd.DataFrame()

    rows = []
    for item in items:
        code = normalize_code(item.get("code", ""))
        if not code or len(code) != 6:
            continue

        # reason 是编辑标注的题材归因标签
        reason_raw = item.get("reason", "")
        reason_tags = []
        if reason_raw:
            # 可能是逗号/顿号分隔的多个标签
            for tag in reason_raw.replace("、", ",").split(","):
                tag = tag.strip()
                if tag:
                    reason_tags.append(tag)

        rows.append({
            "stock_code": code,
            "trade_date": dt,
            "name": item.get("name", ""),
            "reason_tags": json.dumps(reason_tags, ensure_ascii=False),
            "close_price": safe_float(item.get("close")),
            "pct_change": safe_float(item.get("zhangfu")),
            "turnover_rate": safe_float(item.get("huanshou")),
            "amount": safe_float(item.get("chengjiaoe")),
        })

    logger.info("同花顺热点: %s 获取 %d 只强势股", dt, len(rows))
    return pd.DataFrame(rows)


def get_northbound_realtime() -> pd.DataFrame:
    """沪深股通当日分钟级资金流（262 时间点）。

    返回 DataFrame: minute, hgt_net(沪股通净买入亿), sgt_net(深股通净买入亿)
    """
    try:
        resp = retry_get(_NORTHBOUND_URL, timeout=15)
        data = resp.json()
    except Exception:
        logger.warning("同花顺北向资金请求失败", exc_info=True)
        return pd.DataFrame()

    # 响应结构: {time: [...], hgt: [...], sgt: [...]}
    times = data.get("time", [])
    hgt_list = data.get("hgt", [])
    sgt_list = data.get("sgt", [])

    if not times:
        logger.info("北向资金: 无数据")
        return pd.DataFrame()

    rows = []
    trade_dt = date.today().isoformat()

    for i, t in enumerate(times):
        hgt = safe_float(hgt_list[i]) if i < len(hgt_list) else None
        sgt = safe_float(sgt_list[i]) if i < len(sgt_list) else None
        rows.append({
            "trade_date": trade_dt,
            "minute": str(t),
            "hgt_net": hgt,
            "sgt_net": sgt,
        })

    logger.info("北向资金: 获取 %d 个时间点", len(rows))
    return pd.DataFrame(rows)


if __name__ == "__main__":
    print("=== 同花顺强势股 ===")
    hot = get_hot_stocks()
    if not hot.empty:
        print(hot.head(10).to_string())
    else:
        print("(无数据)")

    print("\n=== 北向资金 ===")
    nb = get_northbound_realtime()
    if not nb.empty:
        print(f"共 {len(nb)} 点")
        print(nb.tail(5).to_string())
    else:
        print("(无数据)")
