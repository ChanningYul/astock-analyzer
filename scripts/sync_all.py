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


def main() -> None:
    parser = argparse.ArgumentParser(description='同步 A 股市场、知识星球和分析结果')
    parser.add_argument('--days', type=int, default=7)
    parser.add_argument('--top-n', type=int, default=50)
    parser.add_argument('--no-llm', action='store_true')
    parser.add_argument('--akshare-full', action='store_true', help='全量刷新 AkShare 板块成分（忽略 TTL）')
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        market = MarketService(db)
        zsxq = ZsxqService(db)
        analysis = AnalysisService(db)
        analysis.ensure_sector_catalog()
        print(market.sync_stock_master())
        print(market.sync_market_snapshot(limit=max(args.top_n, 200)))
        print(zsxq.sync_topics(days=args.days))
        print(analysis.rebuild_sector_mappings(days=max(args.days, 7), akshare_full_refresh=args.akshare_full))
        print(analysis.run_analysis(days=args.days, top_n=args.top_n, use_llm=not args.no_llm))
    finally:
        db.close()


if __name__ == '__main__':
    main()
