from __future__ import annotations

import asyncio
import logging
import time
from uuid import uuid4

from fastapi import WebSocket

from app.database import SessionLocal
from app.services.analysis_service import AnalysisService
from app.services.market_service import MarketService
from app.services.zsxq_service import ZsxqService


logger = logging.getLogger(__name__)

SYNC_TYPES = ('all', 'market', 'sectors', 'zsxq', 'enrichment')


def execute_market_sync(payload: dict, report_progress) -> dict:
    db = SessionLocal()
    try:
        service = MarketService(db)
        report_progress('stock_master', 20, '正在同步股票基础信息...')
        stock_master = service.sync_stock_master()
        report_progress('market', 70, '正在同步当日K线行情...')
        market = service.sync_market_snapshot(limit=max(int(payload.get('top_n', 50)), 200))
        return {'ok': True, 'stock_master': stock_master, 'market': market}
    finally:
        db.close()


def execute_sectors_sync(payload: dict, report_progress) -> dict:
    db = SessionLocal()
    try:
        service = AnalysisService(db)
        report_progress('catalog', 10, '正在检查板块目录...')
        service.ensure_sector_catalog()
        report_progress('mapping', 40, '正在同步东方财富板块成分并重建映射...')
        mapping = service.rebuild_sector_mappings(
            days=max(int(payload.get('days', 7)), 7),
            tushare_full_refresh=bool(payload.get('tushare_full_refresh', payload.get('akshare_full_refresh', False))),
        )
        return {'ok': True, 'mapping': mapping}
    finally:
        db.close()


def execute_zsxq_sync(payload: dict, report_progress) -> dict:
    db = SessionLocal()
    try:
        report_progress('zsxq', 30, '正在同步知识星球话题...')
        result = ZsxqService(db).sync_topics(days=int(payload.get('days', 7)))
        return {'ok': True, 'zsxq': result}
    finally:
        db.close()


def _execute_enrichment_inline(db, payload: dict, report_progress) -> dict:
    """在已有 session 内执行增强数据同步（供 sync_all 调用）。"""
    from app.services.enrichment_service import EnrichmentService
    svc = EnrichmentService(db)

    report_progress('valuation', 47, '正在同步估值数据...')
    valuation = svc.sync_valuation()

    report_progress('fund_flow', 51, '正在同步资金流向...')
    fund_flow = svc.sync_fund_flow(days=int(payload.get('days', 5)))

    report_progress('hot_signals', 54, '正在同步热点信号...')
    hot_signals = svc.sync_hot_signals()

    report_progress('northbound', 57, '正在同步北向资金...')
    northbound = svc.sync_northbound()

    report_progress('industry', 60, '正在同步行业排名...')
    industry = svc.sync_industry_ranking()

    return {'valuation': valuation, 'fund_flow': fund_flow, 'hot_signals': hot_signals,
            'northbound': northbound, 'industry': industry}


def execute_enrichment_sync(payload: dict, report_progress) -> dict:
    db = SessionLocal()
    try:
        return _execute_enrichment_inline(db, payload, report_progress)
    finally:
        db.close()


def execute_sync_all(payload: dict, report_progress) -> dict:
    db = SessionLocal()
    try:
        market_service = MarketService(db)
        zsxq_service = ZsxqService(db)
        analysis_service = AnalysisService(db)

        report_progress('stock_master', 10, '正在同步股票基础信息...')
        stock_master = market_service.sync_stock_master()

        report_progress('market', 25, '正在同步当日K线行情...')
        market = market_service.sync_market_snapshot(limit=max(int(payload.get('top_n', 50)), 200))

        report_progress('enrichment', 45, '正在同步增强数据（估值/资金流/热点）...')
        enrichment = _execute_enrichment_inline(db, payload, report_progress)

        report_progress('zsxq', 65, '正在同步知识星球数据...')
        zsxq = zsxq_service.sync_topics(days=int(payload.get('days', 7)))

        report_progress('mapping', 85, '正在重建板块映射...')
        mapping = analysis_service.rebuild_sector_mappings(
            days=max(int(payload.get('days', 7)), 7),
            tushare_full_refresh=bool(payload.get('tushare_full_refresh', payload.get('akshare_full_refresh', False))),
        )

        return {
            'ok': True,
            'stock_master': stock_master,
            'market': market,
            'enrichment': enrichment,
            'zsxq': zsxq,
            'mapping': mapping,
        }
    finally:
        db.close()


def execute_sync_by_type(sync_type: str, payload: dict, report_progress) -> dict:
    if sync_type == 'market':
        return execute_market_sync(payload, report_progress)
    if sync_type == 'sectors':
        return execute_sectors_sync(payload, report_progress)
    if sync_type == 'zsxq':
        return execute_zsxq_sync(payload, report_progress)
    if sync_type == 'enrichment':
        return execute_enrichment_sync(payload, report_progress)
    if sync_type == 'all':
        return execute_sync_all(payload, report_progress)
    raise ValueError(f'未知同步类型: {sync_type}')


class DataSyncTaskManager:
    def __init__(self) -> None:
        self.tasks: dict[str, dict] = {}
        self.connections: dict[str, set[WebSocket]] = {}
        self.lock = asyncio.Lock()
        self.active_task_ids: dict[str, str] = {}

    @staticmethod
    def is_active(task: dict | None) -> bool:
        if task is None:
            return False
        return task.get('status') in {'pending', 'running'}

    def get(self, task_id: str) -> dict | None:
        return self.tasks.get(task_id)

    def get_active_task(self, sync_type: str) -> dict | None:
        task_id = self.active_task_ids.get(sync_type)
        if not task_id:
            return None
        task = self.tasks.get(task_id)
        if self.is_active(task):
            return task
        return None

    def get_task_snapshot(self, sync_type: str) -> dict | None:
        task = self.get_active_task(sync_type)
        if task is None:
            return None
        return {
            'task_id': task['task_id'],
            'sync_type': task.get('sync_type', sync_type),
            'status': task['status'],
            'stage': task['stage'],
            'progress': task['progress'],
            'message': task['message'],
            'error': task['error'],
        }

    async def create(self, sync_type: str, payload: dict) -> tuple[dict, bool]:
        if sync_type not in SYNC_TYPES:
            raise ValueError(f'未知同步类型: {sync_type}')

        async with self.lock:
            active_task = self.get_active_task(sync_type)
            if active_task is not None:
                logger.info(
                    '复用进行中的同步任务: sync_type=%s task_id=%s status=%s',
                    sync_type,
                    active_task['task_id'],
                    active_task['status'],
                )
                return active_task, True

            task_id = f'sync_{sync_type}_{uuid4().hex}'
            task = {
                'task_id': task_id,
                'sync_type': sync_type,
                'status': 'pending',
                'stage': 'queued',
                'progress': 0,
                'message': '同步任务已创建，等待执行。',
                'payload': payload,
                'result': None,
                'error': None,
            }
            self.tasks[task_id] = task
            self.active_task_ids[sync_type] = task_id
            logger.info('创建同步任务: sync_type=%s task_id=%s payload=%s', sync_type, task_id, payload)
            asyncio.create_task(self.run(sync_type, task_id, payload))
            return task, False

    async def connect(self, task_id: str, websocket: WebSocket) -> bool:
        task = self.get(task_id)
        if task is None:
            return False
        await websocket.accept()
        self.connections.setdefault(task_id, set()).add(websocket)
        await websocket.send_json(task)
        return True

    async def disconnect(self, task_id: str, websocket: WebSocket) -> None:
        sockets = self.connections.get(task_id)
        if not sockets:
            return
        sockets.discard(websocket)
        if not sockets:
            self.connections.pop(task_id, None)

    async def publish(self, task_id: str) -> None:
        task = self.get(task_id)
        if task is None:
            return
        sockets = list(self.connections.get(task_id, set()))
        stale: list[WebSocket] = []
        for websocket in sockets:
            try:
                await websocket.send_json(task)
            except Exception:
                stale.append(websocket)
        for websocket in stale:
            await self.disconnect(task_id, websocket)

    async def clear_active_task(self, sync_type: str, task_id: str) -> None:
        async with self.lock:
            if self.active_task_ids.get(sync_type) == task_id:
                self.active_task_ids.pop(sync_type, None)

    async def set_state(
        self,
        task_id: str,
        *,
        status: str,
        stage: str | None = None,
        progress: int | None = None,
        message: str | None = None,
        result: dict | None = None,
        error: str | None = None,
    ) -> None:
        task = self.get(task_id)
        if task is None:
            return
        sync_type = task.get('sync_type', 'all')
        task['status'] = status
        if stage is not None:
            task['stage'] = stage
        if progress is not None:
            task['progress'] = progress
        if message is not None:
            task['message'] = message
        task['result'] = result
        task['error'] = error
        logger.info(
            '同步任务状态更新: sync_type=%s task_id=%s status=%s stage=%s progress=%s message=%s error=%s',
            sync_type,
            task_id,
            task['status'],
            task.get('stage'),
            task.get('progress'),
            task.get('message'),
            task.get('error'),
        )
        await self.publish(task_id)
        if status in {'completed', 'failed'}:
            await self.clear_active_task(sync_type, task_id)

    async def run(self, sync_type: str, task_id: str, payload: dict) -> None:
        loop = asyncio.get_running_loop()
        started_at = time.time()

        def report_progress(stage: str, progress: int, message: str) -> None:
            asyncio.run_coroutine_threadsafe(
                self.set_state(
                    task_id,
                    status='running',
                    stage=stage,
                    progress=progress,
                    message=message,
                ),
                loop,
            )

        await self.set_state(
            task_id,
            status='running',
            stage='starting',
            progress=5,
            message='开始执行同步任务...',
            error=None,
        )
        try:
            result = await asyncio.to_thread(execute_sync_by_type, sync_type, payload, report_progress)
        except Exception as exc:
            logger.exception('同步任务执行失败: sync_type=%s task_id=%s', sync_type, task_id)
            await self.set_state(
                task_id,
                status='failed',
                stage='failed',
                message='同步失败。',
                error=str(exc),
            )
            return
        logger.info('同步任务执行完成: sync_type=%s task_id=%s elapsed=%.2fs', sync_type, task_id, time.time() - started_at)
        await self.set_state(
            task_id,
            status='completed',
            stage='completed',
            progress=100,
            message='同步完成。',
            result=result,
            error=None,
        )
