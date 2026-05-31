"""增强数据同步服务：估值/资金流/热点/北向/行业排名。"""
from __future__ import annotations

import logging
from datetime import date, datetime

from sqlalchemy.orm import Session

from app.models import (
    FundFlow,
    HotStockSignal,
    IndustryRanking,
    NorthboundFlow,
    StockValuation,
)
from app.services.common import make_id
from fetchers._common import normalize_code
from fetchers.eastmoney_fetcher import get_industry_ranking, get_individual_fund_flow
from fetchers.ths_fetcher import get_hot_stocks, get_northbound_realtime
from fetchers.tencent_fetcher import get_quote_batch

logger = logging.getLogger(__name__)


def _to_float(val) -> float | None:
    if val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


class EnrichmentService:
    def __init__(self, session: Session):
        self.session = session

    def sync_valuation(self, codes: list[str] | None = None) -> dict:
        """同步估值数据（PE/PB/市值）from 腾讯财经。"""
        if codes is None:
            from fetchers.akshare_fetcher import get_stock_list
            df = get_stock_list()
            if df.empty:
                return {"synced": 0, "error": "no stock list"}
            codes = df["code"].tolist()

        synced = 0
        errors = 0
        batch_size = 500

        for i in range(0, len(codes), batch_size):
            batch = codes[i:i + batch_size]
            quotes = get_quote_batch(batch)
            for code, q in quotes.items():
                code = normalize_code(code)
                trade_dt = date.today()
                existing = self.session.get(StockValuation, (code, trade_dt))
                if existing is None:
                    existing = StockValuation(code=code, trade_date=trade_dt)
                    self.session.add(existing)
                existing.name = q.get("name", existing.name or "")
                existing.pe_ttm = _to_float(q.get("pe_ttm"))
                existing.pb = _to_float(q.get("pb"))
                existing.total_market_cap = _to_float(q.get("total_market_cap"))
                existing.float_market_cap = _to_float(q.get("float_market_cap"))
                existing.turnover_rate = _to_float(q.get("turnover_rate"))
                existing.limit_up_price = _to_float(q.get("limit_up_price"))
                existing.limit_down_price = _to_float(q.get("limit_down_price"))
                existing.close_price = _to_float(q.get("close_price"))
                existing.source = "tencent"
                existing.updated_at = datetime.utcnow()
                synced += 1

            self.session.flush()

        self.session.commit()
        logger.info("估值同步完成: %d/%d", synced, len(codes))
        return {"synced": synced, "errors": errors}

    def sync_fund_flow(self, codes: list[str] | None = None, days: int = 5) -> dict:
        """同步个股资金流向 from 东财 push2。"""
        if codes is None:
            from fetchers.akshare_fetcher import get_daily_snapshot
            snap = get_daily_snapshot(limit=200)
            if snap.empty:
                return {"synced": 0, "error": "no snapshot"}
            codes = snap["code"].tolist()

        synced = 0
        for code in codes:
            code = normalize_code(code)
            try:
                df = get_individual_fund_flow(code, days=days)
                if df.empty:
                    continue
                for _, row in df.iterrows():
                    trade_dt = row.get("trade_date", "")
                    if isinstance(trade_dt, str) and len(trade_dt) >= 10:
                        trade_dt = trade_dt[:10]
                    flow_id = make_id("ff")
                    from sqlalchemy import select
                    stmt = select(FundFlow).where(
                        FundFlow.stock_code == code,
                        FundFlow.trade_date == trade_dt,
                    )
                    existing = self.session.execute(stmt).scalar_one_or_none()
                    if existing is None:
                        existing = FundFlow(flow_id=flow_id, stock_code=code, trade_date=trade_dt)
                        self.session.add(existing)
                    existing.main_net = _to_float(row.get("main_net"))
                    existing.large_net = _to_float(row.get("large_net"))
                    existing.medium_net = _to_float(row.get("medium_net"))
                    existing.small_net = _to_float(row.get("small_net"))
                    existing.super_large_net = _to_float(row.get("super_large_net"))
                    existing.source = "eastmoney"
                    synced += 1
                self.session.flush()
            except Exception:
                logger.warning("资金流同步失败: %s", code, exc_info=True)
                continue

        self.session.commit()
        logger.info("资金流同步完成: %d 条", synced)
        return {"synced": synced}

    def sync_hot_signals(self, trade_date: str | None = None) -> dict:
        """同步热点信号 from 同花顺。"""
        dt = trade_date or date.today().strftime("%Y%m%d")
        df = get_hot_stocks(dt)
        if df.empty:
            return {"synced": 0}

        synced = 0
        for _, row in df.iterrows():
            code = normalize_code(row.get("stock_code", ""))
            signal_id = make_id("hs")
            from sqlalchemy import select
            stmt = select(HotStockSignal).where(
                HotStockSignal.stock_code == code,
                HotStockSignal.trade_date == dt,
            )
            existing = self.session.execute(stmt).scalar_one_or_none()
            if existing is None:
                existing = HotStockSignal(signal_id=signal_id, stock_code=code, trade_date=dt)
                self.session.add(existing)
            existing.stock_name = row.get("name", "")
            existing.reason_tags = row.get("reason_tags", "")
            existing.close_price = _to_float(row.get("close_price"))
            existing.pct_change = _to_float(row.get("pct_change"))
            existing.turnover_rate = _to_float(row.get("turnover_rate"))
            existing.amount = _to_float(row.get("amount"))
            existing.source = "ths"
            synced += 1

        self.session.commit()
        logger.info("热点信号同步完成: %d 条", synced)
        return {"synced": synced, "date": dt}

    def sync_northbound(self, trade_date: str | None = None) -> dict:
        """同步北向资金 from 同花顺。"""
        df = get_northbound_realtime()
        if df.empty:
            return {"synced": 0}

        trade_dt = trade_date or date.today().isoformat()
        synced = 0
        for _, row in df.iterrows():
            minute = str(row.get("minute", ""))
            flow_id = make_id("nb")
            from sqlalchemy import select
            stmt = select(NorthboundFlow).where(
                NorthboundFlow.trade_date == trade_dt,
                NorthboundFlow.minute == minute,
            )
            existing = self.session.execute(stmt).scalar_one_or_none()
            if existing is None:
                existing = NorthboundFlow(flow_id=flow_id, trade_date=trade_dt, minute=minute)
                self.session.add(existing)
            existing.hgt_net = _to_float(row.get("hgt_net"))
            existing.sgt_net = _to_float(row.get("sgt_net"))
            existing.source = "ths"
            synced += 1

        self.session.commit()
        logger.info("北向资金同步完成: %d 条", synced)
        return {"synced": synced, "date": trade_dt}

    def sync_industry_ranking(self) -> dict:
        """同步行业板块排名 from 东财。"""
        df = get_industry_ranking()
        if df.empty:
            return {"synced": 0}

        trade_dt = date.today()
        synced = 0
        for _, row in df.iterrows():
            ranking_id = make_id("ir")
            from sqlalchemy import select
            stmt = select(IndustryRanking).where(
                IndustryRanking.trade_date == trade_dt,
                IndustryRanking.name == row.get("name", ""),
            )
            existing = self.session.execute(stmt).scalar_one_or_none()
            if existing is None:
                existing = IndustryRanking(ranking_id=ranking_id, trade_date=trade_dt)
                self.session.add(existing)
            existing.name = row.get("name", "")
            existing.code = row.get("code", "")
            existing.pct_change = _to_float(row.get("pct_change"))
            existing.rise_count = row.get("rise_count")
            existing.fall_count = row.get("fall_count")
            existing.main_net = _to_float(row.get("main_net"))
            existing.lead_stock = row.get("lead_stock", "")
            existing.lead_pct = _to_float(row.get("lead_pct"))
            existing.source = "eastmoney"
            synced += 1

        self.session.commit()
        logger.info("行业排名同步完成: %d 条", synced)
        return {"synced": synced}

    def get_valuation(self, code: str) -> dict | None:
        code = normalize_code(code)
        from sqlalchemy import select
        stmt = select(StockValuation).where(StockValuation.code == code).order_by(StockValuation.trade_date.desc())
        return self.session.execute(stmt).scalar_one_or_none()

    def get_fund_flow(self, code: str, days: int = 5) -> list[dict]:
        code = normalize_code(code)
        from sqlalchemy import select
        stmt = select(FundFlow).where(FundFlow.stock_code == code).order_by(FundFlow.trade_date.desc()).limit(days)
        rows = self.session.execute(stmt).scalars().all()
        return [{"trade_date": str(r.trade_date), "main_net": r.main_net, "large_net": r.large_net,
                 "medium_net": r.medium_net, "small_net": r.small_net} for r in rows]

    def get_hot_signals(self, trade_date: str | None = None) -> list[dict]:
        from sqlalchemy import select
        stmt = select(HotStockSignal)
        if trade_date:
            stmt = stmt.where(HotStockSignal.trade_date == trade_date)
        stmt = stmt.order_by(HotStockSignal.pct_change.desc()).limit(50)
        rows = self.session.execute(stmt).scalars().all()
        return [{"stock_code": r.stock_code, "stock_name": r.stock_name, "reason_tags": r.reason_tags,
                 "pct_change": r.pct_change, "close_price": r.close_price} for r in rows]

    def get_northbound(self, trade_date: str | None = None) -> list[dict]:
        from sqlalchemy import select
        stmt = select(NorthboundFlow)
        if trade_date:
            stmt = stmt.where(NorthboundFlow.trade_date == trade_date)
        stmt = stmt.order_by(NorthboundFlow.minute)
        rows = self.session.execute(stmt).scalars().all()
        return [{"minute": r.minute, "hgt_net": r.hgt_net, "sgt_net": r.sgt_net} for r in rows]

    def get_industry_rankings(self, trade_date: str | None = None) -> list[dict]:
        from sqlalchemy import select
        stmt = select(IndustryRanking)
        if trade_date:
            stmt = stmt.where(IndustryRanking.trade_date == trade_date)
        stmt = stmt.order_by(IndustryRanking.pct_change.desc())
        rows = self.session.execute(stmt).scalars().all()
        return [{"name": r.name, "pct_change": r.pct_change, "rise_count": r.rise_count,
                 "fall_count": r.fall_count, "lead_stock": r.lead_stock} for r in rows]
