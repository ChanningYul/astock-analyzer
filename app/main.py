from __future__ import annotations

from fastapi import Depends, FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db, init_db
from app.models import MarketBar, ResearchItem, Sector, StockAnalysis, ZsxqGroup
from app.schemas import GroupConfigRequest, SyncRequest, TokenUpdateRequest
from app.services.analysis_service import AnalysisService
from app.services.market_service import MarketService
from app.services.zsxq_service import ZsxqService


app = FastAPI(title='AStock Analyzer API', version='2.0.0')
app.add_middleware(
    CORSMiddleware,
    allow_origins=['*'],
    allow_credentials=True,
    allow_methods=['*'],
    allow_headers=['*'],
)


@app.on_event('startup')
def on_startup() -> None:
    init_db()
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        AnalysisService(db).ensure_sector_catalog()
    finally:
        db.close()


@app.get('/api/health')
def health() -> dict:
    return {'ok': True}


@app.get('/api/dashboard')
def dashboard(db: Session = Depends(get_db)) -> dict:
    zsxq_service = ZsxqService(db)
    market_service = MarketService(db)
    latest_trade_date = market_service.get_latest_trade_date()
    stock_count = db.execute(select(func.count(MarketBar.bar_id))).scalar() or 0
    topic_count = db.execute(select(func.count(ResearchItem.item_id))).scalar() or 0
    analysis_count = db.execute(select(func.count(StockAnalysis.analysis_id))).scalar() or 0
    sectors = db.execute(select(Sector.name).order_by(Sector.name)).all()
    groups = db.execute(select(func.count(ZsxqGroup.group_id))).scalar() or 0
    return {
        'trade_dates': market_service.list_trade_dates(),
        'latest_trade_date': latest_trade_date.isoformat() if latest_trade_date else None,
        'stats': {
            'market_bars': stock_count,
            'research_items': topic_count,
            'analysis_items': analysis_count,
            'groups': groups,
        },
        'auth': zsxq_service.get_status(),
        'sectors': [row[0] for row in sectors],
    }


@app.get('/api/zsxq/status')
def zsxq_status(db: Session = Depends(get_db)) -> dict:
    return ZsxqService(db).get_status()


@app.post('/api/zsxq/token')
def update_token(payload: TokenUpdateRequest, db: Session = Depends(get_db)) -> dict:
    service = ZsxqService(db)
    service.set_token(payload.token)
    return {'ok': True, 'status': service.get_status()}


@app.post('/api/zsxq/login/qrcode')
def create_login_qrcode(db: Session = Depends(get_db)) -> dict:
    return ZsxqService(db).create_login_session()


@app.get('/api/zsxq/groups')
def list_groups(db: Session = Depends(get_db)) -> dict:
    return {'items': ZsxqService(db).list_groups()}


@app.post('/api/zsxq/groups/refresh')
def refresh_groups(db: Session = Depends(get_db)) -> dict:
    items = ZsxqService(db).refresh_groups_from_api()
    return {'items': items}


@app.post('/api/zsxq/groups')
def save_groups(payload: GroupConfigRequest, db: Session = Depends(get_db)) -> dict:
    items = ZsxqService(db).save_group_configs([item.model_dump() for item in payload.groups])
    return {'items': items}


@app.post('/api/sync/market')
def sync_market(payload: SyncRequest, db: Session = Depends(get_db)) -> dict:
    service = MarketService(db)
    service.sync_stock_master()
    return {'ok': True, 'market': service.sync_market_snapshot(limit=max(payload.top_n, 200))}


@app.post('/api/sync/zsxq')
def sync_zsxq(payload: SyncRequest, db: Session = Depends(get_db)) -> dict:
    return {'ok': True, 'zsxq': ZsxqService(db).sync_topics(days=payload.days)}


@app.post('/api/sync/analysis')
def sync_analysis(payload: SyncRequest, db: Session = Depends(get_db)) -> dict:
    service = AnalysisService(db)
    mapping = service.rebuild_sector_mappings(days=max(payload.days, 7))
    analysis = service.run_analysis(days=payload.days, top_n=payload.top_n, use_llm=payload.use_llm)
    return {'ok': True, 'mapping': mapping, 'analysis': analysis}


@app.post('/api/sync/all')
def sync_all(payload: SyncRequest, db: Session = Depends(get_db)) -> dict:
    market_service = MarketService(db)
    zsxq_service = ZsxqService(db)
    analysis_service = AnalysisService(db)

    stock_master = market_service.sync_stock_master()
    market = market_service.sync_market_snapshot(limit=max(payload.top_n, 200))
    zsxq = zsxq_service.sync_topics(days=payload.days)
    mapping = analysis_service.rebuild_sector_mappings(days=max(payload.days, 7))
    analysis = analysis_service.run_analysis(days=payload.days, top_n=payload.top_n, use_llm=payload.use_llm)
    return {
        'ok': True,
        'stock_master': stock_master,
        'market': market,
        'zsxq': zsxq,
        'mapping': mapping,
        'analysis': analysis,
    }


@app.get('/api/trade-dates')
def trade_dates(db: Session = Depends(get_db)) -> dict:
    return {'items': MarketService(db).list_trade_dates()}


@app.get('/api/sectors')
def list_sectors(db: Session = Depends(get_db)) -> dict:
    items = db.execute(select(Sector).order_by(Sector.sector_type, Sector.name)).scalars().all()
    return {
        'items': [
            {
                'sector_id': item.sector_id,
                'name': item.name,
                'sector_type': item.sector_type,
                'description': item.description,
            }
            for item in items
        ]
    }


@app.get('/api/stocks')
def list_stocks(
    trade_date: str | None = Query(default=None),
    sector: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> dict:
    items = MarketService(db).list_ranked_stocks(trade_date=trade_date, sector=sector, limit=limit)
    return {'items': items}


@app.get('/api/stocks/{code}')
def stock_detail(code: str, trade_date: str | None = Query(default=None), db: Session = Depends(get_db)) -> dict:
    return MarketService(db).get_stock_detail(code, trade_date=trade_date)
