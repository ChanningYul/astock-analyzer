from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
import hashlib
import logging

from app.akshare_request_patch import apply_akshare_request_patch

apply_akshare_request_patch()

import pandas as pd
from sqlalchemy import delete, desc, func, select
from sqlalchemy.orm import Session

from app.board_sector_fetch import CONCEPT_PROVIDER_CHAIN, INDUSTRY_PROVIDER_CHAIN, resolve_board_pair
from app.config import settings
from app.models import MarketBar, NewsItem, ResearchItem, Sector, StockAnalysis, StockProfile, StockSector, ZsxqGroup
from app.services.common import join_codes, make_id, parse_datetime, split_codes, utc_now
from fetchers.news_fetcher import get_stock_news
from interpreters.llm_interpreter import stock_interpret
from sectors.classifier import SECTOR_EMOJI, classify_topics


logger = logging.getLogger(__name__)


SECTOR_TYPES = {
    '能源金属': 'industry',
    '小金属': 'industry',
    '化工': 'industry',
    '绿电': 'industry',
    '电力设备': 'industry',
}


class AnalysisService:
    def __init__(self, session: Session):
        self.session = session

    @staticmethod
    def _normalize_code(raw_code: str) -> str:
        text = str(raw_code).strip().lower()
        for prefix in ('sh', 'sz', 'bj'):
            if text.startswith(prefix):
                text = text[len(prefix):]
        return text.zfill(6)

    def _get_or_create_stock_profile(self, code: str) -> StockProfile:
        cache = getattr(self, '_stock_profile_sync_cache', None)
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

    def _get_or_create_stock_analysis(self, code: str, trade_date: date) -> StockAnalysis:
        analysis_id = f'analysis_{code}_{trade_date.isoformat()}'
        cache = getattr(self, '_stock_analysis_sync_cache', None)
        if cache is not None and analysis_id in cache:
            return cache[analysis_id]

        analysis = self.session.get(StockAnalysis, analysis_id)
        if analysis is None:
            analysis = self.session.execute(
                select(StockAnalysis).where(
                    StockAnalysis.stock_code == code,
                    StockAnalysis.trade_date == trade_date,
                )
            ).scalar_one_or_none()
        if analysis is None:
            analysis = next(
                (obj for obj in self.session.new if isinstance(obj, StockAnalysis) and obj.analysis_id == analysis_id),
                None,
            )
        if analysis is None:
            analysis = StockAnalysis(analysis_id=analysis_id, stock_code=code, trade_date=trade_date)
            self.session.add(analysis)
        if cache is not None:
            cache[analysis_id] = analysis
        return analysis

    def ensure_sector_catalog(self) -> None:
        created = 0
        for name in SECTOR_EMOJI:
            sector = self.session.get(Sector, name)
            if sector is None:
                sector = Sector(
                    sector_id=name,
                    name=name,
                    sector_type=SECTOR_TYPES.get(name, 'concept'),
                    description=f'{name}主题板块',
                    source='seed',
                )
                self.session.add(sector)
                created += 1
        self.session.commit()
        logger.info('板块目录检查完成: created=%s total_seed=%s', created, len(SECTOR_EMOJI))

    @staticmethod
    def _make_sector_id(name: str, sector_type: str) -> str:
        digest = hashlib.md5(f'{sector_type}:{name}'.encode('utf-8')).hexdigest()[:24]
        return f'{sector_type}_{digest}'

    def _upsert_sector(self, name: str, sector_type: str, *, source: str, description: str = '') -> Sector:
        # 同一事务内未 flush 的 Sector 不会被 SELECT 看到；AkShare 列表也可能含重复板块名。
        cache = getattr(self, '_sector_sync_cache', None)
        sector: Sector | None = None
        if cache is not None:
            sector = cache.get(name)
        if sector is None:
            sector = self.session.execute(select(Sector).where(Sector.name == name)).scalar_one_or_none()
        if sector is None:
            sector = next(
                (obj for obj in self.session.new if isinstance(obj, Sector) and obj.name == name),
                None,
            )
        if sector is None:
            sector = Sector(
                sector_id=self._make_sector_id(name, sector_type),
                name=name,
                sector_type=sector_type,
                description=description or f'{name}板块',
                source=source,
            )
            self.session.add(sector)
            if cache is not None:
                cache[name] = sector
            return sector
        if cache is not None:
            cache[name] = sector
        if not sector.description and description:
            sector.description = description
        if sector.source in {'seed', 'classifier'}:
            sector.source = source
        if sector_type == 'industry' and sector.sector_type != 'industry':
            sector.sector_type = 'industry'
        return sector

    @staticmethod
    def _extract_board_names(board_df: pd.DataFrame) -> list[str]:
        if board_df is None or board_df.empty:
            return []
        for column in ('板块名称', '名称', 'name'):
            if column in board_df.columns:
                return [str(item).strip() for item in board_df[column].tolist() if str(item).strip()]
        return []

    @staticmethod
    def _concept_board_pct_map(board_df: pd.DataFrame) -> dict[str, float]:
        """东方财富概念板块列表中的涨跌幅，用于主概念板块的「热度」排序。"""
        if board_df is None or board_df.empty:
            return {}
        name_col = None
        for column in ('板块名称', '名称', 'name'):
            if column in board_df.columns:
                name_col = column
                break
        if name_col is None:
            return {}
        pct_col = None
        for column in board_df.columns:
            if column == '涨跌幅' or '涨跌幅' in str(column):
                pct_col = column
                break
        if pct_col is None:
            return {}
        out: dict[str, float] = {}
        for _, row in board_df.iterrows():
            name = str(row.get(name_col, '')).strip()
            if not name:
                continue
            raw = row.get(pct_col)
            val = pd.to_numeric(raw, errors='coerce')
            out[name] = float(val) if val is not None and not pd.isna(val) else 0.0
        return out

    @staticmethod
    def _akshare_sector_ttl(ttl_hours: float | None) -> timedelta:
        hours = settings.akshare_sector_ttl_hours if ttl_hours is None else ttl_hours
        if hours <= 0:
            return timedelta(0)
        return timedelta(hours=hours)

    @staticmethod
    def _should_refresh_akshare_board(sector: Sector, *, force_full: bool, ttl: timedelta) -> bool:
        if force_full:
            return True
        if sector.akshare_cons_synced_at is None:
            return True
        if ttl.total_seconds() <= 0:
            return True
        return utc_now() - sector.akshare_cons_synced_at > ttl

    def _count_akshare_members(self, sector_id: str, source: str) -> int:
        n = self.session.scalar(
            select(func.count())
            .select_from(StockSector)
            .where(StockSector.sector_id == sector_id, StockSector.source == source),
        )
        return int(n or 0)

    def _delete_stale_akshare_board_mappings(self, source: str, keep_names: set[str]) -> int:
        """东财下线的板块：删除本地该 source 下对应映射。"""
        rows = self.session.execute(
            select(Sector.sector_id, Sector.name)
            .join(StockSector, StockSector.sector_id == Sector.sector_id)
            .where(StockSector.source == source)
            .distinct(),
        ).all()
        removed = 0
        for sector_id, name in rows:
            if name in keep_names:
                continue
            res = self.session.execute(
                delete(StockSector).where(StockSector.sector_id == sector_id, StockSector.source == source),
            )
            if res.rowcount is not None and res.rowcount >= 0:
                removed += res.rowcount
        return removed

    def _sync_single_sector_board(
        self,
        sector: Sector,
        board_name: str,
        sector_type: str,
        *,
        source: str,
        cons_loader,
    ) -> tuple[int, int]:
        logger.info('开始同步板块成分股: type=%s board=%s source=%s', sector_type, board_name, source)
        self.session.execute(
            delete(StockSector).where(StockSector.sector_id == sector.sector_id, StockSector.source == source),
        )
        cons_df = cons_loader(symbol=board_name)
        if cons_df is None or cons_df.empty:
            logger.info('板块成分股为空: type=%s board=%s', sector_type, board_name)
            sector.akshare_cons_synced_at = utc_now()
            return 1, 0

        code_col = '代码' if '代码' in cons_df.columns else 'code'
        name_col = '名称' if '名称' in cons_df.columns else 'name'
        if code_col not in cons_df.columns:
            logger.info('板块成分股缺少代码列: type=%s board=%s cols=%s', sector_type, board_name, list(cons_df.columns))
            sector.akshare_cons_synced_at = utc_now()
            return 1, 0

        work = cons_df[[code_col, name_col]].copy() if name_col in cons_df.columns else cons_df[[code_col]].copy()
        if name_col not in work.columns:
            work[name_col] = ''
        work['code_norm'] = work[code_col].map(lambda v: self._normalize_code(v) if pd.notna(v) else '')
        work = work[work['code_norm'].str.match(r'^\d{6}$', na=False)]
        work = work.drop_duplicates(subset=['code_norm'], keep='first')
        work[name_col] = work[name_col].fillna('').astype(str).str.strip()
        pairs: list[tuple[str, str]] = list(zip(work['code_norm'].tolist(), work[name_col].tolist()))
        if not pairs:
            logger.info('板块成分股无有效代码: type=%s board=%s', sector_type, board_name)
            sector.akshare_cons_synced_at = utc_now()
            return 1, 0

        codes = [p[0] for p in pairs]
        profile_by_code: dict[str, StockProfile] = {}
        chunk_size = 1500
        for i in range(0, len(codes), chunk_size):
            chunk = codes[i : i + chunk_size]
            for row in self.session.execute(select(StockProfile).where(StockProfile.code.in_(chunk))).scalars().all():
                profile_by_code[row.code] = row

        now = utc_now()
        for code, stock_name in pairs:
            profile = profile_by_code.get(code)
            if profile is None:
                profile = self._get_or_create_stock_profile(code)
            profile_by_code[code] = profile
            if stock_name:
                profile.name = stock_name
            if sector_type == 'industry' and board_name:
                profile.industry = board_name

        rationale = f'AkShare {sector_type}板块成分股'
        mapping_rows = [
            {
                'mapping_id': make_id('sector'),
                'stock_code': code,
                'sector_id': sector.sector_id,
                'relation_type': sector_type,
                'is_primary': False,
                'source': source,
                'rationale': rationale,
                'confidence': 1.0,
                'updated_at': now,
            }
            for code, _ in pairs
        ]
        self.session.bulk_insert_mappings(StockSector, mapping_rows)

        sector.akshare_cons_synced_at = now
        inserted = len(mapping_rows)
        logger.info('板块成分股同步完成: type=%s board=%s members=%s', sector_type, board_name, inserted)
        return 1, inserted

    def sync_akshare_sector_mappings(
        self,
        *,
        force_full: bool = False,
        ttl_hours: float | None = None,
    ) -> dict:
        logger.info('开始同步 AkShare 板块映射 force_full=%s', force_full)
        ttl = self._akshare_sector_ttl(ttl_hours)

        stats = {
            'industry_sectors': 0,
            'industry_mappings': 0,
            'concept_sectors': 0,
            'concept_mappings': 0,
            'failed_boards': 0,
            'skipped_boards': 0,
            'refreshed_boards': 0,
            'stale_mapping_rows_removed': 0,
        }
        board_specs = [
            ('industry', 'akshare_industry', INDUSTRY_PROVIDER_CHAIN),
            ('concept', 'akshare_concept', CONCEPT_PROVIDER_CHAIN),
        ]

        concept_pct_by_name: dict[str, float] = {}
        concept_size_by_name: dict[str, int] = {}
        self._sector_sync_cache: dict[str, Sector] = {}
        self._stock_profile_sync_cache: dict[str, StockProfile] = {}

        try:
            for sector_type, source, provider_chain in board_specs:
                logger.info('开始获取板块列表: type=%s source=%s', sector_type, source)
                board_df, cons_loader, _ = resolve_board_pair(
                    list(provider_chain),
                    sector_type=sector_type,
                )
                board_names = self._extract_board_names(board_df)
                board_names = list(dict.fromkeys(board_names))
                keep = {name for name in board_names if name}
                if sector_type == 'concept':
                    concept_pct_by_name = self._concept_board_pct_map(board_df)
                logger.info('板块列表获取完成: type=%s count=%s', sector_type, len(board_names))

                stale_removed = self._delete_stale_akshare_board_mappings(source, keep)
                stats['stale_mapping_rows_removed'] += stale_removed

                for board_name in board_names:
                    if not board_name:
                        continue
                    try:
                        sector = self._upsert_sector(
                            board_name,
                            sector_type,
                            source=source,
                            description=f'AkShare同步{sector_type}板块 {board_name}',
                        )
                        if not self._should_refresh_akshare_board(sector, force_full=force_full, ttl=ttl):
                            stats['skipped_boards'] += 1
                            if sector_type == 'concept':
                                concept_size_by_name[board_name] = self._count_akshare_members(sector.sector_id, source)
                            continue

                        sector_count, mapping_count = self._sync_single_sector_board(
                            sector,
                            board_name,
                            sector_type,
                            source=source,
                            cons_loader=cons_loader,
                        )
                        stats['refreshed_boards'] += 1
                        stats[f'{sector_type}_sectors'] += sector_count
                        stats[f'{sector_type}_mappings'] += mapping_count
                        if sector_type == 'concept':
                            concept_size_by_name[board_name] = mapping_count
                    except Exception:
                        stats['failed_boards'] += 1
                        logger.exception('AkShare 板块同步失败: type=%s board=%s', sector_type, board_name)

            self.session.flush()
            self._mark_akshare_concept_primary(
                concept_pct_by_name=concept_pct_by_name,
                concept_size_by_name=concept_size_by_name,
            )
            self._mark_akshare_industry_primary()
            logger.info('AkShare 板块映射同步完成: %s', stats)
            return stats
        finally:
            del self._sector_sync_cache
            del self._stock_profile_sync_cache

    def _mark_akshare_concept_primary(
        self,
        *,
        concept_pct_by_name: dict[str, float],
        concept_size_by_name: dict[str, int],
        gainer_limit: int = 120,
    ) -> None:
        """在 AkShare 多概念并存时选定主概念：涨幅榜交集 > 板块涨跌幅 > 成分股数量 > 名称稳定排序。"""
        sector_members: dict[str, set[str]] = defaultdict(set)
        rows = self.session.execute(
            select(StockSector.stock_code, StockSector.sector_id).where(StockSector.source == 'akshare_concept')
        ).all()
        for code, sector_id in rows:
            sector_members[sector_id].add(code)

        gainer_set: set[str] = set()
        trade_date_row = self.session.execute(
            select(MarketBar.trade_date).distinct().order_by(desc(MarketBar.trade_date)).limit(1)
        ).first()
        if trade_date_row:
            td = trade_date_row[0]
            codes = self.session.execute(
                select(MarketBar.stock_code)
                .where(MarketBar.trade_date == td)
                .order_by(desc(MarketBar.pct_change))
                .limit(gainer_limit)
            ).scalars().all()
            gainer_set = set(codes)

        by_stock: dict[str, list[tuple[StockSector, Sector]]] = defaultdict(list)
        mappings = self.session.execute(
            select(StockSector, Sector)
            .join(Sector, Sector.sector_id == StockSector.sector_id)
            .where(StockSector.source == 'akshare_concept')
            .order_by(StockSector.stock_code, Sector.name)
        ).all()
        for mapping, sector in mappings:
            by_stock[mapping.stock_code].append((mapping, sector))

        for stock_code, candidates in by_stock.items():
            if len(candidates) == 1:
                candidates[0][0].is_primary = True
                continue

            def sort_key(item: tuple[StockSector, Sector]) -> tuple:
                _, sector = item
                members = sector_members.get(sector.sector_id, set())
                overlap = len(members & gainer_set) if gainer_set else 0
                pct = concept_pct_by_name.get(sector.name, 0.0)
                size = concept_size_by_name.get(sector.name, len(members))
                # 涨幅榜交集优先，其次板块当日热度，再次成分股规模（更偏主流概念），最后名称
                return (-overlap, -pct, -size, sector.name)

            ordered = sorted(candidates, key=sort_key)
            ordered[0][0].is_primary = True
            for m, _ in ordered[1:]:
                m.is_primary = False

    def _mark_akshare_industry_primary(self) -> None:
        """每只票至多一个 AkShare 行业主映射（按板块名称序稳定选取）。"""
        mappings = self.session.execute(
            select(StockSector, Sector)
            .join(Sector, Sector.sector_id == StockSector.sector_id)
            .where(StockSector.source == 'akshare_industry')
            .order_by(StockSector.stock_code, Sector.name)
        ).all()
        chosen: set[str] = set()
        for mapping, _sector in mappings:
            if mapping.stock_code not in chosen:
                mapping.is_primary = True
                chosen.add(mapping.stock_code)
            else:
                mapping.is_primary = False

    def rebuild_sector_mappings(self, days: int = 14, *, akshare_full_refresh: bool = False) -> dict:
        logger.info('开始重建板块映射: days=%s akshare_full_refresh=%s', days, akshare_full_refresh)
        self.ensure_sector_catalog()
        akshare_result = self.sync_akshare_sector_mappings(force_full=akshare_full_refresh)
        profiles = self.session.execute(select(StockProfile)).scalars().all()
        if not profiles:
            logger.info('重建板块映射结束: 无股票基础信息')
            self.session.commit()
            return {'count': 0, 'akshare': akshare_result}
        stock_df = pd.DataFrame([{'code': item.code, 'name': item.name} for item in profiles if item.name])
        if stock_df.empty:
            logger.info('重建板块映射结束: 可用股票名称为空')
            self.session.commit()
            return {'count': 0, 'akshare': akshare_result}

        cutoff = utc_now() - timedelta(days=days)
        items = self.session.execute(
            select(ResearchItem).where(ResearchItem.published_at >= cutoff).order_by(desc(ResearchItem.published_at))
        ).scalars().all()
        if not items:
            logger.info('重建板块映射结束: 最近 %s 天无投研数据', days)
            self.session.commit()
            return {'count': 0, 'akshare': akshare_result}
        weights = {item.group_id: item.weight for item in self.session.execute(select(ZsxqGroup)).scalars().all()}
        topics = [{'text': item.content, 'weight': weights.get(item.group_id, 1)} for item in items if item.content]
        logger.info('板块映射输入统计: profiles=%s topics=%s weighted_groups=%s', len(stock_df), len(topics), len(weights))
        results = classify_topics(topics, stock_df)

        self.session.execute(delete(StockSector).where(StockSector.source == 'topic_classifier'))
        inserts = 0
        top_by_stock: dict[str, tuple[str, float]] = {}
        seen_topic_mappings: set[tuple[str, str, str]] = set()
        for result in results:
            sector = self.session.get(Sector, result.name)
            if sector is None:
                sector = Sector(sector_id=result.name, name=result.name, sector_type='concept', source='classifier')
                self.session.add(sector)
            for stock in result.stocks:
                mapping_key = (stock.code, sector.sector_id, 'topic_classifier')
                if mapping_key in seen_topic_mappings:
                    continue
                seen_topic_mappings.add(mapping_key)
                confidence = round(stock.weight / max(result.total_mentions, 1), 4)
                mapping = StockSector(
                    mapping_id=make_id('sector'),
                    stock_code=stock.code,
                    sector_id=sector.sector_id,
                    relation_type=sector.sector_type,
                    is_primary=False,
                    source='topic_classifier',
                    rationale='、'.join(stock.mentions[:5]),
                    confidence=confidence,
                )
                self.session.add(mapping)
                inserts += 1
                best = top_by_stock.get(stock.code)
                if best is None or confidence > best[1]:
                    top_by_stock[stock.code] = (sector.sector_id, confidence)
        self.session.flush()

        mappings = self.session.execute(select(StockSector).where(StockSector.source == 'topic_classifier')).scalars().all()
        for mapping in mappings:
            best = top_by_stock.get(mapping.stock_code)
            mapping.is_primary = bool(best and best[0] == mapping.sector_id)
        self.session.commit()
        logger.info('重建板块映射完成: inserts=%s sectors=%s', inserts, len(results))
        return {'count': inserts, 'sectors': len(results), 'akshare': akshare_result}

    def _research_map(self, days: int = 7) -> dict[str, list[dict]]:
        cutoff = utc_now() - timedelta(days=days)
        items = self.session.execute(
            select(ResearchItem).where(ResearchItem.published_at >= cutoff).order_by(desc(ResearchItem.published_at))
        ).scalars().all()
        result: dict[str, list[dict]] = defaultdict(list)
        for item in items:
            for code in split_codes(item.stock_codes):
                result[code].append(
                    {
                        'text': item.content,
                        'created_at': item.published_at.isoformat() if item.published_at else '',
                        'group_name': item.group_name,
                    }
                )
        return result

    def _sector_context(self) -> tuple[dict[str, str], dict[str, list[str]]]:
        rows = self.session.execute(
            select(StockSector.stock_code, Sector.name, StockSector.source, StockSector.relation_type)
            .join(Sector, Sector.sector_id == StockSector.sector_id)
            .where(StockSector.is_primary.is_(True))
        ).all()
        priority_map = {
            ('topic_classifier', 'concept'): 300,
            ('akshare_concept', 'concept'): 200,
            ('akshare_industry', 'industry'): 100,
        }
        primary_sector_ranked: dict[str, tuple[str, int]] = {}
        for code, name, source, relation_type in rows:
            priority = priority_map.get((source, relation_type), 0)
            current = primary_sector_ranked.get(code)
            if current is None or priority > current[1]:
                primary_sector_ranked[code] = (name, priority)
        primary_sector = {code: value[0] for code, value in primary_sector_ranked.items()}
        peers: dict[str, list[str]] = defaultdict(list)
        sector_to_codes: dict[str, list[str]] = defaultdict(list)
        for code, name in primary_sector.items():
            sector_to_codes[name].append(code)
        profiles = {item.code: item.name for item in self.session.execute(select(StockProfile)).scalars().all()}
        for _, codes in sector_to_codes.items():
            names = [profiles.get(code, code) for code in codes]
            for code in codes:
                peers[code] = [name for name in names if name != profiles.get(code, code)][:5]
        return primary_sector, peers

    def _sync_news(self, code: str, days: int = 3) -> None:
        logger.info('开始同步个股新闻: code=%s days=%s', code, days)
        try:
            news_df = get_stock_news(code, days=days)
        except Exception:
            logger.exception('个股新闻同步失败: code=%s', code)
            return
        if news_df is None or news_df.empty:
            logger.info('个股新闻同步结束: code=%s 无新增新闻', code)
            return
        inserted = 0
        seen_news_keys: set[tuple[str, str, datetime | None]] = set()
        for _, row in news_df.head(5).iterrows():
            published_at = None
            raw_date = row.get('date')
            if raw_date:
                try:
                    published_at = datetime.fromisoformat(f'{raw_date}T00:00:00')
                except ValueError:
                    published_at = None
            title = str(row.get('title', ''))[:255]
            news_key = (code, title, published_at)
            if news_key in seen_news_keys:
                continue
            seen_news_keys.add(news_key)
            exists = self.session.execute(
                select(NewsItem).where(
                    NewsItem.stock_code == code,
                    NewsItem.title == title,
                    NewsItem.published_at == published_at,
                )
            ).scalar_one_or_none()
            if exists is not None:
                continue
            news = NewsItem(
                news_id=make_id('news'),
                stock_code=code,
                title=title,
                content=str(row.get('content', '')),
                published_at=published_at,
                source='东方财富',
                url=str(row.get('url', '')),
                raw_json=row.to_json(force_ascii=False),
            )
            self.session.add(news)
            inserted += 1
        logger.info('个股新闻同步完成: code=%s inserted=%s fetched=%s', code, inserted, len(news_df))

    def _fallback_summary(self, code: str, name: str, pct_change: float | None, sector_name: str, posts: list[dict]) -> tuple[str, str, str]:
        move = f'{pct_change:.2f}%' if pct_change is not None else '暂无'
        catalyst = posts[0]['text'][:80].replace("\n", ' ') if posts else f'{sector_name or "市场情绪"}相关热度抬升'
        summary = f'{name}({code}) 当日涨跌幅 {move}，近期社区讨论与{sector_name or "市场热点"}联动明显。'
        risk = '需关注题材轮动、追高回撤及社区信息滞后风险。'
        return summary, catalyst, risk

    def run_analysis(self, days: int = 7, top_n: int = 50, use_llm: bool = True) -> dict:
        logger.info('开始执行异动分析: days=%s top_n=%s use_llm=%s', days, top_n, use_llm)
        trade_date_row = self.session.execute(
            select(MarketBar.trade_date).distinct().order_by(desc(MarketBar.trade_date)).limit(1)
        ).first()
        if not trade_date_row:
            logger.info('异动分析结束: 无交易日数据')
            return {'count': 0, 'trade_date': None}
        trade_date = trade_date_row[0]
        bars = self.session.execute(
            select(MarketBar).where(MarketBar.trade_date == trade_date).order_by(desc(MarketBar.pct_change)).limit(top_n)
        ).scalars().all()
        if not bars:
            logger.info('异动分析结束: trade_date=%s 无行情数据', trade_date.isoformat())
            return {'count': 0, 'trade_date': trade_date.isoformat()}

        gainers_df = pd.DataFrame(
            [{'code': bar.stock_code, 'name': bar.stock_name, 'price': bar.close_price, 'pct_change': bar.pct_change} for bar in bars]
        )
        research_map = self._research_map(days=days)
        primary_sector, peers_map = self._sector_context()
        logger.info('异动分析输入统计: trade_date=%s bars=%s research_codes=%s sector_codes=%s', trade_date.isoformat(), len(bars), len(research_map), len(primary_sector))
        count = 0
        self._stock_analysis_sync_cache: dict[str, StockAnalysis] = {}
        for index, bar in enumerate(bars, start=1):
            posts = research_map.get(bar.stock_code, [])
            sector_name = primary_sector.get(bar.stock_code, '')
            llm_text = ''
            logger.info(
                '分析股票进度: %s/%s code=%s name=%s posts=%s sector=%s use_llm=%s',
                index,
                len(bars),
                bar.stock_code,
                bar.stock_name,
                len(posts),
                sector_name,
                use_llm,
            )
            if use_llm:
                try:
                    llm_text = stock_interpret(
                        bar.stock_code,
                        bar.stock_name,
                        posts,
                        gainers_df,
                        sector_name=sector_name,
                        sector_peers=peers_map.get(bar.stock_code, []),
                    )
                    logger.info('LLM 解读完成: code=%s has_result=%s', bar.stock_code, bool(llm_text))
                except Exception:
                    logger.exception('LLM 解读失败: code=%s', bar.stock_code)
                    llm_text = ''
            summary, catalyst, risk = self._fallback_summary(
                bar.stock_code,
                bar.stock_name,
                bar.pct_change,
                sector_name,
                posts,
            )
            analysis = self._get_or_create_stock_analysis(bar.stock_code, trade_date)
            analysis.stock_name = bar.stock_name
            analysis.sector_name = sector_name
            analysis.pct_change = bar.pct_change
            analysis.summary = summary
            analysis.llm_analysis = llm_text or summary
            analysis.catalyst = catalyst
            analysis.risk_hint = risk
            analysis.source_refs = join_codes([bar.stock_code])
            if index <= 20:
                self._sync_news(bar.stock_code)
            count += 1
        self.session.commit()
        del self._stock_analysis_sync_cache
        logger.info('异动分析完成: trade_date=%s count=%s', trade_date.isoformat(), count)
        return {'count': count, 'trade_date': trade_date.isoformat()}

    def analyze_stock(
        self,
        code: str,
        trade_date: str | None = None,
        *,
        days: int = 7,
        use_llm: bool = True,
        report_progress=None,
    ) -> dict:
        code = self._normalize_code(code)
        target_date = parse_datetime(trade_date).date() if trade_date else None
        if target_date is None:
            latest_trade_date_row = self.session.execute(
                select(MarketBar.trade_date).distinct().order_by(desc(MarketBar.trade_date)).limit(1)
            ).first()
            if not latest_trade_date_row:
                logger.warning('个股异动分析终止: code=%s 无可用交易日', code)
                raise ValueError('暂无可用交易日数据，无法执行异动分析。')
            target_date = latest_trade_date_row[0]

        logger.info(
            '开始执行单股异动分析: code=%s trade_date=%s days=%s use_llm=%s',
            code,
            target_date.isoformat(),
            days,
            use_llm,
        )
        if report_progress:
            report_progress('loading_context', 10, '正在准备个股分析上下文...')

        bar = self.session.execute(
            select(MarketBar).where(MarketBar.stock_code == code, MarketBar.trade_date == target_date)
        ).scalar_one_or_none()
        if bar is None:
            logger.warning('个股异动分析终止: code=%s trade_date=%s 无行情数据', code, target_date.isoformat())
            raise ValueError(f'未找到 {code} 在 {target_date.isoformat()} 的行情数据。')

        bars = self.session.execute(
            select(MarketBar).where(MarketBar.trade_date == target_date).order_by(desc(MarketBar.pct_change)).limit(50)
        ).scalars().all()
        gainers_df = pd.DataFrame(
            [{'code': item.stock_code, 'name': item.stock_name, 'price': item.close_price, 'pct_change': item.pct_change} for item in bars]
        )
        research_map = self._research_map(days=days)
        primary_sector, peers_map = self._sector_context()
        posts = research_map.get(code, [])
        sector_name = primary_sector.get(code, '')
        logger.info(
            '单股异动分析上下文准备完成: code=%s trade_date=%s posts=%s sector=%s gainers=%s',
            code,
            target_date.isoformat(),
            len(posts),
            sector_name,
            len(bars),
        )

        if report_progress:
            report_progress('syncing_news', 35, '正在同步相关新闻...')
        self._sync_news(code)

        summary, catalyst, risk = self._fallback_summary(
            code,
            bar.stock_name,
            bar.pct_change,
            sector_name,
            posts,
        )

        llm_text = ''
        if use_llm:
            if report_progress:
                report_progress('llm', 65, '正在调用 LLM 分析异动...')
            try:
                llm_text = stock_interpret(
                    code,
                    bar.stock_name,
                    posts,
                    gainers_df,
                    sector_name=sector_name,
                    sector_peers=peers_map.get(code, []),
                )
                logger.info('单股 LLM 解读完成: code=%s trade_date=%s has_result=%s', code, target_date.isoformat(), bool(llm_text))
            except Exception:
                logger.exception('单股 LLM 解读失败: code=%s trade_date=%s', code, target_date.isoformat())
                llm_text = ''
        else:
            logger.info('跳过单股 LLM 解读: code=%s trade_date=%s', code, target_date.isoformat())

        if report_progress:
            report_progress('persisting', 90, '正在保存异动分析结果...')

        analysis = self._get_or_create_stock_analysis(code, target_date)
        created = analysis.created_at is None

        analysis.stock_name = bar.stock_name
        analysis.sector_name = sector_name
        analysis.pct_change = bar.pct_change
        analysis.summary = summary
        analysis.llm_analysis = llm_text or summary
        analysis.catalyst = catalyst
        analysis.risk_hint = risk
        analysis.source_refs = join_codes([code])
        self.session.commit()
        logger.info(
            '单股异动分析完成: code=%s trade_date=%s created=%s llm_ready=%s',
            code,
            target_date.isoformat(),
            created,
            bool(llm_text),
        )
        return {
            'ok': True,
            'code': code,
            'trade_date': target_date.isoformat(),
            'created': created,
            'llm_ready': bool(llm_text),
            'used_fallback': not bool(llm_text),
        }
