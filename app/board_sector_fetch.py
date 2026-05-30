"""板块列表与成分股：优先新浪财经，失败回退东方财富（经 AKShare 封装）。"""
from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable

import pandas as pd
import requests

logger = logging.getLogger(__name__)

ConsLoader = Callable[..., pd.DataFrame]

SINA_INDUSTRY_CATEGORY = '申万行业'
SINA_CONCEPT_CATEGORY = '热门概念'

_SINA_BOARD_DICT: dict[str, pd.DataFrame] | None = None


def _import_akshare():
    try:
        import akshare as ak  # type: ignore[import-untyped]
    except ImportError as exc:
        raise RuntimeError('请先安装 akshare：pip install akshare') from exc
    return ak


def _retry_call(func, *args, max_retries: int = 3, delay: float = 2.0, **kwargs):
    last_exc: BaseException | None = None
    for attempt in range(max_retries):
        try:
            return func(*args, **kwargs)
        except Exception as exc:
            last_exc = exc
            if attempt < max_retries - 1:
                time.sleep(delay)
    raise last_exc  # type: ignore[misc]


def _load_sina_board_dict() -> dict[str, pd.DataFrame]:
    global _SINA_BOARD_DICT
    if _SINA_BOARD_DICT is not None:
        return _SINA_BOARD_DICT
    from akshare.stock_feature.stock_classify_sina import stock_classify_board

    _SINA_BOARD_DICT = stock_classify_board()
    return _SINA_BOARD_DICT


def _sina_board_catalog(category: str) -> tuple[pd.DataFrame, dict[str, str]]:
    board_dict = _load_sina_board_dict()
    if category not in board_dict:
        raise KeyError(f'新浪财经板块分类不存在: {category}')
    raw = board_dict[category].copy()
    if raw.empty:
        return pd.DataFrame(), {}
    raw['name'] = raw['name'].astype(str).str.strip()
    raw['code'] = raw['code'].astype(str).str.strip()
    raw = raw[(raw['name'] != '') & (raw['code'] != '')]
    name_to_node = dict(zip(raw['name'].tolist(), raw['code'].tolist()))
    board_df = pd.DataFrame({'名称': raw['name'].tolist(), '板块名称': raw['name'].tolist()})
    return board_df, name_to_node


def _fetch_sina_board_cons(node_code: str) -> pd.DataFrame:
    if not node_code:
        return pd.DataFrame()
    count_url = 'http://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeStockCount'
    data_url = 'http://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData'
    count_resp = _retry_call(requests.get, count_url, params={'node': node_code}, timeout=20)
    count_resp.raise_for_status()
    total = int(count_resp.json())
    if total <= 0:
        return pd.DataFrame()
    page_num = max(1, math.ceil(total / 80))
    frames: list[pd.DataFrame] = []
    for page in range(1, page_num + 1):
        params = {
            'page': page,
            'num': '80',
            'sort': 'symbol',
            'asc': '1',
            'node': node_code,
            'symbol': '',
            '_s_r_a': 'init',
        }
        resp = _retry_call(requests.get, data_url, params=params, timeout=20)
        resp.raise_for_status()
        payload = resp.json()
        if not payload:
            continue
        frames.append(pd.DataFrame(payload))
    if not frames:
        return pd.DataFrame()
    work = pd.concat(frames, ignore_index=True)
    code_col = 'code' if 'code' in work.columns else None
    name_col = 'name' if 'name' in work.columns else None
    if code_col is None:
        return pd.DataFrame()
    out = pd.DataFrame({'代码': work[code_col].astype(str).str.strip()})
    out['名称'] = work[name_col].astype(str).str.strip() if name_col else ''
    return out


def sina_industry_pair() -> tuple[pd.DataFrame, ConsLoader]:
    board_df, name_to_node = _sina_board_catalog(SINA_INDUSTRY_CATEGORY)
    if board_df.empty:
        return board_df, lambda **_kw: pd.DataFrame()

    def cons(symbol: str = '', **_kw: object) -> pd.DataFrame:
        board_name = str(symbol).strip()
        node_code = name_to_node.get(board_name, '')
        if not node_code:
            return pd.DataFrame()
        return _fetch_sina_board_cons(node_code)

    return board_df, cons


def sina_concept_pair() -> tuple[pd.DataFrame, ConsLoader]:
    board_df, name_to_node = _sina_board_catalog(SINA_CONCEPT_CATEGORY)
    if board_df.empty:
        return board_df, lambda **_kw: pd.DataFrame()

    def cons(symbol: str = '', **_kw: object) -> pd.DataFrame:
        board_name = str(symbol).strip()
        node_code = name_to_node.get(board_name, '')
        if not node_code:
            return pd.DataFrame()
        return _fetch_sina_board_cons(node_code)

    return board_df, cons


def akshare_industry_pair() -> tuple[pd.DataFrame, ConsLoader]:
    ak = _import_akshare()
    raw = _retry_call(ak.stock_board_industry_name_em)
    board_df = raw if raw is not None else pd.DataFrame()

    def cons(symbol: str = '', **_kw: object) -> pd.DataFrame:
        name = str(symbol).strip()
        if not name:
            return pd.DataFrame()
        detail = _retry_call(ak.stock_board_industry_cons_em, symbol=name)
        if detail is None or detail.empty:
            return pd.DataFrame()
        work = detail.copy()
        if '代码' not in work.columns and 'code' in work.columns:
            work = work.rename(columns={'code': '代码'})
        if '名称' not in work.columns and 'name' in work.columns:
            work = work.rename(columns={'name': '名称'})
        return work

    return board_df, cons


def akshare_concept_pair() -> tuple[pd.DataFrame, ConsLoader]:
    ak = _import_akshare()
    raw = _retry_call(ak.stock_board_concept_name_em)
    board_df = raw if raw is not None else pd.DataFrame()

    def cons(symbol: str = '', **_kw: object) -> pd.DataFrame:
        name = str(symbol).strip()
        if not name:
            return pd.DataFrame()
        detail = _retry_call(ak.stock_board_concept_cons_em, symbol=name)
        if detail is None or detail.empty:
            return pd.DataFrame()
        work = detail.copy()
        if '代码' not in work.columns and 'code' in work.columns:
            work = work.rename(columns={'code': '代码'})
        if '名称' not in work.columns and 'name' in work.columns:
            work = work.rename(columns={'name': '名称'})
        return work

    return board_df, cons


def resolve_board_pair(
    providers: list[Callable[[], tuple[pd.DataFrame, ConsLoader]]],
    *,
    sector_type: str,
) -> tuple[pd.DataFrame, ConsLoader, str]:
    """依次尝试 providers，返回首个成功的 (board_df, cons_loader, provider_name)。"""
    last_exc: Exception | None = None
    for factory in providers:
        name = getattr(factory, '__name__', repr(factory))
        try:
            board_df, cons_loader = factory()
            if board_df is None or board_df.empty:
                logger.warning('板块列表为空，换备用源: type=%s provider=%s', sector_type, name)
                continue
            logger.info('板块列表数据源: type=%s provider=%s rows=%s', sector_type, name, len(board_df))
            return board_df, cons_loader, name
        except Exception as exc:
            last_exc = exc
            logger.warning(
                '板块列表拉取失败，尝试备用源: type=%s provider=%s err=%s',
                sector_type,
                name,
                exc,
            )
    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f'no board list provider succeeded: sector_type={sector_type}')


INDUSTRY_PROVIDER_CHAIN = (sina_industry_pair, akshare_industry_pair)
CONCEPT_PROVIDER_CHAIN = (sina_concept_pair, akshare_concept_pair)
