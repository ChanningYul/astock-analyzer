"""A 股行情数据：优先腾讯财经 HTTP 直连，失败回退 AKShare。"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import date, datetime
from pathlib import Path
from typing import Callable

import pandas as pd

from fetchers._common import (
    fetch_gbk,
    normalize_code,
    prefixed_code,
    retry_call,
    retry_get,
)

logger = logging.getLogger(__name__)

CACHE_DIR = Path.home() / ".astock-analyzer"
CACHE_DIR.mkdir(exist_ok=True)
STOCK_LIST_CACHE = CACHE_DIR / "stock_list.json"

# ── 腾讯财经直连 ────────────────────────────────────────────

_TENCENT_QUOTE_URL = "https://qt.gtimg.cn/q="


def _tencent_batch(codes: list[str]) -> dict[str, dict]:
    """腾讯财经批量行情，返回 {code: {字段...}}。"""
    prefixed = [prefixed_code(c) for c in codes]
    url = _TENCENT_QUOTE_URL + ",".join(prefixed)
    try:
        raw = fetch_gbk(url)
    except Exception:
        logger.warning("腾讯财经请求失败", exc_info=True)
        return {}

    result: dict[str, dict] = {}
    for block in raw.split(";"):
        block = block.strip()
        if not block or "~" not in block:
            continue
        parts = block.split("~")
        if len(parts) < 50:
            continue
        raw_code = parts[2] if len(parts) > 2 else ""
        if not raw_code:
            continue
        code = normalize_code(raw_code)
        try:
            result[code] = {
                "code": code,
                "name": parts[1],
                "close_price": float(parts[3]) if parts[3] else None,
                "yesterday_close": float(parts[4]) if parts[4] else None,
                "open_price": float(parts[5]) if parts[5] else None,
                "volume": float(parts[6]) if parts[6] else None,
                "high_price": float(parts[33]) if len(parts) > 33 and parts[33] else None,
                "low_price": float(parts[34]) if len(parts) > 34 and parts[34] else None,
                "turnover": float(parts[37]) if len(parts) > 37 and parts[37] else None,
                "pct_change": float(parts[32]) if len(parts) > 32 and parts[32] else None,
                "pe_ttm": float(parts[39]) if len(parts) > 39 and parts[39] else None,
                "pb": float(parts[46]) if len(parts) > 46 and parts[46] else None,
                "total_market_cap": float(parts[44]) if len(parts) > 44 and parts[44] else None,
                "turnover_rate": float(parts[38]) if len(parts) > 38 and parts[38] else None,
                "limit_up": float(parts[41]) if len(parts) > 41 and parts[41] else None,
                "limit_down": float(parts[42]) if len(parts) > 42 and parts[42] else None,
            }
        except (ValueError, IndexError):
            continue
    return result


def _tencent_stock_list_from_market() -> pd.DataFrame | None:
    """通过腾讯财经市场接口获取全 A 股列表。"""
    all_codes: list[dict] = []
    # 沪市: 市场 1, 分页获取
    for market, prefix in [("1", "sh"), ("0", "sz")]:
        page = 1
        while True:
            url = f"https://qt.gtimg.cn/q={prefix}0{market}QA"
            try:
                raw = fetch_gbk(url)
            except Exception:
                break
            # 这个接口不行，改用另一个方式
            break

    # 备用方案：用腾讯股票列表接口
    try:
        url = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/mktHs/list?type=1&page=0"
        resp = retry_get(url, timeout=10)
        data = resp.json()
        # 结构不稳定，换个方法
    except Exception:
        pass

    return None


def _tencent_stock_list() -> pd.DataFrame | None:
    """通过腾讯财经获取全 A 股代码列表。

    策略：用东财 datacenter 获取完整列表（更稳定）。
    """
    try:
        url = "https://datacenter-web.eastmoney.com/api/data/v1/get"
        params = {
            "reportName": "RPT_LICO_FN_CPD",
            "columns": "SECURITY_CODE,SECURITY_NAME_ABBR",
            "filter": '(SECURITY_TYPE_CODE in ("058001001","058001008"))',
            "pageNumber": "1",
            "pageSize": "6000",
            "sortColumns": "SECURITY_CODE",
            "sortTypes": "1",
            "source": "WEB",
            "client": "WEB",
        }
        resp = retry_get(url, params=params, timeout=15, headers={
            "Referer": "https://data.eastmoney.com/",
        })
        data = resp.json()
        if data.get("code") != 0:
            return None
        result = data.get("result", {})
        items = result.get("data", [])
        if not items:
            return None
        rows = []
        for item in items:
            code = normalize_code(item.get("SECURITY_CODE", ""))
            if code and len(code) == 6 and code.isdigit():
                rows.append({"code": code, "name": item.get("SECURITY_NAME_ABBR", "")})
        df = pd.DataFrame(rows)
        df = df.drop_duplicates(subset=["code"], keep="first")
        if len(df) < 500:
            return None
        return df.reset_index(drop=True)
    except Exception:
        logger.warning("东财股票列表获取失败", exc_info=True)
        return None


# ── AKShare 回退 ────────────────────────────────────────────

def _import_akshare():
    try:
        import akshare as ak  # type: ignore[import-untyped]
    except ImportError as exc:
        raise RuntimeError("请先安装 akshare：pip install akshare") from exc
    return ak


def _normalize_code_ak(raw_code: str) -> str:
    code = str(raw_code).strip().lower()
    if "." in code:
        code = code.split(".", 1)[0]
    for prefix in ("sh", "sz", "bj", "sse", "szse", "bse"):
        if code.startswith(prefix):
            code = code[len(prefix):]
    digits = "".join(ch for ch in code if ch.isdigit())
    if len(digits) >= 6:
        return digits[-6:].zfill(6)
    return code.zfill(6)


def _pick_numeric_pct(series: pd.Series) -> pd.Series:
    s = series.astype(str).str.replace("%", "", regex=False).str.strip()
    return pd.to_numeric(s, errors="coerce")


def _snapshot_from_spot_like_df(work: pd.DataFrame, *, limit: int) -> pd.DataFrame:
    """统一解析新浪或东财实时行情表的常见中文列名。"""
    code_col = "代码" if "代码" in work.columns else None
    name_col = "名称" if "名称" in work.columns else None
    if code_col is None or name_col is None:
        logger.warning("行情快照缺少代码/名称列: %s", list(work.columns))
        return pd.DataFrame()

    out = work.copy()
    out["code"] = out[code_col].map(lambda x: _normalize_code_ak(str(x)))
    out["name"] = out[name_col].fillna("").astype(str)

    pct_col = next((c for c in out.columns if "涨跌幅" in str(c)), None)
    price_col = next((c for c in out.columns if str(c) in {"最新价", "现价"} or "最新价" in str(c)), None)
    open_col = next((c for c in out.columns if str(c) == "今开" or "开盘" in str(c)), None)
    high_col = next((c for c in out.columns if str(c) == "最高"), None)
    low_col = next((c for c in out.columns if str(c) == "最低"), None)
    vol_col = next((c for c in out.columns if "成交量" in str(c)), None)
    amt_col = next((c for c in out.columns if "成交额" in str(c)), None)

    if pct_col is None or price_col is None:
        logger.warning("行情快照缺少涨跌幅或现价列: %s", list(out.columns))
        return pd.DataFrame()

    out["pct_change"] = _pick_numeric_pct(out[pct_col])
    out["latest_price"] = pd.to_numeric(out[price_col], errors="coerce")
    out["open_price"] = pd.to_numeric(out[open_col], errors="coerce") if open_col else None
    out["high_price"] = pd.to_numeric(out[high_col], errors="coerce") if high_col else None
    out["low_price"] = pd.to_numeric(out[low_col], errors="coerce") if low_col else None
    out["volume"] = pd.to_numeric(out[vol_col], errors="coerce") if vol_col else None
    out["amount"] = pd.to_numeric(out[amt_col], errors="coerce") if amt_col else None

    trade_dt_col = next((c for c in out.columns if "交易日" in str(c) or str(c) == "日期"), None)
    if trade_dt_col is not None:
        parsed = pd.to_datetime(out[trade_dt_col], errors="coerce")
        out["trade_date"] = parsed.dt.normalize()
    else:
        out["trade_date"] = pd.Timestamp(date.today())

    out["industry"] = ""
    out["_source"] = "akshare"

    rows = out.dropna(subset=["pct_change", "code"]).sort_values("pct_change", ascending=False)
    rows = rows[rows["code"].str.match(r"^\d{6}$", na=False)].drop_duplicates(subset=["code"], keep="first").head(limit)

    return rows[
        [
            "code", "name", "industry", "trade_date",
            "open_price", "high_price", "low_price", "latest_price",
            "volume", "amount", "pct_change", "_source",
        ]
    ].reset_index(drop=True)


# ── 公开接口 ────────────────────────────────────────────────

def get_stock_list(force_refresh: bool = False) -> pd.DataFrame:
    """获取全市场股票代码与名称。优先东财直连，失败回退 AKShare。"""
    if not force_refresh and STOCK_LIST_CACHE.exists():
        try:
            data = json.loads(STOCK_LIST_CACHE.read_text(encoding="utf-8"))
            df = pd.DataFrame(data)
            if {"code", "name"}.issubset(df.columns) and len(df) > 500:
                logger.info("Loaded %d stocks from cache", len(df))
                return df[["code", "name"]].copy()
        except Exception:
            logger.debug("读取缓存失败，重新拉取", exc_info=True)

    # 首选：东财 datacenter 直连
    logger.info("Fetching stock list (东财直连)...")
    df = _tencent_stock_list()
    if df is not None:
        STOCK_LIST_CACHE.write_text(df.to_json(force_ascii=False, orient="records"), encoding="utf-8")
        logger.info("东财直连: %d stocks", len(df))
        return df

    # 回退：AKShare
    logger.info("东财直连失败，回退 AKShare")
    ak = _import_akshare()

    from_sina = None
    try:
        raw = retry_call(ak.stock_zh_a_spot)
        if raw is not None and not raw.empty and "代码" in raw.columns:
            work = raw[["代码", "名称"]].copy()
            from_sina = pd.DataFrame({
                "code": work["代码"].map(_normalize_code_ak),
                "name": work["名称"].fillna("").astype(str),
            })
            from_sina = from_sina[from_sina["code"].str.match(r"^\d{6}$", na=False)].drop_duplicates(subset=["code"], keep="first")
            if len(from_sina) < 500:
                from_sina = None
    except Exception:
        logger.warning("AKShare 新浪列表失败", exc_info=True)

    if from_sina is not None:
        STOCK_LIST_CACHE.write_text(from_sina.to_json(force_ascii=False, orient="records"), encoding="utf-8")
        logger.info("AKShare 新浪: %d stocks", len(from_sina))
        return from_sina

    raw = retry_call(ak.stock_info_a_code_name)
    if raw is None or raw.empty:
        return pd.DataFrame(columns=["code", "name"])

    work = raw.copy()
    code_col = "code" if "code" in work.columns else "代码"
    name_col = "name" if "name" in work.columns else "名称"
    out = pd.DataFrame({
        "code": work[code_col].map(_normalize_code_ak),
        "name": work[name_col].fillna("").astype(str),
    })
    out = out[out["code"].str.match(r"^\d{6}$", na=False)].drop_duplicates(subset=["code"], keep="first")
    STOCK_LIST_CACHE.write_text(out.to_json(force_ascii=False, orient="records"), encoding="utf-8")
    logger.info("AKShare 东财列表: %d stocks", len(out))
    return out.reset_index(drop=True)


def get_daily_snapshot(limit: int = 200, force_refresh_master: bool = False) -> pd.DataFrame:
    """A 股实时行情快照。优先腾讯财经直连，失败回退 AKShare。"""
    get_stock_list(force_refresh=force_refresh_master)

    # 首选：腾讯财经批量获取
    logger.info("行情快照: 尝试腾讯财经直连...")
    try:
        df = get_stock_list()
        if df.empty or len(df) < 100:
            raise RuntimeError("股票列表不足")

        all_codes = df["code"].tolist()
        all_quotes: dict[str, dict] = {}
        batch_size = 500
        for i in range(0, len(all_codes), batch_size):
            batch = all_codes[i:i + batch_size]
            quotes = _tencent_batch(batch)
            all_quotes.update(quotes)
            if i + batch_size < len(all_codes):
                time.sleep(0.3)

        if all_quotes:
            rows = []
            for code, q in all_quotes.items():
                if q.get("pct_change") is None:
                    continue
                rows.append({
                    "code": code,
                    "name": q.get("name", ""),
                    "industry": "",
                    "trade_date": pd.Timestamp(date.today()),
                    "open_price": q.get("open_price"),
                    "high_price": q.get("high_price"),
                    "low_price": q.get("low_price"),
                    "latest_price": q.get("close_price"),
                    "volume": q.get("volume"),
                    "amount": q.get("turnover"),
                    "pct_change": q.get("pct_change"),
                    "_source": "tencent",
                })
            result = pd.DataFrame(rows)
            if not result.empty:
                result = result.dropna(subset=["pct_change", "code"]).sort_values("pct_change", ascending=False)
                result = result[result["code"].str.match(r"^\d{6}$", na=False)]
                result = result.drop_duplicates(subset=["code"], keep="first").head(limit)
                logger.info("行情快照: 腾讯财经直连 %d 只", len(result))
                return result.reset_index(drop=True)
    except Exception:
        logger.warning("腾讯财经直连失败，回退 AKShare", exc_info=True)

    # 回退：AKShare
    logger.info("行情快照: 回退 AKShare")
    ak = _import_akshare()
    spot = None
    try:
        spot = retry_call(ak.stock_zh_a_spot)
        if spot is not None and not spot.empty:
            logger.info("行情快照数据源: 新浪财经 (AKShare)")
    except Exception:
        pass

    if spot is None or spot.empty:
        spot = retry_call(ak.stock_zh_a_spot_em)
        if spot is not None and not spot.empty:
            logger.info("行情快照数据源: 东方财富 (AKShare)")

    if spot is None or spot.empty:
        return pd.DataFrame()

    return _snapshot_from_spot_like_df(spot, limit=limit)


def get_top_gainers(n: int = 10, retry_delay: int = 3) -> pd.DataFrame:
    """获取涨幅前 N（基于实时快照）。"""
    snapshot = get_daily_snapshot(limit=max(n, 1))
    if snapshot.empty:
        return pd.DataFrame(columns=["code", "name", "price", "pct_change", "volume", "amount"])

    result = snapshot[["code", "name", "latest_price", "pct_change", "volume", "amount"]].copy()
    result.columns = ["code", "name", "price", "pct_change", "volume", "amount"]
    result.index = result.index + 1
    result.index.name = "rank"
    return result


def get_stock_history(code: str, days: int = 30) -> pd.DataFrame:
    """日线历史：AKShare（新浪/东财），暂无替代直连源。"""
    ak = _import_akshare()
    sym = _normalize_code_ak(code)
    end = datetime.now().strftime("%Y%m%d")
    start = (datetime.now() - pd.Timedelta(days=int(days))).strftime("%Y%m%d")

    # 新浪格式
    c = sym
    if c.startswith(("43", "82", "83", "87", "88", "92")):
        sina_sym = f"bj{c}"
    elif c.startswith(("6", "9")):
        sina_sym = f"sh{c}"
    else:
        sina_sym = f"sz{c}"

    try:
        df = retry_call(ak.stock_zh_a_daily, symbol=sina_sym, start_date=start, end_date=end, adjust="")
        if df is not None and not df.empty:
            return df
    except Exception:
        logger.warning("新浪日线失败，回退东财: code=%s", sym, exc_info=True)

    return retry_call(ak.stock_zh_a_hist, symbol=sym, period="daily", start_date=start, end_date=end, adjust="")


def get_stock_profile(code: str) -> dict[str, str]:
    """从股票列表缓存解析基础资料。"""
    code_norm = _normalize_code_ak(code)
    df = get_stock_list()
    if df.empty:
        return {"code": code_norm, "name": "", "industry": "", "intro": ""}
    matched = df[df["code"] == code_norm]
    if matched.empty:
        return {"code": code_norm, "name": "", "industry": "", "intro": ""}
    row = matched.iloc[0]
    return {"code": code_norm, "name": str(row.get("name", "") or ""), "industry": "", "intro": ""}


if __name__ == "__main__":
    print("=== get_stock_list ===")
    sl = get_stock_list()
    print(len(sl), sl.head())

    print("\n=== get_daily_snapshot ===")
    snap = get_daily_snapshot(5)
    print(snap)
