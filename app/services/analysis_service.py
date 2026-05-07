from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
import logging

import pandas as pd
from sqlalchemy import delete, desc, select
from sqlalchemy.orm import Session

from app.models import MarketBar, NewsItem, ResearchItem, Sector, StockAnalysis, StockProfile, StockSector, ZsxqGroup
from app.services.common import join_codes, make_id, split_codes, utc_now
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

    def rebuild_sector_mappings(self, days: int = 14) -> dict:
        logger.info('开始重建板块映射: days=%s', days)
        self.ensure_sector_catalog()
        profiles = self.session.execute(select(StockProfile)).scalars().all()
        if not profiles:
            logger.info('重建板块映射结束: 无股票基础信息')
            return {'count': 0}
        stock_df = pd.DataFrame([{'code': item.code, 'name': item.name} for item in profiles if item.name])
        if stock_df.empty:
            logger.info('重建板块映射结束: 可用股票名称为空')
            return {'count': 0}

        cutoff = utc_now() - timedelta(days=days)
        items = self.session.execute(
            select(ResearchItem).where(ResearchItem.published_at >= cutoff).order_by(desc(ResearchItem.published_at))
        ).scalars().all()
        if not items:
            logger.info('重建板块映射结束: 最近 %s 天无投研数据', days)
            return {'count': 0}
        weights = {item.group_id: item.weight for item in self.session.execute(select(ZsxqGroup)).scalars().all()}
        topics = [{'text': item.content, 'weight': weights.get(item.group_id, 1)} for item in items if item.content]
        logger.info('板块映射输入统计: profiles=%s topics=%s weighted_groups=%s', len(stock_df), len(topics), len(weights))
        results = classify_topics(topics, stock_df)

        self.session.execute(delete(StockSector).where(StockSector.source == 'topic_classifier'))
        inserts = 0
        top_by_stock: dict[str, tuple[str, float]] = {}
        for result in results:
            sector = self.session.get(Sector, result.name)
            if sector is None:
                sector = Sector(sector_id=result.name, name=result.name, sector_type='concept', source='classifier')
                self.session.add(sector)
            for stock in result.stocks:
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
        return {'count': inserts, 'sectors': len(results)}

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
        primary_stmt = (
            select(StockSector.stock_code, Sector.name)
            .join(Sector, Sector.sector_id == StockSector.sector_id)
            .where(StockSector.is_primary.is_(True))
        )
        primary_sector = {code: name for code, name in self.session.execute(primary_stmt).all()}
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
        try:
            news_df = get_stock_news(code, days=days)
        except Exception:
            return
        if news_df is None or news_df.empty:
            return
        for _, row in news_df.head(5).iterrows():
            published_at = None
            raw_date = row.get('date')
            if raw_date:
                try:
                    published_at = datetime.fromisoformat(f'{raw_date}T00:00:00')
                except ValueError:
                    published_at = None
            exists = self.session.execute(
                select(NewsItem).where(
                    NewsItem.stock_code == code,
                    NewsItem.title == str(row.get('title', ''))[:255],
                    NewsItem.published_at == published_at,
                )
            ).scalar_one_or_none()
            if exists is not None:
                continue
            news = NewsItem(
                news_id=make_id('news'),
                stock_code=code,
                title=str(row.get('title', ''))[:255],
                content=str(row.get('content', '')),
                published_at=published_at,
                source='东方财富',
                url=str(row.get('url', '')),
                raw_json=row.to_json(force_ascii=False),
            )
            self.session.add(news)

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
            analysis_id = f'analysis_{bar.stock_code}_{trade_date.isoformat()}'
            analysis = self.session.get(StockAnalysis, analysis_id)
            if analysis is None:
                analysis = StockAnalysis(analysis_id=analysis_id, stock_code=bar.stock_code, trade_date=trade_date)
                self.session.add(analysis)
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
        logger.info('异动分析完成: trade_date=%s count=%s', trade_date.isoformat(), count)
        return {'count': count, 'trade_date': trade_date.isoformat()}
