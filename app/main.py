from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from uuid import uuid4

from app.logging_config import configure_logging

configure_logging()

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import SessionLocal, get_db, init_db
from app.models import AuthSession, MarketBar, ResearchItem, Sector, StockAnalysis, ZsxqGroup
from app.schemas import GroupConfigRequest, SyncRequest, TokenUpdateRequest
from app.services.common import parse_datetime
from app.services.analysis_service import AnalysisService
from app.services.market_service import MarketService
from app.services.zsxq_service import ZsxqService


logger = logging.getLogger(__name__)


app = FastAPI(title='AStock Analyzer API', version='2.0.0')
app.add_middleware(
    CORSMiddleware,
    allow_origins=['*'],
    allow_credentials=True,
    allow_methods=['*'],
    allow_headers=['*'],
)


class SyncTaskManager:
    def __init__(self) -> None:
        self.tasks: dict[str, dict] = {}
        self.connections: dict[str, set[WebSocket]] = {}
        self.lock = asyncio.Lock()
        self.active_task_id: str | None = None

    def is_active(self, task: dict | None) -> bool:
        if task is None:
            return False
        return task.get('status') in {'pending', 'running'}

    def get_active_task(self) -> dict | None:
        if not self.active_task_id:
            return None
        task = self.tasks.get(self.active_task_id)
        if self.is_active(task):
            return task
        return None

    async def create(self, payload: SyncRequest) -> tuple[dict, bool]:
        async with self.lock:
            active_task = self.get_active_task()
            if active_task is not None:
                logger.info('复用进行中的同步任务: task_id=%s status=%s', active_task['task_id'], active_task['status'])
                return active_task, True

            task_id = f'sync_{uuid4().hex}'
            task = {
                'task_id': task_id,
                'status': 'pending',
                'stage': 'queued',
                'progress': 0,
                'message': '同步任务已创建，等待执行。',
                'payload': payload.model_dump(),
                'result': None,
                'error': None,
            }
            self.tasks[task_id] = task
            self.active_task_id = task_id
            logger.info('创建同步任务: task_id=%s payload=%s', task_id, payload.model_dump())
            asyncio.create_task(self.run(task_id, payload.model_dump()))
            return task, False

    def get(self, task_id: str) -> dict | None:
        return self.tasks.get(task_id)

    async def connect(self, task_id: str, websocket: WebSocket) -> bool:
        task = self.get(task_id)
        if task is None:
            return False
        await websocket.accept()
        self.connections.setdefault(task_id, set()).add(websocket)
        logger.info('WebSocket 已连接: task_id=%s connections=%s', task_id, len(self.connections.get(task_id, set())))
        await websocket.send_json(task)
        return True

    async def disconnect(self, task_id: str, websocket: WebSocket) -> None:
        sockets = self.connections.get(task_id)
        if not sockets:
            return
        sockets.discard(websocket)
        logger.info('WebSocket 已断开: task_id=%s remaining=%s', task_id, len(sockets))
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

    async def clear_active_task(self, task_id: str) -> None:
        async with self.lock:
            if self.active_task_id == task_id:
                self.active_task_id = None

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
            '同步任务状态更新: task_id=%s status=%s stage=%s progress=%s message=%s error=%s',
            task_id,
            task['status'],
            task.get('stage'),
            task.get('progress'),
            task.get('message'),
            task.get('error'),
        )
        await self.publish(task_id)
        if status in {'completed', 'failed'}:
            await self.clear_active_task(task_id)

    async def run(self, task_id: str, payload: dict) -> None:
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
            result = await asyncio.to_thread(execute_sync_all, payload, report_progress)
        except Exception as exc:
            logger.exception('同步任务执行失败: task_id=%s', task_id)
            await self.set_state(
                task_id,
                status='failed',
                stage='failed',
                message='同步失败。',
                error=str(exc),
            )
            return
        logger.info('同步任务执行完成: task_id=%s elapsed=%.2fs', task_id, time.time() - started_at)
        await self.set_state(
            task_id,
            status='completed',
            stage='completed',
            progress=100,
            message='同步完成。',
            result=result,
            error=None,
        )


class StockAnalysisTaskManager:
    def __init__(self) -> None:
        self.tasks: dict[str, dict] = {}
        self.connections: dict[str, set[WebSocket]] = {}
        self.lock = asyncio.Lock()
        self.active_task_ids: dict[str, str] = {}

    @staticmethod
    def _task_key(stock_code: str, trade_date: str) -> str:
        return f'{stock_code}:{trade_date}'

    def is_active(self, task: dict | None) -> bool:
        if task is None:
            return False
        return task.get('status') in {'pending', 'running'}

    def get(self, task_id: str) -> dict | None:
        return self.tasks.get(task_id)

    def get_active_task(self, stock_code: str, trade_date: str) -> dict | None:
        task_id = self.active_task_ids.get(self._task_key(stock_code, trade_date))
        if not task_id:
            return None
        task = self.tasks.get(task_id)
        if self.is_active(task):
            return task
        return None

    def get_task_snapshot(self, stock_code: str, trade_date: str) -> dict | None:
        task = self.get_active_task(stock_code, trade_date)
        if task is None:
            return None
        return {
            'task_id': task['task_id'],
            'task_type': task.get('task_type', 'stock_analysis'),
            'status': task['status'],
            'stage': task['stage'],
            'progress': task['progress'],
            'message': task['message'],
            'stock_code': task['stock_code'],
            'trade_date': task['trade_date'],
            'error': task['error'],
        }

    async def create(self, payload: dict) -> tuple[dict, bool]:
        stock_code = payload['stock_code']
        trade_date = payload['trade_date']
        task_key = self._task_key(stock_code, trade_date)
        async with self.lock:
            active_task = self.get_active_task(stock_code, trade_date)
            if active_task is not None:
                logger.info(
                    '复用进行中的个股异动分析任务: task_id=%s code=%s trade_date=%s status=%s',
                    active_task['task_id'],
                    stock_code,
                    trade_date,
                    active_task['status'],
                )
                return active_task, True

            task_id = f'analysis_{uuid4().hex}'
            task = {
                'task_id': task_id,
                'task_type': 'stock_analysis',
                'status': 'pending',
                'stage': 'queued',
                'progress': 0,
                'message': '个股异动分析任务已创建，等待执行。',
                'stock_code': stock_code,
                'trade_date': trade_date,
                'payload': payload,
                'result': None,
                'error': None,
            }
            self.tasks[task_id] = task
            self.active_task_ids[task_key] = task_id
            logger.info('创建个股异动分析任务: task_id=%s payload=%s', task_id, payload)
            asyncio.create_task(self.run(task_id, payload))
            return task, False

    async def connect(self, task_id: str, websocket: WebSocket) -> bool:
        task = self.get(task_id)
        if task is None:
            return False
        await websocket.accept()
        self.connections.setdefault(task_id, set()).add(websocket)
        logger.info('个股分析 WebSocket 已连接: task_id=%s connections=%s', task_id, len(self.connections.get(task_id, set())))
        await websocket.send_json(task)
        return True

    async def disconnect(self, task_id: str, websocket: WebSocket) -> None:
        sockets = self.connections.get(task_id)
        if not sockets:
            return
        sockets.discard(websocket)
        logger.info('个股分析 WebSocket 已断开: task_id=%s remaining=%s', task_id, len(sockets))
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

    async def clear_active_task(self, task_id: str) -> None:
        async with self.lock:
            task = self.get(task_id)
            if task is None:
                return
            task_key = self._task_key(task['stock_code'], task['trade_date'])
            if self.active_task_ids.get(task_key) == task_id:
                self.active_task_ids.pop(task_key, None)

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
            '个股异动分析任务状态更新: task_id=%s code=%s trade_date=%s status=%s stage=%s progress=%s message=%s error=%s',
            task_id,
            task.get('stock_code'),
            task.get('trade_date'),
            task['status'],
            task.get('stage'),
            task.get('progress'),
            task.get('message'),
            task.get('error'),
        )
        await self.publish(task_id)
        if status in {'completed', 'failed'}:
            await self.clear_active_task(task_id)

    async def run(self, task_id: str, payload: dict) -> None:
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
            message='开始执行个股异动分析任务...',
            error=None,
        )
        try:
            result = await asyncio.to_thread(execute_stock_analysis_task, payload, report_progress)
        except Exception as exc:
            logger.exception('个股异动分析任务执行失败: task_id=%s payload=%s', task_id, payload)
            await self.set_state(
                task_id,
                status='failed',
                stage='failed',
                message='个股异动分析失败。',
                error=str(exc),
            )
            return
        logger.info('个股异动分析任务执行完成: task_id=%s elapsed=%.2fs', task_id, time.time() - started_at)
        await self.set_state(
            task_id,
            status='completed',
            stage='completed',
            progress=100,
            message='个股异动分析完成。',
            result=result,
            error=None,
        )


def execute_sync_all(payload: dict, report_progress) -> dict:
    db = SessionLocal()
    try:
        logger.info('开始执行全量同步: payload=%s', payload)
        market_service = MarketService(db)
        zsxq_service = ZsxqService(db)
        analysis_service = AnalysisService(db)

        report_progress('stock_master', 15, '正在同步股票基础信息...')
        logger.info('步骤开始: stock_master')
        stock_master = market_service.sync_stock_master()
        logger.info('步骤完成: stock_master result=%s', stock_master)

        report_progress('market', 35, '正在同步行情快照...')
        logger.info('步骤开始: market')
        market = market_service.sync_market_snapshot(limit=max(int(payload.get('top_n', 50)), 200))
        logger.info('步骤完成: market result=%s', market)

        report_progress('zsxq', 55, '正在同步知识星球数据...')
        logger.info('步骤开始: zsxq')
        zsxq = zsxq_service.sync_topics(days=int(payload.get('days', 7)))
        logger.info('步骤完成: zsxq result=%s', zsxq)

        report_progress('mapping', 75, '正在重建板块映射...')
        logger.info('步骤开始: mapping')
        mapping = analysis_service.rebuild_sector_mappings(
            days=max(int(payload.get('days', 7)), 7),
            akshare_full_refresh=bool(payload.get('akshare_full_refresh', False)),
        )
        logger.info('步骤完成: mapping result=%s', mapping)

        report_progress('finalizing', 95, '正在整理同步结果...')
        logger.info('步骤开始: finalizing')
        return {
            'ok': True,
            'stock_master': stock_master,
            'market': market,
            'zsxq': zsxq,
            'mapping': mapping,
        }
    finally:
        db.close()


sync_task_manager = SyncTaskManager()
analysis_task_manager = StockAnalysisTaskManager()


def execute_stock_analysis_task(payload: dict, report_progress) -> dict:
    db = SessionLocal()
    try:
        logger.info('开始执行个股异动分析任务: payload=%s', payload)
        service = AnalysisService(db)
        result = service.analyze_stock(
            payload['stock_code'],
            payload.get('trade_date'),
            days=int(payload.get('days', 7)),
            use_llm=bool(payload.get('use_llm', True)),
            report_progress=report_progress,
        )
        logger.info('个股异动分析任务步骤完成: payload=%s result=%s', payload, result)
        return result
    finally:
        db.close()


@app.on_event('startup')
def on_startup() -> None:
    logger.info('应用启动，开始初始化数据库与基础板块目录')
    init_db()
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        AnalysisService(db).ensure_sector_catalog()
    finally:
        db.close()
    logger.info('应用启动初始化完成')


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
def create_login_qrcode(request: Request, db: Session = Depends(get_db)) -> dict:
    return ZsxqService(db).create_login_session(str(request.base_url).rstrip('/'))


LOGIN_GUIDE_HTML = '''\
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>知识星球登录引导</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#f0f4f8;color:#1a202c;padding:16px}
.card{max-width:480px;margin:0 auto;background:#fff;border-radius:16px;padding:24px;box-shadow:0 4px 24px rgba(0,0,0,.08)}
h1{font-size:20px;margin-bottom:8px;color:#2563eb}
p{color:#475569;font-size:14px;line-height:1.6}
code{background:#f1f5f9;padding:2px 6px;border-radius:4px;font-size:13px;color:#c7254e}
.steps{margin:16px 0;padding:0;list-style:none;counter-reset:step}
.steps li{counter-increment:step;padding:10px 10px 10px 44px;position:relative;font-size:14px;line-height:1.6;border-left:2px solid #e2e8f0;margin-left:16px}
.steps li::before{content:counter(step);position:absolute;left:-14px;top:8px;width:28px;height:28px;border-radius:50%;background:#2563eb;color:#fff;display:flex;align-items:center;justify-content:center;font-size:13px;font-weight:700}
.steps li:last-child{border-left-color:transparent}
.btn{display:block;width:100%;padding:14px;border:none;border-radius:12px;font-size:15px;font-weight:600;cursor:pointer;text-align:center;text-decoration:none}
.btn-primary{background:#2563eb;color:#fff;margin-top:20px}
.btn-primary:active{background:#1d4ed8}
.btn-secondary{background:#f1f5f9;color:#334155;margin-top:10px}
.btn-success{background:#16a34a;color:#fff;margin-top:20px}
.hint{margin-top:12px;padding:12px;background:#fffbeb;border-radius:10px;font-size:13px;color:#92400e;line-height:1.6}
form{margin-top:16px}
label{display:block;font-size:13px;color:#64748b;margin-bottom:6px;font-weight:600}
textarea{width:100%;border:1px solid #cbd5e1;border-radius:10px;padding:12px;font-size:14px;font-family:monospace;resize:vertical;min-height:80px}
textarea:focus{outline:none;border-color:#2563eb;box-shadow:0 0 0 3px rgba(37,99,235,.15)}
.status{margin-top:16px;padding:12px;border-radius:10px;font-size:14px;text-align:center;font-weight:600}
.status-ok{background:#f0fdf4;color:#16a34a}
.status-err{background:#fef2f2;color:#dc2626}
.back-link{display:block;text-align:center;margin-top:16px;color:#2563eb;font-size:14px;text-decoration:none}
</style>
</head>
<body>
<div class="card">
  <h1>🔑 知识星球 Token 获取</h1>
  <p>按以下步骤获取 <code>zsxq_access_token</code> 并保存到系统。</p>
  <ol class="steps">
    <li>点击下方按钮，打开知识星球网页版并完成微信扫码登录。</li>
    <li>登录成功后，在浏览器地址栏输入<br><code>javascript:document.write(document.cookie)</code><br>并回车，页面会显示所有 Cookie。</li>
    <li>找到 <code>zsxq_access_token=xxxx</code> 那一段，复制 <code>=</code> 后面的完整值。</li>
    <li>回到本页面，将复制的值粘贴到下方输入框，点击「保存 Token」。</li>
  </ol>
  <div class="hint">
    <strong>💡 电脑端更方便：</strong>在电脑浏览器打开 <code>wx.zsxq.com</code> 登录后，按 F12 打开开发者工具 → Application → Cookies → 找到 <code>zsxq.com</code> 域名下的 <code>zsxq_access_token</code>，直接复制值。
  </div>
  <a class="btn btn-primary" href="https://wx.zsxq.com/" target="_blank" rel="noreferrer">📂 打开知识星球网页版（新窗口）</a>
  <form id="tokenForm">
    <label for="tokenInput">粘贴 zsxq_access_token</label>
    <textarea id="tokenInput" placeholder="将 token 粘贴到这里..."></textarea>
    <button class="btn btn-success" type="submit">✅ 保存 Token</button>
  </form>
  <div id="statusMsg"></div>
  <a class="back-link" href="/">← 返回主页</a>
</div>
<script>
(function(){
  var sid = "{{SESSION_ID}}";
  var base = location.origin;
  document.getElementById("tokenForm").addEventListener("submit", function(e){
    e.preventDefault();
    var token = document.getElementById("tokenInput").value.trim();
    if(!token) return;
    var msg = document.getElementById("statusMsg");
    msg.className = "status";
    msg.textContent = "正在保存...";
    fetch(base + "/api/zsxq/login/submit?session_id=" + encodeURIComponent(sid), {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({token: token})
    }).then(function(r){
      if(!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    }).then(function(d){
      msg.className = "status status-ok";
      msg.textContent = "✅ Token 保存成功！可以返回主页继续使用。";
    }).catch(function(err){
      msg.className = "status status-err";
      msg.textContent = "❌ 保存失败: " + err.message;
    });
  });
})();
</script>
</body>
</html>
'''


@app.get('/api/zsxq/login/guide/{session_id}', response_class=HTMLResponse)
def login_guide(session_id: str, db: Session = Depends(get_db)) -> HTMLResponse:
    auth = db.get(AuthSession, session_id)
    if not auth or auth.session_type != 'zsxq_qr':
        return HTMLResponse('<h3>无效的登录会话</h3>', status_code=404)
    html = LOGIN_GUIDE_HTML.replace('{{SESSION_ID}}', session_id)
    return HTMLResponse(content=html)


@app.post('/api/zsxq/login/submit')
def submit_token_from_guide(payload: TokenUpdateRequest, session_id: str = Query(...), db: Session = Depends(get_db)) -> dict:
    auth = db.get(AuthSession, session_id)
    if not auth or auth.session_type != 'zsxq_qr':
        return {'ok': False, 'message': '无效的登录会话'}
    service = ZsxqService(db)
    service.set_token(payload.token)
    auth.status = 'completed'
    auth.token_preview = payload.token[-4:] if len(payload.token) >= 4 else '****'
    db.commit()
    return {'ok': True, 'status': service.get_status()}


@app.get('/api/zsxq/login/status/{session_id}')
def login_session_status(session_id: str, db: Session = Depends(get_db)) -> dict:
    auth = db.get(AuthSession, session_id)
    if not auth:
        return {'ok': False, 'status': 'not_found'}
    return {
        'ok': True,
        'session_id': auth.session_id,
        'status': auth.status,
        'token_preview': auth.token_preview,
    }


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
    mapping = service.rebuild_sector_mappings(
        days=max(payload.days, 7),
        akshare_full_refresh=payload.akshare_full_refresh,
    )
    analysis = service.run_analysis(days=payload.days, top_n=payload.top_n, use_llm=payload.use_llm)
    return {'ok': True, 'mapping': mapping, 'analysis': analysis}


@app.post('/api/sync/all')
async def sync_all(payload: SyncRequest) -> dict:
    task, reused = await sync_task_manager.create(payload)
    return {
        'ok': True,
        'task_id': task['task_id'],
        'status': task['status'],
        'stage': task['stage'],
        'progress': task['progress'],
        'message': '已有同步任务在执行，已接入当前任务。' if reused else task['message'],
        'reused': reused,
    }


@app.get('/api/sync/current')
def current_sync_task() -> dict:
    return {
        'ok': True,
        'task': sync_task_manager.get_active_task(),
    }


@app.websocket('/ws/sync/{task_id}')
async def sync_all_ws(websocket: WebSocket, task_id: str) -> None:
    connected = await sync_task_manager.connect(task_id, websocket)
    if not connected:
        await websocket.close(code=4404, reason='task_not_found')
        return
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        await sync_task_manager.disconnect(task_id, websocket)
        with contextlib.suppress(Exception):
            await websocket.close()


@app.websocket('/ws/analysis/{task_id}')
async def stock_analysis_ws(websocket: WebSocket, task_id: str) -> None:
    connected = await analysis_task_manager.connect(task_id, websocket)
    if not connected:
        await websocket.close(code=4404, reason='task_not_found')
        return
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        await analysis_task_manager.disconnect(task_id, websocket)
        with contextlib.suppress(Exception):
            await websocket.close()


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


@app.post('/api/stocks/{code}/analysis')
async def create_stock_analysis_task(
    code: str,
    payload: SyncRequest,
    trade_date: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict:
    market_service = MarketService(db)
    normalized_code = market_service._normalize_code(code)
    latest_trade_date = market_service.get_latest_trade_date()
    target_trade_date_text = trade_date or (latest_trade_date.isoformat() if latest_trade_date else None)
    if not target_trade_date_text:
        logger.warning('创建个股异动分析任务失败: code=%s 无可用交易日', normalized_code)
        raise HTTPException(status_code=400, detail='暂无可用交易日数据，无法创建异动分析任务。')
    parsed_trade_date = parse_datetime(target_trade_date_text)
    if parsed_trade_date is None:
        logger.warning('创建个股异动分析任务失败: code=%s trade_date=%s 交易日格式非法', normalized_code, target_trade_date_text)
        raise HTTPException(status_code=400, detail='交易日格式非法，无法创建异动分析任务。')
    target_trade_date = parsed_trade_date.date()
    target_trade_date_text = target_trade_date.isoformat()

    existing = db.execute(
        select(StockAnalysis).where(
            StockAnalysis.stock_code == normalized_code,
            StockAnalysis.trade_date == target_trade_date,
        )
    ).scalar_one_or_none()
    if market_service._analysis_ready(existing):
        logger.info('复用已有个股异动分析结果: code=%s trade_date=%s', normalized_code, target_trade_date_text)
        return {
            'ok': True,
            'task_id': '',
            'status': 'completed',
            'stage': 'completed',
            'progress': 100,
            'message': '该股票异动分析结果已存在。',
            'reused': True,
        }

    task, reused = await analysis_task_manager.create(
        {
            'stock_code': normalized_code,
            'trade_date': target_trade_date_text,
            'days': payload.days,
            'use_llm': payload.use_llm,
        }
    )
    return {
        'ok': True,
        'task_id': task['task_id'],
        'status': task['status'],
        'stage': task['stage'],
        'progress': task['progress'],
        'message': '已有该股票的异动分析任务在执行，已接入当前任务。' if reused else task['message'],
        'reused': reused,
    }


@app.get('/api/stocks/{code}/analysis/current')
def current_stock_analysis_task(
    code: str,
    trade_date: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict:
    market_service = MarketService(db)
    normalized_code = market_service._normalize_code(code)
    latest_trade_date = market_service.get_latest_trade_date()
    target_trade_date_text = trade_date or (latest_trade_date.isoformat() if latest_trade_date else None)
    if not target_trade_date_text:
        logger.info('查询个股异动分析当前任务: code=%s 无可用交易日', normalized_code)
        return {'ok': True, 'task': None}
    parsed_trade_date = parse_datetime(target_trade_date_text)
    if parsed_trade_date is None:
        logger.warning('查询个股异动分析当前任务失败: code=%s trade_date=%s 交易日格式非法', normalized_code, target_trade_date_text)
        raise HTTPException(status_code=400, detail='交易日格式非法，无法查询异动分析任务。')
    target_trade_date_text = parsed_trade_date.date().isoformat()
    task = analysis_task_manager.get_task_snapshot(normalized_code, target_trade_date_text)
    logger.info(
        '查询个股异动分析当前任务: code=%s trade_date=%s found=%s',
        normalized_code,
        target_trade_date_text,
        bool(task),
    )
    return {'ok': True, 'task': task}
