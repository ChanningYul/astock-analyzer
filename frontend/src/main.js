import './style.css';

const apiBase = (window.localStorage.getItem('apiBase') || 'http://127.0.0.1:8666').replace(/\/$/, '');
const wsBase = apiBase.replace(/^http/i, (protocol) => (protocol.toLowerCase() === 'https' ? 'wss' : 'ws'));

const state = {
  dashboard: null,
  sectors: [],
  tradeDates: [],
  stocks: [],
  selectedSector: window.localStorage.getItem('selectedSector') || '',
  selectedTradeDate: window.localStorage.getItem('selectedTradeDate') || '',
  expandedCode: '',
  detailCache: new Map(),
  qrcode: null,
  qrPollTimer: null,
  syncTaskId: '',
  syncStatus: 'idle',
  syncStage: 'idle',
  syncProgress: 0,
  syncError: '',
  syncMessage: '',
  syncSocket: null,
};

const app = document.querySelector('#app');

function fmtPct(value) {
  if (value === null || value === undefined || value === '') return '--';
  const number = Number(value);
  if (Number.isNaN(number)) return '--';
  return `${number > 0 ? '+' : ''}${number.toFixed(2)}%`;
}

function formatSyncStage(stage) {
  const labels = {
    queued: '排队中',
    starting: '准备启动',
    stock_master: '同步股票基础信息',
    market: '同步行情快照',
    zsxq: '同步知识星球数据',
    mapping: '重建板块映射',
    analysis: '执行异动分析',
    finalizing: '整理结果',
    completed: '已完成',
    failed: '失败',
  };
  return labels[stage] || stage || '';
}

async function request(path, options = {}) {
  const response = await fetch(`${apiBase}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `HTTP ${response.status}`);
  }
  return response.json();
}

function applySyncTaskSnapshot(task) {
  if (!task) return;
  state.syncTaskId = task.task_id || '';
  state.syncStatus = task.status || 'pending';
  state.syncStage = task.stage || 'queued';
  state.syncProgress = Number.isFinite(task.progress) ? task.progress : 0;
  state.syncError = task.error || '';
  state.syncMessage = task.message || '';
}

async function syncAll() {
  const response = await request('/api/sync/all', {
    method: 'POST',
    body: JSON.stringify({ days: 7, top_n: 80, use_llm: true }),
  });
  applySyncTaskSnapshot(response);
  state.syncMessage = response.message || '同步任务已创建，等待后端开始执行...';
  connectSyncSocket(state.syncTaskId);
}

function closeSyncSocket() {
  if (!state.syncSocket) return;
  state.syncSocket.onclose = null;
  state.syncSocket.close();
  state.syncSocket = null;
}

function connectSyncSocket(taskId) {
  if (!taskId) return;
  closeSyncSocket();
  const socket = new WebSocket(`${wsBase}/ws/sync/${taskId}`);
  state.syncSocket = socket;

  socket.onmessage = async (event) => {
    const payload = JSON.parse(event.data);
    applySyncTaskSnapshot({ ...payload, task_id: payload.task_id || taskId });

    if (payload.status === 'pending') {
      render();
      return;
    }

    if (payload.status === 'running') {
      render();
      return;
    }

    if (payload.status === 'completed') {
      state.syncProgress = 100;
      state.syncMessage = '同步完成，正在刷新页面数据...';
      state.detailCache.clear();
      await loadDashboard();
      await loadStocks();
      closeSyncSocket();
      state.syncMessage = '同步完成，数据已更新。';
      render();
      return;
    }

    if (payload.status === 'failed') {
      closeSyncSocket();
      state.syncMessage = '';
      render();
    }
  };

  socket.onerror = () => {
    state.syncError = 'WebSocket 连接失败，无法接收同步结果。';
    state.syncStatus = 'failed';
    state.syncStage = 'failed';
    state.syncMessage = '';
    render();
  };

  socket.onclose = () => {
    if (state.syncSocket === socket) {
      state.syncSocket = null;
    }
    if (state.syncStatus === 'pending' || state.syncStatus === 'running') {
      state.syncError = 'WebSocket 已断开，请重新发起同步。';
      state.syncStatus = 'failed';
      state.syncStage = 'failed';
      state.syncMessage = '';
      render();
    }
  };
}

async function restoreSyncTask() {
  const response = await request('/api/sync/current');
  if (!response.task) return;
  applySyncTaskSnapshot(response.task);
  if (response.task.status === 'pending' || response.task.status === 'running') {
    connectSyncSocket(response.task.task_id);
  }
}

async function loadDashboard() {
  state.dashboard = await request('/api/dashboard');
  state.tradeDates = state.dashboard.trade_dates || [];
  if (!state.selectedTradeDate && state.tradeDates.length > 0) {
    state.selectedTradeDate = state.tradeDates[0];
    window.localStorage.setItem('selectedTradeDate', state.selectedTradeDate);
  }
  const sectorResponse = await request('/api/sectors');
  state.sectors = sectorResponse.items || [];
}

async function loadStocks() {
  const params = new URLSearchParams();
  if (state.selectedTradeDate) params.set('trade_date', state.selectedTradeDate);
  if (state.selectedSector) params.set('sector', state.selectedSector);
  params.set('limit', '120');
  const response = await request(`/api/stocks?${params.toString()}`);
  state.stocks = response.items || [];
}

async function loadDetail(code) {
  if (!state.detailCache.has(code)) {
    const params = new URLSearchParams();
    if (state.selectedTradeDate) params.set('trade_date', state.selectedTradeDate);
    const detail = await request(`/api/stocks/${code}?${params.toString()}`);
    state.detailCache.set(code, detail);
  }
  return state.detailCache.get(code);
}

async function ensureQrCode() {
  if (!state.qrcode) {
    state.qrcode = await request('/api/zsxq/login/qrcode', { method: 'POST' });
    state.qrPollTimer = null;
  }
  return state.qrcode;
}

function startQrPolling() {
  if (state.qrPollTimer) return;
  if (!state.qrcode?.session_id) return;
  const sid = state.qrcode.session_id;
  state.qrPollTimer = setInterval(async () => {
    try {
      const res = await request(`/api/zsxq/login/status/${sid}`);
      if (res.status === 'completed') {
        stopQrPolling();
        state.qrcode = null;
        await loadDashboard();
        await loadStocks();
        render();
      }
    } catch {
      // ignore poll errors
    }
  }, 3000);
}

function stopQrPolling() {
  if (state.qrPollTimer) {
    clearInterval(state.qrPollTimer);
    state.qrPollTimer = null;
  }
}

async function saveToken(event) {
  event.preventDefault();
  const formData = new FormData(event.currentTarget);
  const token = String(formData.get('token') || '').trim();
  if (!token) return;
  await request('/api/zsxq/token', {
    method: 'POST',
    body: JSON.stringify({ token }),
  });
  stopQrPolling();
  state.qrcode = null;
  await loadDashboard();
  render();
}

function renderDetail(detail) {
  const sectors = (detail.sectors || []).map((item) => `
    <span class="tag ${item.primary ? 'tag-primary' : ''}">${item.name}</span>
  `).join('');
  const research = (detail.research_items || []).map((item) => `
    <div class="card-subitem">
      <div class="subitem-meta">${item.group_name || '知识星球'} ${item.published_at || ''}</div>
      <div class="subitem-title">${item.title || ''}</div>
      <div class="subitem-body">${item.content || ''}</div>
    </div>
  `).join('') || '<div class="empty-inline">暂无投研资讯</div>';
  const news = (detail.news_items || []).map((item) => `
    <a class="card-subitem link-card" href="${item.url || '#'}" target="_blank" rel="noreferrer">
      <div class="subitem-meta">${item.source || ''} ${item.published_at || ''}</div>
      <div class="subitem-title">${item.title || ''}</div>
      <div class="subitem-body">${item.content || ''}</div>
    </a>
  `).join('') || '<div class="empty-inline">暂无新闻</div>';

  return `
    <div class="detail-panel">
      <div class="detail-grid">
        <div>
          <div class="detail-label">行业</div>
          <div>${detail.industry || '未识别'}</div>
        </div>
        <div>
          <div class="detail-label">板块</div>
          <div class="tag-row">${sectors || '<span class="empty-inline">暂无</span>'}</div>
        </div>
      </div>
      <div class="detail-block">
        <div class="detail-label">异动摘要</div>
        <div>${detail.analysis?.summary || '暂无分析'}</div>
      </div>
      <div class="detail-block">
        <div class="detail-label">LLM 解读</div>
        <pre>${detail.analysis?.llm_analysis || '暂无解读'}</pre>
      </div>
      <div class="detail-block">
        <div class="detail-label">催化与风险</div>
        <div>${detail.analysis?.catalyst || '暂无催化'}<br />${detail.analysis?.risk_hint || ''}</div>
      </div>
      <div class="detail-block">
        <div class="detail-label">近期投研资讯</div>
        ${research}
      </div>
      <div class="detail-block">
        <div class="detail-label">相关新闻</div>
        ${news}
      </div>
    </div>
  `;
}

function renderStocks() {
  return state.stocks.map((item) => {
    const expanded = state.expandedCode === item.code;
    const detail = expanded ? state.detailCache.get(item.code) : null;
    return `
      <div class="stock-card" data-code="${item.code}">
        <button class="stock-row ${expanded ? 'expanded' : ''}" data-code="${item.code}">
          <span class="stock-main">
            <span class="stock-name">${item.name}</span>
            <span class="stock-code">${item.code}</span>
          </span>
          <span class="stock-sector">${item.industry || '未识别行业'} / ${item.concept || '未识别概念'}</span>
          <span class="stock-pct ${Number(item.pct_change) >= 0 ? 'up' : 'down'}">${fmtPct(item.pct_change)}</span>
        </button>
        ${expanded ? `<div class="stock-detail">${detail ? renderDetail(detail) : '<div class="loading">加载中...</div>'}</div>` : ''}
      </div>
    `;
  }).join('');
}

function renderLoginBanner() {
  if (!state.dashboard?.auth?.login_required) return '';
  const qr = state.qrcode;
  const qrBox = qr
    ? `<div class="qr-box"><img src="${qr.qr_data_url || ''}" alt="知识星球登录二维码" loading="lazy" /></div>
       <div class="qr-hint">用手机扫描二维码<br>打开 Token 获取引导页</div>`
    : '<button class="secondary-btn" id="load-qr">获取登录二维码</button>';
  const guideUrl = qr?.guide_url || (qr?.guide_path ? `${apiBase}${qr.guide_path}` : '');
  return `
    <section class="panel warning-panel">
      <div>
        <h2>知识星球登录</h2>
        <p>当前未配置可用 token，系统无法自动抓取星球资讯。请按以下方式获取并保存 token。</p>
      </div>
      <div class="login-grid">
        <div class="login-qr-col">
          ${qrBox}
          ${guideUrl ? `<a class="guide-link" href="${guideUrl}" target="_blank" rel="noreferrer">在电脑端打开引导页 →</a>` : ''}
        </div>
        <form id="token-form" class="token-form">
          <label>方式一：直接粘贴 token</label>
          <p class="login-hint">在电脑浏览器打开 <a href="https://wx.zsxq.com/" target="_blank" rel="noreferrer">wx.zsxq.com</a> 登录后，按 F12 → Application → Cookies → 复制 <code>zsxq_access_token</code> 的值。</p>
          <textarea name="token" rows="3" placeholder="粘贴 zsxq_access_token"></textarea>
          <button type="submit">保存 token</button>
          <div class="login-alt">
            <label>方式二：手机扫码</label>
            <p class="login-hint">扫码后按引导页步骤操作，完成后本页面会自动刷新。</p>
          </div>
        </form>
      </div>
    </section>
  `;
}

function render() {
  const tradeDateOptions = state.tradeDates.map((item) => `<option value="${item}" ${item === state.selectedTradeDate ? 'selected' : ''}>${item}</option>`).join('');
  const sectorOptions = ['<option value="">全部板块</option>'].concat(
    state.sectors.map((item) => `<option value="${item.name}" ${item.name === state.selectedSector ? 'selected' : ''}>${item.name}</option>`)
  ).join('');
  const syncBusy = state.syncStatus === 'pending' || state.syncStatus === 'running';
  const syncButtonText = syncBusy ? '同步中...' : '立即同步';
  const syncStatusText = state.syncError || state.syncMessage;
  const syncProgress = Math.max(0, Math.min(100, Number(state.syncProgress) || 0));
  const syncStageText = state.syncStage && state.syncStage !== 'idle'
    ? `阶段：${formatSyncStage(state.syncStage)}`
    : '';
  const syncStatusClass = state.syncError
    ? 'sync-status error'
    : syncBusy
      ? 'sync-status running'
      : state.syncStatus === 'completed'
        ? 'sync-status success'
        : 'sync-status';

  app.innerHTML = `
    <main class="layout">
      <section class="panel hero-panel">
        <div>
          <h1>A股市场信息分析系统</h1>
          <p>聚合行情、知识星球、板块分类和 LLM 异动解读。</p>
          <div class="stats-row">
            <span class="stat">行情 ${state.dashboard?.stats?.market_bars || 0}</span>
            <span class="stat">资讯 ${state.dashboard?.stats?.research_items || 0}</span>
            <span class="stat">分析 ${state.dashboard?.stats?.analysis_items || 0}</span>
          </div>
          ${syncStatusText ? `<div class="${syncStatusClass}">${syncStatusText}</div>` : ''}
          ${(syncBusy || state.syncStatus === 'completed') ? `
            <div class="sync-meta">
              <span>${syncStageText}</span>
              <span>${syncProgress}%</span>
            </div>
            <div class="sync-progress">
              <span class="sync-progress-bar" style="width:${syncProgress}%"></span>
            </div>
          ` : ''}
        </div>
        <button id="sync-all" ${syncBusy ? 'disabled' : ''}>${syncButtonText}</button>
      </section>
      ${renderLoginBanner()}
      <section class="panel toolbar-panel">
        <div class="toolbar-row">
          <label>
            <span>板块筛选</span>
            <select id="sector-select">${sectorOptions}</select>
          </label>
          <label>
            <span>交易日</span>
            <select id="date-select">${tradeDateOptions}</select>
          </label>
        </div>
      </section>
      <section class="panel list-panel">
        <div class="section-title">股票列表</div>
        <div class="stocks-wrap">
          ${renderStocks() || '<div class="empty-inline">暂无数据，请先执行同步。</div>'}
        </div>
      </section>
    </main>
  `;

  document.querySelector('#sync-all')?.addEventListener('click', async () => {
    const button = document.querySelector('#sync-all');
    button.disabled = true;
    button.textContent = '同步中...';
    try {
      await syncAll();
      render();
    } catch (error) {
      state.syncStatus = 'failed';
      state.syncStage = 'failed';
      state.syncMessage = '';
      state.syncError = error.message || '同步失败';
      alert(error.message || '同步失败');
      render();
    } finally {
      if (!state.syncTaskId) {
        button.disabled = false;
        button.textContent = '立即同步';
      }
    }
  });

  document.querySelector('#sector-select')?.addEventListener('change', async (event) => {
    state.selectedSector = event.target.value;
    window.localStorage.setItem('selectedSector', state.selectedSector);
    await loadStocks();
    render();
  });

  document.querySelector('#date-select')?.addEventListener('change', async (event) => {
    state.selectedTradeDate = event.target.value;
    window.localStorage.setItem('selectedTradeDate', state.selectedTradeDate);
    state.detailCache.clear();
    await loadStocks();
    render();
  });

  document.querySelectorAll('.stock-row').forEach((button) => {
    button.addEventListener('click', async () => {
      const code = button.dataset.code;
      state.expandedCode = state.expandedCode === code ? '' : code;
      render();
      if (state.expandedCode) {
        await loadDetail(code);
        render();
      }
    });
    button.addEventListener('dblclick', () => {
      state.expandedCode = '';
      render();
    });
  });

  document.querySelector('#token-form')?.addEventListener('submit', saveToken);
  document.querySelector('#load-qr')?.addEventListener('click', async () => {
    await ensureQrCode();
    startQrPolling();
    render();
  });
  // 如果已有二维码，确保轮询在运行
  if (state.qrcode?.session_id) {
    startQrPolling();
  }
}

async function bootstrap() {
  try {
    await loadDashboard();
    await loadStocks();
    await restoreSyncTask();
  } catch (error) {
    console.error(error);
  }
  render();
}

bootstrap();
