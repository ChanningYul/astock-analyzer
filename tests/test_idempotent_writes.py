from __future__ import annotations

import unittest
from datetime import date
from pathlib import Path
import tempfile

import pandas as pd
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import MarketBar, ResearchItem, Sector, StockProfile, StockSector, ZsxqGroup
from app.services.analysis_service import AnalysisService
from app.services.market_service import MarketService
from app.services.zsxq_service import ZsxqService


class IdempotentWriteTests(unittest.TestCase):
    def setUp(self) -> None:
        engine = create_engine('sqlite:///:memory:', future=True)
        Base.metadata.create_all(engine)
        self.Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    def _run_sector_pending_profile_scenario(self, session) -> None:
        service = AnalysisService(session)
        service._stock_profile_sync_cache = {}
        try:
            first = Sector(sector_id='industry_a', name='行业A', sector_type='industry', source='test')
            second = Sector(sector_id='industry_b', name='行业B', sector_type='industry', source='test')
            session.add_all([first, second])
            session.flush()

            cons_df = pd.DataFrame([{'代码': '200488', '名称': 'ST晨鸣B'}])

            def cons_loader(symbol: str) -> pd.DataFrame:
                return cons_df

            service._sync_single_sector_board(first, '行业A', 'industry', source='akshare_industry', cons_loader=cons_loader)
            service._sync_single_sector_board(second, '行业B', 'industry', source='akshare_industry', cons_loader=cons_loader)
            session.commit()

            profile_count = session.scalar(select(func.count()).select_from(StockProfile))
            mapping_count = session.scalar(select(func.count()).select_from(StockSector))
            self.assertEqual(profile_count, 1)
            self.assertEqual(mapping_count, 2)
        finally:
            del service._stock_profile_sync_cache

    def test_sector_sync_reuses_pending_stock_profile_across_boards(self) -> None:
        session = self.Session()
        try:
            self._run_sector_pending_profile_scenario(session)
        finally:
            session.close()

    def test_sector_sync_reuses_pending_stock_profile_with_duckdb(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / 'idempotent.duckdb'
            engine = create_engine(f'duckdb:///{db_path}', future=True)
            Base.metadata.create_all(engine)
            Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
            session = Session()
            try:
                self._run_sector_pending_profile_scenario(session)
            finally:
                session.close()
                engine.dispose()

    def test_market_helpers_reuse_pending_profile_and_bar(self) -> None:
        session = self.Session()
        service = MarketService(session)
        profile_cache: dict[str, StockProfile] = {}
        bar_cache: dict[str, MarketBar] = {}

        first_profile = service._get_or_create_stock_profile('000001', profile_cache)
        second_profile = service._get_or_create_stock_profile('000001', profile_cache)
        first_bar = service._get_or_create_market_bar('bar_000001_2026-05-09_1d', bar_cache)
        second_bar = service._get_or_create_market_bar('bar_000001_2026-05-09_1d', bar_cache)
        session.commit()

        self.assertIs(first_profile, second_profile)
        self.assertIs(first_bar, second_bar)
        self.assertEqual(session.scalar(select(func.count()).select_from(StockProfile)), 1)
        self.assertEqual(session.scalar(select(func.count()).select_from(MarketBar)), 1)
        session.close()

    def test_market_helper_falls_back_to_unique_bar_key(self) -> None:
        session = self.Session()
        service = MarketService(session)
        existing = MarketBar(bar_id='legacy_bar_id', stock_code='000001', trade_date=date(2026, 5, 9), interval='1d')
        session.add(existing)
        session.flush()

        bar = service._get_or_create_market_bar('bar_000001_2026-05-09_1d')
        session.commit()

        self.assertIs(bar, existing)
        self.assertEqual(session.scalar(select(func.count()).select_from(MarketBar)), 1)
        session.close()

    def test_zsxq_helpers_reuse_pending_group_and_topic(self) -> None:
        session = self.Session()
        service = ZsxqService(session)
        service._research_item_sync_cache = {}
        try:
            first_group = service._get_or_create_group(123)
            second_group = service._get_or_create_group(123)
            first_item = service._get_or_create_research_item('zsxq_456', '456')
            second_item = service._get_or_create_research_item('zsxq_456', '456')
            session.commit()

            self.assertIs(first_group, second_group)
            self.assertIs(first_item, second_item)
            self.assertEqual(session.scalar(select(func.count()).select_from(ZsxqGroup)), 1)
            self.assertEqual(session.scalar(select(func.count()).select_from(ResearchItem)), 1)
        finally:
            del service._research_item_sync_cache
            session.close()

    def test_zsxq_research_helper_falls_back_to_unique_source_item_id(self) -> None:
        session = self.Session()
        service = ZsxqService(session)
        existing = ResearchItem(item_id='legacy_topic_id', source='zsxq', source_item_id='456')
        session.add(existing)
        session.flush()

        item = service._get_or_create_research_item('zsxq_456', '456')
        session.commit()

        self.assertIs(item, existing)
        self.assertEqual(session.scalar(select(func.count()).select_from(ResearchItem)), 1)
        session.close()


if __name__ == '__main__':
    unittest.main()
