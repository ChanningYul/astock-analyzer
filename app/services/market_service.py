from __future__ import annotations

from datetime import date, datetime
import logging

import pandas as pd
from sqlalchemy import desc, func, or_, select
from sqlalchemy.orm import Session

from app.models import MarketBar, ResearchItem, Sector, StockAnalysis, StockProfile, StockSector
from app.services.common import make_id, parse_datetime, split_codes
from fetchers.akshare_fetcher import get_daily_snapshot, get_stock_list, get_stock_profile


logger = logging.getLogger(__name__)


class MarketService:
    def __init__(self, session: Session):
        self.session = session

    @staticmethod
    def _normalize_code(raw_code: str) -> str:
        text = str(raw_code).strip().lower()
        for prefix in ('sh', 'sz', 'bj'):
            if text.startswith(prefix):
                text = text[len(prefix):]
        return text.zfill(6)

    @staticmethod
    def _to_float(value):
        try:
            if value is None or value == '':
                return None
            return float(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _analysis_ready(analysis: StockAnalysis | None) -> bool:
        if analysis is None:
            return False
        if not analysis.llm_analysis:
            return False
        return analysis.llm_analysis.strip() != (analysis.summary or '').strip()

    def _get_or_create_stock_profile(self, code: str, cache: dict[str, StockProfile] | None = None) -> StockProfile:
        if cache is not None and code in cache:
            return cache[code]
        profile = self.session.get(StockProfile, code)
        if profile is None:
            profile = next(
                (obj for obj in self.session.new if isinstance(obj, StockProfile) and obj.code == code),
                None,
            )
        if profile is None:
            profile = StockProfile(code=code)
            self.session.add(profile)
        if cache is not None:
            cache[code] = profile
        return profile

    def _get_or_create_market_bar(self, bar_id: str, cache: dict[str, MarketBar] | None = None) -> MarketBar:
        if cache is not None and bar_id in cache:
            return cache[bar_id]
        parts = bar_id.removeprefix('bar_').rsplit('_', 2)
        stock_code = parts[0] if parts else ''
        trade_date = date.fromisoformat(parts[1]) if len(parts) > 1 else date.today()
        interval = parts[2] if len(parts) > 2 else '1d'
        bar = self.session.get(MarketBar, bar_id)
        if bar is None:
            bar = self.session.execute(
                select(MarketBar).where(
                    MarketBar.stock_code == stock_code,
                    MarketBar.trade_date == trade_date,
                    MarketBar.interval == interval,
                )
            ).scalar_one_or_none()
        if bar is None:
            bar = next(
                (obj for obj in self.session.new if isinstance(obj, MarketBar) and obj.bar_id == bar_id),
                None,
            )
        if bar is None:
            bar = MarketBar(bar_id=bar_id, stock_code=stock_code, trade_date=trade_date, interval=interval)
            self.session.add(bar)
        if cache is not None:
            cache[bar_id] = bar
        return bar

    def sync_stock_master(self, force_refresh: bool = False) -> dict:
        logger.info('开始同步股票基础信息: force_refresh=%s', force_refresh)
        df = get_stock_list(force_refresh=force_refresh)
        df = df.copy()
        df['code_norm'] = df['code'].apply(self._normalize_code)
        df = df.drop_duplicates(subset=['code_norm'], keep='first')
        profile_cache: dict[str, StockProfile] = {}
        count = 0
        for _, row in df.iterrows():
            code = row['code_norm']
            profile = self._get_or_create_stock_profile(code, profile_cache)
            profile.name = str(row.get('name', ''))
            count += 1
        self.session.commit()
        logger.info('股票基础信息同步完成: count=%s', count)
        return {'count': count}

    def sync_market_snapshot(self, limit: int = 200) -> dict:
        logger.info('开始同步行情快照: limit=%s', limit)
        raw = get_daily_snapshot(limit=limit)
        if raw is None or raw.empty:
            logger.warning('行情快照为空，跳过写入')
            return {'count': 0, 'trade_date': str(date.today())}
        raw = raw.copy()
        raw['pct_change'] = pd.to_numeric(raw.get('pct_change'), errors='coerce')
        raw['latest_price'] = pd.to_numeric(raw.get('latest_price'), errors='coerce')
        raw['open_price'] = pd.to_numeric(raw.get('open_price'), errors='coerce')
        raw['high_price'] = pd.to_numeric(raw.get('high_price'), errors='coerce')
        raw['low_price'] = pd.to_numeric(raw.get('low_price'), errors='coerce')
        raw['volume'] = pd.to_numeric(raw.get('volume'), errors='coerce')
        raw['amount'] = pd.to_numeric(raw.get('amount'), errors='coerce')
        raw['code'] = raw['code'].apply(self._normalize_code)
        raw['name'] = raw['name'].fillna('').astype(str)
        raw['industry'] = raw.get('industry', '').fillna('').astype(str)

        trade_date_value = raw['trade_date'].dropna().iloc[0] if 'trade_date' in raw.columns and raw['trade_date'].notna().any() else date.today()
        if isinstance(trade_date_value, datetime):
            trade_date = trade_date_value.date()
        elif hasattr(trade_date_value, 'date'):
            trade_date = trade_date_value.date()
        else:
            trade_date = parse_datetime(str(trade_date_value)).date()
        rows = raw.dropna(subset=['pct_change', 'code']).sort_values('pct_change', ascending=False)
        rows = rows.drop_duplicates(subset=['code'], keep='first').head(limit)
        profile_cache: dict[str, StockProfile] = {}
        bar_cache: dict[str, MarketBar] = {}
        count = 0
        for rank_no, (_, row) in enumerate(rows.iterrows(), start=1):
            code = row['code']
            profile = self._get_or_create_stock_profile(code, profile_cache)
            profile.name = row['name']
            if row.get('industry'):
                profile.industry = row['industry']

            bar_id = f'bar_{code}_{trade_date.isoformat()}_1d'
            bar = self._get_or_create_market_bar(bar_id, bar_cache)
            bar.stock_name = row['name']
            bar.open_price = self._to_float(row.get('open_price'))
            bar.close_price = self._to_float(row.get('latest_price'))
            bar.high_price = self._to_float(row.get('high_price'))
            bar.low_price = self._to_float(row.get('low_price'))
            bar.volume = self._to_float(row.get('volume'))
            bar.amount = self._to_float(row.get('amount'))
            bar.pct_change = self._to_float(row.get('pct_change'))
            bar.rank_no = rank_no
            bar.source = row.get('_source', 'akshare') or 'akshare'
            count += 1

        self.session.commit()
        logger.info('行情快照同步完成: raw_count=%s saved_count=%s trade_date=%s', len(raw), count, trade_date.isoformat())
        return {'count': count, 'trade_date': trade_date.isoformat()}

    def enrich_stock_profile(self, code: str) -> dict:
        code = self._normalize_code(code)
        profile = self._get_or_create_stock_profile(code)

        try:
            info = get_stock_profile(code)
        except Exception:
            self.session.commit()
            return {'code': code, 'name': profile.name, 'industry': profile.industry}

        if info:
            profile.name = info.get('name') or profile.name
            profile.industry = info.get('industry') or profile.industry
            profile.intro = info.get('intro') or profile.intro
        self.session.commit()
        return {'code': code, 'name': profile.name, 'industry': profile.industry}

    def list_trade_dates(self, limit: int = 20) -> list[str]:
        stmt = select(MarketBar.trade_date).distinct().order_by(desc(MarketBar.trade_date)).limit(limit)
        return [row[0].isoformat() for row in self.session.execute(stmt).all()]

    def get_latest_trade_date(self) -> date | None:
        stmt = select(MarketBar.trade_date).distinct().order_by(desc(MarketBar.trade_date)).limit(1)
        row = self.session.execute(stmt).first()
        return row[0] if row else None

    def _primary_sector_map(self) -> dict[str, str]:
        rows = self.session.execute(
            select(StockSector.stock_code, Sector.name, StockSector.source, StockSector.relation_type, StockSector.is_primary)
            .join(Sector, Sector.sector_id == StockSector.sector_id)
            .where(StockSector.is_primary.is_(True))
        ).all()
        result: dict[str, tuple[str, int]] = {}
        priority_map = {
            ('topic_classifier', 'concept'): 300,
            ('akshare_concept', 'concept'): 210,
            ('tushare_concept', 'concept'): 200,
            ('akshare_industry', 'industry'): 110,
            ('tushare_industry', 'industry'): 100,
        }
        for code, name, source, relation_type, _ in rows:
            priority = priority_map.get((source, relation_type), 0)
            current = result.get(code)
            if current is None or priority > current[1]:
                result[code] = (name, priority)
        return {code: value[0] for code, value in result.items()}

    def search_profiles(self, raw_query: str, *, limit: int = 30) -> list[dict]:
        text = str(raw_query or '').strip()
        if not text or len(text) > 64:
            return []
        cap = max(1, min(int(limit), 80))
        # 剔除 LIKE 通配字符，防止用户输入破坏模式
        safe = ''.join(ch for ch in text if ch not in ('%', '_', '\\'))
        if not safe.strip():
            return []
        needle = safe.strip().lower()

        clauses = [
            func.lower(StockProfile.name).like(f'%{needle}%'),
            StockProfile.code.like(f'%{needle}%'),
        ]
        digits_only = ''.join(ch for ch in text if ch.isdigit())
        if digits_only:
            code_norm = self._normalize_code(digits_only)
            clauses.append(StockProfile.code == code_norm)
            if len(code_norm) <= 8:
                clauses.append(StockProfile.code.like(f'%{code_norm}%'))

        stmt = (
            select(StockProfile.code, StockProfile.name)
            .where(or_(*clauses))
            .order_by(StockProfile.code)
            .limit(cap)
        )
        rows = self.session.execute(stmt).all()
        out = [{'code': r[0], 'name': r[1]} for r in rows]
        return out

    def list_ranked_stocks(self, trade_date: str | None = None, sector: str | None = None, limit: int = 100) -> list[dict]:
        target_date = parse_datetime(trade_date).date() if trade_date else self.get_latest_trade_date()
        if target_date is None:
            return []

        bars = self.session.execute(
            select(MarketBar).where(MarketBar.trade_date == target_date).order_by(desc(MarketBar.pct_change)).limit(limit)
        ).scalars().all()
        profiles = {item.code: item for item in self.session.execute(select(StockProfile)).scalars().all()}
        analyses = {
            item.stock_code: item
            for item in self.session.execute(select(StockAnalysis).where(StockAnalysis.trade_date == target_date)).scalars().all()
        }
        primary_sector = self._primary_sector_map()

        if sector:
            allowed = {code for code, name in primary_sector.items() if name == sector}
            bars = [bar for bar in bars if bar.stock_code in allowed]

        items = []
        for bar in bars:
            profile = profiles.get(bar.stock_code)
            analysis = analyses.get(bar.stock_code)
            items.append({
                'code': bar.stock_code,
                'name': bar.stock_name or (profile.name if profile else ''),
                'industry': profile.industry if profile else '',
                'concept': primary_sector.get(bar.stock_code, ''),
                'pct_change': bar.pct_change,
                'price': bar.close_price,
                'trade_date': target_date.isoformat(),
                'summary': analysis.summary if analysis else '',
                'llm_ready': self._analysis_ready(analysis),
            })
        return items

    def get_stock_detail(self, code: str, trade_date: str | None = None) -> dict:
        code = self._normalize_code(code)
        target_date = parse_datetime(trade_date).date() if trade_date else self.get_latest_trade_date()
        if target_date is None:
            target_date = date.today()

        bar = self.session.execute(
            select(MarketBar).where(MarketBar.stock_code == code, MarketBar.trade_date == target_date)
        ).scalar_one_or_none()
        profile = self.session.get(StockProfile, code)
        if profile and not profile.industry:
            self.enrich_stock_profile(code)
            profile = self.session.get(StockProfile, code)

        analysis = self.session.execute(
            select(StockAnalysis).where(StockAnalysis.stock_code == code, StockAnalysis.trade_date == target_date)
        ).scalar_one_or_none()
        sector_rows = self.session.execute(
            select(StockSector, Sector)
            .join(Sector, Sector.sector_id == StockSector.sector_id)
            .where(StockSector.stock_code == code)
            .order_by(desc(StockSector.is_primary), desc(StockSector.confidence))
        ).all()
        sectors = [
            {
                'name': sector.name,
                'type': sector.sector_type,
                'primary': mapping.is_primary,
                'source': mapping.source,
                'rationale': mapping.rationale,
            }
            for mapping, sector in sector_rows
        ]

        research = self.session.execute(
            select(ResearchItem)
            .where(ResearchItem.stock_codes.contains(code))
            .order_by(desc(ResearchItem.published_at))
            .limit(10)
        ).scalars().all()
        return {
            'code': code,
            'name': profile.name if profile else (bar.stock_name if bar else ''),
            'industry': profile.industry if profile else '',
            'intro': profile.intro if profile else '',
            'bar': {
                'trade_date': target_date.isoformat(),
                'price': bar.close_price if bar else None,
                'pct_change': bar.pct_change if bar else None,
                'open_price': bar.open_price if bar else None,
                'high_price': bar.high_price if bar else None,
                'low_price': bar.low_price if bar else None,
                'volume': bar.volume if bar else None,
                'amount': bar.amount if bar else None,
            },
            'analysis': {
                'summary': analysis.summary if analysis else '',
                'llm_analysis': analysis.llm_analysis if analysis else '',
                'catalyst': analysis.catalyst if analysis else '',
                'risk_hint': analysis.risk_hint if analysis else '',
                'source_refs': split_codes(analysis.source_refs) if analysis and analysis.source_refs else [],
                'ready': self._analysis_ready(analysis),
            },
            'sectors': sectors,
            'research_items': [
                {
                    'item_id': item.item_id,
                    'group_name': item.group_name,
                    'published_at': item.published_at.isoformat() if item.published_at else None,
                    'title': item.title,
                    'content': item.content,
                }
                for item in research
            ],
        }
