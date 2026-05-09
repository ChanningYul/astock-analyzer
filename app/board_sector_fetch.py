"""板块列表与成分股：优先新浪接口（AkShare），失败时回退东方财富。"""
from __future__ import annotations

import logging
from collections.abc import Callable

import akshare as ak
import pandas as pd

logger = logging.getLogger(__name__)


ConsLoader = Callable[..., pd.DataFrame]


def _sina_cons_to_em_shape(detail_df: pd.DataFrame | None) -> pd.DataFrame:
    if detail_df is None or detail_df.empty:
        return pd.DataFrame()
    out = detail_df.copy()
    return out.rename(columns={'code': '代码', 'name': '名称'})


def eastmoney_industry_pair() -> tuple[pd.DataFrame, ConsLoader]:
    board_df = ak.stock_board_industry_name_em()

    def cons(symbol: str = '', **_kw: object) -> pd.DataFrame:
        return ak.stock_board_industry_cons_em(symbol=symbol)

    return board_df, cons


def eastmoney_concept_pair() -> tuple[pd.DataFrame, ConsLoader]:
    board_df = ak.stock_board_concept_name_em()

    def cons(symbol: str = '', **_kw: object) -> pd.DataFrame:
        return ak.stock_board_concept_cons_em(symbol=symbol)

    return board_df, cons


def sina_industry_pair() -> tuple[pd.DataFrame, ConsLoader]:
    raw = ak.stock_sector_spot(indicator='行业')
    board_df = raw.rename(columns={'板块': '板块名称'})
    name_to_label = {
        str(r['板块名称']).strip(): r['label'] for _, r in board_df.iterrows() if str(r['板块名称']).strip()
    }

    def cons(symbol: str = '', **_kw: object) -> pd.DataFrame:
        lab = name_to_label.get(str(symbol).strip())
        if not lab:
            logger.warning('新浪行业：未找到板块节点 symbol=%s', symbol)
            return pd.DataFrame()
        detail = ak.stock_sector_detail(sector=lab)
        return _sina_cons_to_em_shape(detail)

    return board_df, cons


def sina_concept_pair() -> tuple[pd.DataFrame, ConsLoader]:
    raw = ak.stock_sector_spot(indicator='概念')
    board_df = raw.rename(columns={'板块': '板块名称'})
    name_to_label = {
        str(r['板块名称']).strip(): r['label'] for _, r in board_df.iterrows() if str(r['板块名称']).strip()
    }

    def cons(symbol: str = '', **_kw: object) -> pd.DataFrame:
        lab = name_to_label.get(str(symbol).strip())
        if not lab:
            logger.warning('新浪概念：未找到板块节点 symbol=%s', symbol)
            return pd.DataFrame()
        detail = ak.stock_sector_detail(sector=lab)
        return _sina_cons_to_em_shape(detail)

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


INDUSTRY_PROVIDER_CHAIN = (sina_industry_pair, eastmoney_industry_pair)
CONCEPT_PROVIDER_CHAIN = (sina_concept_pair, eastmoney_concept_pair)
