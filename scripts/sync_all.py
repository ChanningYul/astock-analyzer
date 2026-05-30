from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.database import SessionLocal, init_db
from app.services.analysis_service import AnalysisService
from app.services.market_service import MarketService
from app.services.zsxq_service import ZsxqService


SYNC_TARGETS = ('market', 'sectors', 'zsxq', 'all')


def sync_market(db, *, top_n: int) -> None:
    market = MarketService(db)
    print(market.sync_stock_master())
    print(market.sync_market_snapshot(limit=max(top_n, 200)))


def sync_sectors(db, *, days: int, full_refresh: bool) -> None:
    analysis = AnalysisService(db)
    analysis.ensure_sector_catalog()
    print(
        analysis.rebuild_sector_mappings(
            days=max(days, 7),
            tushare_full_refresh=full_refresh,
        )
    )


def sync_zsxq(db, *, days: int) -> None:
    print(ZsxqService(db).sync_topics(days=days))


def sync_all(db, *, days: int, top_n: int, full_refresh: bool, use_llm: bool) -> None:
    sync_market(db, top_n=top_n)
    sync_zsxq(db, days=days)
    sync_sectors(db, days=days, full_refresh=full_refresh)
    analysis = AnalysisService(db)
    print(analysis.run_analysis(days=days, top_n=top_n, use_llm=use_llm))


def main() -> None:
    parser = argparse.ArgumentParser(description='同步 A 股市场、知识星球和分析结果')
    parser.add_argument('--days', type=int, default=7, help='知识星球/板块投研回溯天数')
    parser.add_argument('--top-n', type=int, default=50, help='K 线同步条数上限')
    parser.add_argument('--no-llm', action='store_true', help='全量同步时跳过 LLM 异动分析')
    parser.add_argument(
        '--only',
        choices=SYNC_TARGETS,
        default='all',
        help='仅执行指定同步流程：market=当日K线, sectors=板块, zsxq=知识星球, all=全部',
    )
    parser.add_argument(
        '--tushare-full',
        '--akshare-full',
        dest='tushare_full',
        action='store_true',
        help='全量刷新东方财富板块成分（AKShare，忽略 TTL）',
    )
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        if args.only == 'market':
            sync_market(db, top_n=args.top_n)
            return
        if args.only == 'sectors':
            sync_sectors(db, days=args.days, full_refresh=args.tushare_full)
            return
        if args.only == 'zsxq':
            sync_zsxq(db, days=args.days)
            return
        sync_all(
            db,
            days=args.days,
            top_n=args.top_n,
            full_refresh=args.tushare_full,
            use_llm=not args.no_llm,
        )
    finally:
        db.close()


if __name__ == '__main__':
    main()
