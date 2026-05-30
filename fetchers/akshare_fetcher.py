"""AKShare 免费数据源：优先新浪财经，失败回退东方财富（列表 / 快照 / 日线）。"""
from __future__ import annotations

import json
import logging
import time
from datetime import date, datetime
from pathlib import Path
from typing import Callable

import pandas as pd

logger = logging.getLogger(__name__)

CACHE_DIR = Path.home() / ".astock-analyzer"
CACHE_DIR.mkdir(exist_ok=True)
STOCK_LIST_CACHE = CACHE_DIR / "akshare_stock_list.json"


def _import_akshare():
    try:
        import akshare as ak  # type: ignore[import-untyped]
    except ImportError as exc:
        raise RuntimeError("请先安装 akshare：pip install akshare") from exc
    return ak


def _normalize_code(raw_code: str) -> str:
    code = str(raw_code).strip().lower()
    if "." in code:
        code = code.split(".", 1)[0]
    for prefix in ("sh", "sz", "bj", "sse", "szse", "bse"):
        if code.startswith(prefix):
            code = code[len(prefix) :]
    digits = "".join(ch for ch in code if ch.isdigit())
    if len(digits) >= 6:
        return digits[-6:].zfill(6)
    return code.zfill(6)


def _to_sina_daily_symbol(code: str) -> str:
    """新浪财经 stock_zh_a_daily 所需的 symbol，如 sh600000、sz000001、bj430047。"""
    c = _normalize_code(code)
    # 北交所等（新浪为 bj 前缀）；需在判断沪市 9xxxx（如 B 股 900xxx）之前排除 92/920 段
    if c.startswith(("43", "82", "83", "87", "88", "92")):
        return f"bj{c}"
    if c.startswith("6"):
        return f"sh{c}"
    if c.startswith("9"):
        return f"sh{c}"
    if c.startswith(("0", "3")):
        return f"sz{c}"
    # 少见编码交由东财 stock_zh_a_hist 兜底
    return f"sz{c}"


def _retry_call(func: Callable, *args, max_retries: int = 3, delay: float = 2.0, **kwargs):
    last_err: BaseException | None = None
    for attempt in range(max_retries):
        try:
            return func(*args, **kwargs)
        except Exception as exc:
            last_err = exc
            if attempt < max_retries - 1:
                time.sleep(delay)
    raise last_err  # type: ignore[misc]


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
    out["code"] = out[code_col].map(lambda x: _normalize_code(str(x)))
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

    rows = out.dropna(subset=["pct_change", "code"]).sort_values("pct_change", ascending=False)
    rows = rows[rows["code"].str.match(r"^\d{6}$", na=False)].drop_duplicates(subset=["code"], keep="first").head(limit)

    return rows[
        [
            "code",
            "name",
            "industry",
            "trade_date",
            "open_price",
            "high_price",
            "low_price",
            "latest_price",
            "volume",
            "amount",
            "pct_change",
        ]
    ].reset_index(drop=True)


def _stock_list_from_sina_spot(ak) -> pd.DataFrame | None:
    try:
        raw = _retry_call(ak.stock_zh_a_spot)
    except Exception:
        logger.warning("新浪财经 stock_zh_a_spot 拉取失败", exc_info=True)
        return None
    if raw is None or raw.empty or "代码" not in raw.columns or "名称" not in raw.columns:
        return None
    df = raw[["代码", "名称"]].copy()
    out = pd.DataFrame(
        {
            "code": df["代码"].map(lambda x: _normalize_code(str(x))),
            "name": df["名称"].fillna("").astype(str),
        }
    )
    out = out[out["code"].str.match(r"^\d{6}$", na=False)].drop_duplicates(subset=["code"], keep="first")
    if len(out) < 500:
        logger.warning("新浪列表行数过少 (%s)，将回退东财列表接口", len(out))
        return None
    return out.reset_index(drop=True)


def get_stock_list(force_refresh: bool = False) -> pd.DataFrame:
    """获取全市场股票代码与名称；优先新浪实时全表，失败回退 stock_info_a_code_name。"""
    if not force_refresh and STOCK_LIST_CACHE.exists():
        try:
            data = json.loads(STOCK_LIST_CACHE.read_text(encoding="utf-8"))
            df = pd.DataFrame(data)
            if {"code", "name"}.issubset(df.columns) and len(df) > 500:
                logger.info("Loaded %d stocks from AKShare cache", len(df))
                return df[["code", "name"]].copy()
        except Exception:
            logger.debug("读取 AKShare 股票列表缓存失败，将重新拉取", exc_info=True)

    ak = _import_akshare()
    logger.info("Fetching stock list (优先新浪财经)...")
    from_sina = _stock_list_from_sina_spot(ak)
    if from_sina is not None:
        STOCK_LIST_CACHE.write_text(from_sina.to_json(force_ascii=False, orient="records"), encoding="utf-8")
        logger.info("Saved %d stocks from 新浪财经 snapshot", len(from_sina))
        return from_sina[["code", "name"]].copy()

    logger.info("新浪财经不可用，回退 stock_info_a_code_name")
    raw = _retry_call(ak.stock_info_a_code_name)
    if raw is None or raw.empty:
        return pd.DataFrame(columns=["code", "name"])

    df = raw.copy()
    code_col = "code" if "code" in df.columns else "代码"
    name_col = "name" if "name" in df.columns else "名称"
    if code_col not in df.columns or name_col not in df.columns:
        logger.warning("AKShare 股票列表缺少预期列: %s", list(df.columns))
        return pd.DataFrame(columns=["code", "name"])

    out = pd.DataFrame(
        {
            "code": df[code_col].map(_normalize_code),
            "name": df[name_col].fillna("").astype(str),
        }
    )
    out = out[out["code"].str.match(r"^\d{6}$", na=False)].drop_duplicates(subset=["code"], keep="first")
    STOCK_LIST_CACHE.write_text(out.to_json(force_ascii=False, orient="records"), encoding="utf-8")
    logger.info("Saved %d stocks (东财列表接口)", len(out))
    return out.reset_index(drop=True)


def get_daily_snapshot(limit: int = 200, force_refresh_master: bool = False) -> pd.DataFrame:
    """A 股实时行情快照：优先新浪 stock_zh_a_spot，失败回退东财 stock_zh_a_spot_em。"""
    ak = _import_akshare()
    get_stock_list(force_refresh=force_refresh_master)

    spot = None
    try:
        spot = _retry_call(ak.stock_zh_a_spot)
        if spot is not None and not spot.empty:
            logger.info("行情快照数据源: 新浪财经")
    except Exception:
        logger.warning("新浪财经实时行情失败，回退东方财富", exc_info=True)
        spot = None

    if spot is None or spot.empty:
        spot = _retry_call(ak.stock_zh_a_spot_em)
        if spot is not None and not spot.empty:
            logger.info("行情快照数据源: 东方财富")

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
    """日线历史：优先新浪 stock_zh_a_daily，失败回退东财 stock_zh_a_hist。"""
    ak = _import_akshare()
    sym = _normalize_code(code)
    end = datetime.now().strftime("%Y%m%d")
    start = (datetime.now() - pd.Timedelta(days=int(days))).strftime("%Y%m%d")
    sina_sym = _to_sina_daily_symbol(code)

    try:
        df = _retry_call(
            ak.stock_zh_a_daily,
            symbol=sina_sym,
            start_date=start,
            end_date=end,
            adjust="",
        )
        if df is not None and not df.empty:
            logger.debug("日线数据源: 新浪财经 code=%s symbol=%s rows=%s", sym, sina_sym, len(df))
            return df
    except Exception:
        logger.warning("新浪财经日线失败，回退东方财富: code=%s", sym, exc_info=True)

    return _retry_call(
        ak.stock_zh_a_hist,
        symbol=sym,
        period="daily",
        start_date=start,
        end_date=end,
        adjust="",
    )


def get_stock_profile(code: str) -> dict[str, str]:
    """从股票列表缓存解析基础资料（代码、名称）；行业依赖板块同步。"""
    code_norm = _normalize_code(code)
    df = get_stock_list()
    if df.empty:
        return {"code": code_norm, "name": "", "industry": "", "intro": ""}
    matched = df[df["code"] == code_norm]
    if matched.empty:
        return {"code": code_norm, "name": "", "industry": "", "intro": ""}
    row = matched.iloc[0]
    return {
        "code": code_norm,
        "name": str(row.get("name", "") or ""),
        "industry": "",
        "intro": "",
    }


if __name__ == "__main__":
    print("=== get_stock_list ===")
    sl = get_stock_list()
    print(len(sl), sl.head())

    print("\n=== get_daily_snapshot ===")
    snap = get_daily_snapshot(5)
    print(snap)
