from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import BigInteger, Boolean, Date, DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class SyncSetting(Base):
    __tablename__ = 'sync_settings'

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default='')
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class ZsxqGroup(Base):
    __tablename__ = 'zsxq_groups'

    group_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(String(200), default='')
    group_type: Mapped[str] = mapped_column(String(50), default='')
    weight: Mapped[int] = mapped_column(Integer, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    member_count: Mapped[int] = mapped_column(Integer, default=0)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class StockProfile(Base):
    __tablename__ = 'stock_profiles'

    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), default='')
    industry: Mapped[str] = mapped_column(String(120), default='')
    intro: Mapped[str] = mapped_column(Text, default='')
    exchange: Mapped[str] = mapped_column(String(20), default='A')
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Sector(Base):
    __tablename__ = 'sectors'

    sector_id: Mapped[str] = mapped_column(String(50), primary_key=True)
    sector_type: Mapped[str] = mapped_column(String(20), default='concept')
    name: Mapped[str] = mapped_column(String(120), unique=True)
    description: Mapped[str] = mapped_column(Text, default='')
    source: Mapped[str] = mapped_column(String(50), default='seed')
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    #: 最近一次从行情数据源拉取该板块成分股并完成写入的时间；用于增量同步
    akshare_cons_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class StockSector(Base):
    __tablename__ = 'stock_sector_map'
    __table_args__ = (UniqueConstraint('stock_code', 'sector_id', 'source', name='uq_stock_sector_source'),)

    mapping_id: Mapped[str] = mapped_column(String(60), primary_key=True)
    stock_code: Mapped[str] = mapped_column(String(20), index=True)
    sector_id: Mapped[str] = mapped_column(String(50), index=True)
    relation_type: Mapped[str] = mapped_column(String(20), default='concept')
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(50), default='topic_classifier')
    rationale: Mapped[str] = mapped_column(Text, default='')
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class MarketBar(Base):
    __tablename__ = 'market_bars'
    __table_args__ = (UniqueConstraint('stock_code', 'trade_date', 'interval', name='uq_stock_bar'),)

    bar_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    stock_code: Mapped[str] = mapped_column(String(20), index=True)
    stock_name: Mapped[str] = mapped_column(String(100), default='')
    trade_date: Mapped[date] = mapped_column(Date, index=True)
    interval: Mapped[str] = mapped_column(String(10), default='1d')
    open_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    close_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    high_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    low_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume: Mapped[float | None] = mapped_column(Float, nullable=True)
    amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    pct_change: Mapped[float | None] = mapped_column(Float, nullable=True)
    rank_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(50), default='akshare')
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ResearchItem(Base):
    __tablename__ = 'research_items'

    item_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    source: Mapped[str] = mapped_column(String(30), index=True)
    source_item_id: Mapped[str] = mapped_column(String(60), unique=True)
    group_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    group_name: Mapped[str] = mapped_column(String(200), default='')
    title: Mapped[str] = mapped_column(String(255), default='')
    content: Mapped[str] = mapped_column(Text, default='')
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    stock_codes: Mapped[str] = mapped_column(Text, default='')
    raw_json: Mapped[str] = mapped_column(Text, default='')
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class StockAnalysis(Base):
    __tablename__ = 'stock_analysis'
    __table_args__ = (UniqueConstraint('stock_code', 'trade_date', name='uq_stock_analysis_date'),)

    analysis_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    stock_code: Mapped[str] = mapped_column(String(20), index=True)
    stock_name: Mapped[str] = mapped_column(String(100), default='')
    trade_date: Mapped[date] = mapped_column(Date, index=True)
    sector_name: Mapped[str] = mapped_column(String(120), default='')
    pct_change: Mapped[float | None] = mapped_column(Float, nullable=True)
    summary: Mapped[str] = mapped_column(Text, default='')
    llm_analysis: Mapped[str] = mapped_column(Text, default='')
    catalyst: Mapped[str] = mapped_column(Text, default='')
    risk_hint: Mapped[str] = mapped_column(Text, default='')
    source_refs: Mapped[str] = mapped_column(Text, default='')
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class StockValuation(Base):
    __tablename__ = 'stock_valuations'
    __table_args__ = (UniqueConstraint('code', 'trade_date', name='uq_stock_valuation_date'),)

    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), default='')
    pe_ttm: Mapped[float | None] = mapped_column(Float, nullable=True)
    pb: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_market_cap: Mapped[float | None] = mapped_column(Float, nullable=True)
    float_market_cap: Mapped[float | None] = mapped_column(Float, nullable=True)
    turnover_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    limit_up_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    limit_down_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    close_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(30), default='tencent')
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class FundFlow(Base):
    __tablename__ = 'fund_flows'
    __table_args__ = (UniqueConstraint('stock_code', 'trade_date', name='uq_fund_flow_date'),)

    flow_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    stock_code: Mapped[str] = mapped_column(String(20), index=True)
    trade_date: Mapped[date] = mapped_column(Date, index=True)
    main_net: Mapped[float | None] = mapped_column(Float, nullable=True)
    large_net: Mapped[float | None] = mapped_column(Float, nullable=True)
    medium_net: Mapped[float | None] = mapped_column(Float, nullable=True)
    small_net: Mapped[float | None] = mapped_column(Float, nullable=True)
    super_large_net: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(30), default='eastmoney')
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class HotStockSignal(Base):
    __tablename__ = 'hot_stock_signals'
    __table_args__ = (UniqueConstraint('stock_code', 'trade_date', name='uq_hot_signal_date'),)

    signal_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    stock_code: Mapped[str] = mapped_column(String(20), index=True)
    stock_name: Mapped[str] = mapped_column(String(100), default='')
    trade_date: Mapped[str] = mapped_column(String(20), index=True)
    reason_tags: Mapped[str] = mapped_column(Text, default='')
    close_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    pct_change: Mapped[float | None] = mapped_column(Float, nullable=True)
    turnover_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(30), default='ths')
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class NorthboundFlow(Base):
    __tablename__ = 'northbound_flows'
    __table_args__ = (UniqueConstraint('trade_date', 'minute', name='uq_northbound_min'),)

    flow_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    trade_date: Mapped[str] = mapped_column(String(20), index=True)
    minute: Mapped[str] = mapped_column(String(10))
    hgt_net: Mapped[float | None] = mapped_column(Float, nullable=True)
    sgt_net: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(30), default='ths')
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class IndustryRanking(Base):
    __tablename__ = 'industry_rankings'

    ranking_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, index=True)
    name: Mapped[str] = mapped_column(String(120))
    code: Mapped[str] = mapped_column(String(20), default='')
    pct_change: Mapped[float | None] = mapped_column(Float, nullable=True)
    rise_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fall_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    main_net: Mapped[float | None] = mapped_column(Float, nullable=True)
    lead_stock: Mapped[str] = mapped_column(String(100), default='')
    lead_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(30), default='eastmoney')
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AuthSession(Base):
    __tablename__ = 'auth_sessions'

    session_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    session_type: Mapped[str] = mapped_column(String(30), default='zsxq_qr')
    qr_content: Mapped[str] = mapped_column(Text, default='')
    login_url: Mapped[str] = mapped_column(String(500), default='')
    status: Mapped[str] = mapped_column(String(30), default='pending')
    token_preview: Mapped[str] = mapped_column(String(50), default='')
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
