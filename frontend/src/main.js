import './style.css';

const apiBase = (
  window.localStorage.getItem('apiBase') ||
  import.meta.env.VITE_API_BASE ||
  'http://127.0.0.1:8000'
).replace(/\/$/, '');
const wsBase = apiBase.replace(/^http/i, (protocol) => (protocol.toLowerCase() === 'https' ? 'wss' : 'ws'));

const state = {
  dashboard: null,
  sectors: [],
  tradeDates: [],
  stocks: [],
  selectedSector: window.localStorage.getItem('selectedSector') || '',
  selectedTradeDate: window.localStorage.getItem('selectedTradeDate') || '',
  expandedCode: window.localStorage.getItem('expandedCode') || '',
  detailCache: new Map(),
  analysisTasks: new Map(),
  analysisSockets: new Map(),
  qrcode: null,
  qrPollTimer: null,
  syncTaskId: '',
  syncStatus: 'idle',
  syncStage: 'idle',
  syncProgress: 0,
  syncError: '',
  syncMessage: '',
  syncSocket: null,
  syncPanelOpen: false,
  sectorPanelExpanded: false,
};

const app = document.querySelector('#app');

function fmtPct(value) {
  if (value === null || value === undefined || value === '') return '--';
  const number = Number(value);
  if (Number.isNaN(number)) return '--';
  return `${number > 0 ? '+' : ''}${number.toFixed(2)}%`;
}

function formatTradeDate(dateStr) {
  if (!dateStr) return '--';
  const [year, month, day] = String(dateStr).split('-');
  if (!year || !month || !day) return dateStr;
  return `${year}年${month}月${day}日`;
}

function getTradeDateIndex() {
  return state.tradeDates.findIndex((item) => item === state.selectedTradeDate);
}

function formatSyncStage(stage) {
  const labels = {
    queued: '排队中',
    starting: '准备启动',
    stock_master: '同步股票基础信息',
    market: '同步行情快照',
    zsxq: '同步知识星球数据',
    mapping: '重建板块映射',
    loading_context: '准备分析上下文',
    syncing_news: '同步相关新闻',
    llm: '调用 LLM 分析',
    persisting: '保存分析结果',
    finalizing: '整理结果',
    completed: '已完成',
    failed: '失败',
  };
  return labels[stage] || stage || '';
}

function getDetailKey(code) {
  return `${code}:${state.selectedTradeDate || ''}`;
}

function setExpandedCode(code) {
  state.expandedCode = code || '';
  window.localStorage.setItem('expandedCode', state.expandedCode);
}

function getAnalysisTask(code) {
  return state.analysisTasks.get(getDetailKey(code)) || null;
}

function applyAnalysisTaskSnapshot(code, task) {
  if (!task) return;
  state.analysisTasks.set(getDetailKey(code), {
    task_id: task.task_id || '',
    status: task.status || 'pending',
    stage: task.stage || 'queued',
    progress: Number.isFinite(task.progress) ? task.progress : 0,
    message: task.message || '',
    error: task.error || '',
  });
}

function getAnalysisStatusMeta(item) {
  const task = getAnalysisTask(item.code);
  if (task && (task.status === 'pending' || task.status === 'running')) {
    return { label: '分析中', className: 'stock-analysis-badge running' };
  }
  if (item.llm_ready) {
    return { label: '已完成', className: 'stock-analysis-badge ready' };
  }
  return null;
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
      clearDetailState();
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
  if (state.tradeDates.length > 0 && !state.tradeDates.includes(state.selectedTradeDate)) {
    state.selectedTradeDate = state.tradeDates[0];
    window.localStorage.setItem('selectedTradeDate', state.selectedTradeDate);
  } else if (!state.selectedTradeDate && state.tradeDates.length > 0) {
    state.selectedTradeDate = state.tradeDates[0];
    window.localStorage.setItem('selectedTradeDate', state.selectedTradeDate);
  }
  const sectorResponse = await request('/api/sectors');
  state.sectors = sectorResponse.items || [];
  if (state.selectedSector && !state.sectors.some((item) => item.name === state.selectedSector)) {
    state.selectedSector = '';
    window.localStorage.setItem('selectedSector', '');
  }
}

async function loadStocks() {
  const params = new URLSearchParams();
  if (state.selectedTradeDate) params.set('trade_date', state.selectedTradeDate);
  if (state.selectedSector) params.set('sector', state.selectedSector);
  params.set('limit', '120');
  const response = await request(`/api/stocks?${params.toString()}`);
  state.stocks = response.items || [];
}

function clearDetailState() {
  state.detailCache.clear();
  setExpandedCode('');
  state.analysisTasks.clear();
  state.analysisSockets.forEach((socket) => {
    socket.onclose = null;
    socket.close();
  });
  state.analysisSockets.clear();
}

async function loadCurrentAnalysisTask(code) {
  const params = new URLSearchParams();
  if (state.selectedTradeDate) params.set('trade_date', state.selectedTradeDate);
  const response = await request(`/api/stocks/${code}/analysis/current?${params.toString()}`);
  if (response.task) {
    applyAnalysisTaskSnapshot(code, response.task);
  } else {
    state.analysisTasks.delete(getDetailKey(code));
  }
  return response.task || null;
}

async function loadDetail(code, force = false) {
  if (force || !state.detailCache.has(code)) {
    const params = new URLSearchParams();
    if (state.selectedTradeDate) params.set('trade_date', state.selectedTradeDate);
    const detail = await request(`/api/stocks/${code}?${params.toString()}`);
    state.detailCache.set(code, detail);
    state.stocks = state.stocks.map((item) => item.code === code
      ? { ...item, llm_ready: Boolean(detail.analysis?.ready), summary: detail.analysis?.summary || item.summary }
      : item);
  }
  return state.detailCache.get(code);
}

function closeAnalysisSocket(code) {
  const key = getDetailKey(code);
  const socket = state.analysisSockets.get(key);
  if (!socket) return;
  socket.onclose = null;
  socket.close();
  state.analysisSockets.delete(key);
}

function connectAnalysisSocket(code, taskId) {
  if (!taskId) return;
  const key = getDetailKey(code);
  closeAnalysisSocket(code);
  const socket = new WebSocket(`${wsBase}/ws/analysis/${taskId}`);
  state.analysisSockets.set(key, socket);

  socket.onmessage = async (event) => {
    const payload = JSON.parse(event.data);
    applyAnalysisTaskSnapshot(code, payload);
    render();

    if (payload.status === 'completed') {
      closeAnalysisSocket(code);
      await loadDetail(code, true);
      render();
      return;
    }

    if (payload.status === 'failed') {
      closeAnalysisSocket(code);
      render();
    }
  };

  socket.onerror = () => {
    applyAnalysisTaskSnapshot(code, {
      task_id: taskId,
      status: 'failed',
      stage: 'failed',
      progress: 0,
      error: '分析任务 WebSocket 连接失败，无法接收实时进度。',
      message: '',
    });
    render();
  };

  socket.onclose = () => {
    if (state.analysisSockets.get(key) === socket) {
      state.analysisSockets.delete(key);
    }
    const task = getAnalysisTask(code);
    if (task && (task.status === 'pending' || task.status === 'running')) {
      applyAnalysisTaskSnapshot(code, {
        ...task,
        status: 'failed',
        stage: 'failed',
        error: '分析任务连接已断开，请重新展开该股票。',
        message: '',
      });
      render();
    }
  };
}

async function ensureStockAnalysis(code, detail) {
  if (!detail || detail.analysis?.ready) {
    state.analysisTasks.delete(getDetailKey(code));
    closeAnalysisSocket(code);
    return;
  }

  const existingTask = getAnalysisTask(code);
  if (existingTask && (existingTask.status === 'pending' || existingTask.status === 'running')) {
    if (existingTask.task_id) {
      connectAnalysisSocket(code, existingTask.task_id);
    }
    return;
  }

  const params = new URLSearchParams();
  if (state.selectedTradeDate) params.set('trade_date', state.selectedTradeDate);
  const response = await request(`/api/stocks/${code}/analysis?${params.toString()}`, {
    method: 'POST',
    body: JSON.stringify({ days: 7, use_llm: true }),
  });
  applyAnalysisTaskSnapshot(code, response);
  if (response.task_id) {
    connectAnalysisSocket(code, response.task_id);
    return;
  }
  await loadDetail(code, true);
}

async function restoreExpandedStock() {
  if (!state.expandedCode) return;
  const exists = state.stocks.some((item) => item.code === state.expandedCode);
  if (!exists) {
    setExpandedCode('');
    return;
  }
  const code = state.expandedCode;
  const detail = await loadDetail(code);
  const task = await loadCurrentAnalysisTask(code);
  if (task?.task_id) {
    connectAnalysisSocket(code, task.task_id);
    return;
  }
  await ensureStockAnalysis(code, detail);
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

function renderDetail(detail, analysisTask) {
  const sectors = (detail.sectors || []).map((item) => `
    <span class="tag ${item.primary ? 'tag-primary' : ''}">${item.name}</span>
  `).join('');
  const research = (detail.research_items || []).slice(0, 3).map((item) => `
    <div class="detail-feed-item">
      <div class="subitem-meta">${item.group_name || '知识星球'} ${item.published_at || ''}</div>
      <div class="subitem-title">${item.title || '未命名资讯'}</div>
    </div>
  `).join('') || '<div class="empty-inline">暂无投研资讯</div>';
  const news = (detail.news_items || []).slice(0, 3).map((item) => `
    <a class="detail-feed-item link-card" href="${item.url || '#'}" target="_blank" rel="noreferrer">
      <div class="subitem-meta">${item.source || ''} ${item.published_at || ''}</div>
      <div class="subitem-title">${item.title || '未命名新闻'}</div>
    </a>
  `).join('') || '<div class="empty-inline">暂无新闻</div>';
  const analysisReady = Boolean(detail.analysis?.ready);
  const progress = Math.max(0, Math.min(100, Number(analysisTask?.progress) || 0));
  const analysisText = analysisReady
    ? (detail.analysis?.llm_analysis || detail.analysis?.summary || '暂无解读')
    : analysisTask?.status === 'failed'
      ? (analysisTask.error || analysisTask.message || '异动分析失败')
      : (analysisTask?.message || '正在准备异动分析...');
  const catalystText = analysisReady
    ? ([detail.analysis?.catalyst, detail.analysis?.risk_hint].filter(Boolean).join(' | ') || '暂无催化与风险提示')
    : '异动分析完成后生成催化与风险提示';
  const taskNotice = !analysisReady ? `
    <div class="detail-task ${analysisTask?.status === 'failed' ? 'error' : 'running'}">
      <div class="sync-meta compact-sync-meta">
        <span>阶段：${formatSyncStage(analysisTask?.stage || 'starting')}</span>
        <span>${progress}%</span>
      </div>
      <div class="sync-progress compact-sync-progress">
        <span class="sync-progress-bar" style="width:${progress}%"></span>
      </div>
      <div class="detail-task-note">${analysisTask?.error || analysisTask?.message || '展开后已触发异步分析任务。'}</div>
    </div>
  ` : '';

  return `
    <div class="detail-panel compact-detail">
      <div class="detail-hero">
        <div class="detail-hero-main">
          <div class="detail-label">异动解读</div>
          ${taskNotice}
          <div class="detail-analysis-text">${analysisText}</div>
        </div>
        <div class="detail-hero-side">
          <div class="detail-label">板块标签</div>
          <div class="tag-row">${sectors || '<span class="empty-inline">暂无</span>'}</div>
        </div>
      </div>
      <div class="detail-grid compact-detail-grid">
        <div class="detail-block subtle-block">
          <div class="detail-label">行业 / 简介</div>
          <div>${detail.industry || '未识别行业'}</div>
          <div class="detail-subtle-text">${detail.intro || '暂无公司简介'}</div>
        </div>
        <div class="detail-block subtle-block">
          <div class="detail-label">催化与风险</div>
          <div>${catalystText}</div>
        </div>
      </div>
      <div class="detail-grid compact-detail-grid">
        <div class="detail-block">
          <div class="detail-label">近期投研资讯</div>
          ${research}
        </div>
        <div class="detail-block">
          <div class="detail-label">相关新闻</div>
          ${news}
        </div>
      </div>
      <div class="detail-block summary-block">
        <div class="detail-label">异动摘要</div>
        <div>${detail.analysis?.summary || (analysisReady ? '暂无分析' : '分析任务完成后生成摘要')}</div>
      </div>
    </div>
  `;
}

function renderSectorTabs() {
  const allItems = [{ name: '', label: '全部' }].concat(
    state.sectors.map((item) => ({ name: item.name, label: item.name }))
  );
  const visibleItems = state.sectorPanelExpanded ? allItems : allItems.slice(0, 8);
  return visibleItems.map((item) => `
    <button
      class="filter-chip ${state.selectedSector === item.name ? 'active' : ''}"
      data-sector-chip="${item.name}"
      type="button"
    >${item.label}</button>
  `).join('');
}

function renderDateNavigator() {
  const index = getTradeDateIndex();
  const hasDates = state.tradeDates.length > 0;
  const canGoOlder = hasDates && index >= 0 && index < state.tradeDates.length - 1;
  const canGoNewer = hasDates && index > 0;
  const latestTradeDate = state.tradeDates[0] || '';
  const displayDate = state.selectedTradeDate || latestTradeDate || '';

  return `
    <div class="date-switcher">
      <button id="date-prev" class="nav-btn" type="button" ${canGoOlder ? '' : 'disabled'}>‹</button>
      <div class="date-pill">${formatTradeDate(displayDate)}</div>
      <button id="date-next" class="nav-btn" type="button" ${canGoNewer ? '' : 'disabled'}>›</button>
      <button id="date-today" class="today-btn" type="button" ${displayDate === latestTradeDate ? 'disabled' : ''}>今天</button>
    </div>
  `;
}

function renderStocks() {
  return state.stocks.map((item) => {
    const expanded = state.expandedCode === item.code;
    const detail = expanded ? state.detailCache.get(item.code) : null;
    const analysisTask = expanded ? getAnalysisTask(item.code) : null;
    const analysisStatus = getAnalysisStatusMeta(item);
    return `
      <div class="stock-card line-card" data-code="${item.code}">
        <button class="stock-row compact-row ${expanded ? 'expanded' : ''}" data-code="${item.code}" type="button">
          <span class="stock-line-main">
            <span class="stock-name">${item.name}</span>
            <span class="stock-code">${item.code}</span>
            <span class="stock-line-tag">${item.industry || '未识别行业'}</span>
            <span class="stock-line-tag">${item.concept || '未识别概念'}</span>
          </span>
          <span class="stock-line-right">
            ${analysisStatus ? `<span class="${analysisStatus.className}">${analysisStatus.label}</span>` : ''}
            <span class="stock-pct ${Number(item.pct_change) >= 0 ? 'up' : 'down'}">${fmtPct(item.pct_change)}</span>
          </span>
        </button>
        ${expanded ? `<div class="stock-detail inline-detail">${detail ? renderDetail(detail, analysisTask) : '<div class="loading">正在加载股票详情...</div>'}</div>` : ''}
      </div>
    `;
  }).join('');
}

function renderSyncPanel(syncBusy, syncButtonText, syncStatusText, syncStatusClass, syncStageText, syncProgress) {
  if (!state.syncPanelOpen) return '';
  return `
    <div class="sync-popover-mask" id="sync-mask">
      <div class="sync-popover panel" role="dialog" aria-modal="true">
        <div class="sync-popover-head">
          <div class="section-title">同步</div>
          <button class="icon-btn" id="sync-close" type="button" aria-label="关闭">×</button>
        </div>
        <div class="stats-row compact-stats-row">
          <span class="stat">行情 ${state.dashboard?.stats?.market_bars || 0}</span>
          <span class="stat">资讯 ${state.dashboard?.stats?.research_items || 0}</span>
          <span class="stat">分析 ${state.dashboard?.stats?.analysis_items || 0}</span>
        </div>
        ${syncStatusText ? `<div class="${syncStatusClass}">${syncStatusText}</div>` : ''}
        <div class="sync-meta compact-sync-meta">
          <span>${syncStageText}</span>
          <span>${syncProgress}%</span>
        </div>
        <div class="sync-progress compact-sync-progress">
          <span class="sync-progress-bar" style="width:${syncProgress}%"></span>
        </div>
        <button id="sync-all" ${syncBusy ? 'disabled' : ''}>${syncButtonText}</button>
      </div>
    </div>
  `;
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
  const syncBusy = state.syncStatus === 'pending' || state.syncStatus === 'running';
  const syncButtonText = syncBusy ? '同步中...' : '立即同步';
  const syncStatusText = state.syncError || state.syncMessage;
  const syncProgress = Math.max(0, Math.min(100, Number(state.syncProgress) || 0));
  const syncStageText = state.syncStage && state.syncStage !== 'idle'
    ? `阶段：${formatSyncStage(state.syncStage)}`
    : '等待操作';
  const syncStatusClass = state.syncError
    ? 'sync-status error'
    : syncBusy
      ? 'sync-status running'
      : state.syncStatus === 'completed'
        ? 'sync-status success'
        : 'sync-status';

  app.innerHTML = `
    <main class="layout sketch-layout">
      <section class="panel hero-panel sketch-hero">
        <div class="hero-copy">
          <div class="hero-title-row">
            <span class="hero-badge">${state.dashboard?.latest_trade_date ? `最新交易日 ${formatTradeDate(state.dashboard.latest_trade_date)}` : '等待同步'}</span>
          </div>
          <p>围绕板块和交易日快速查看强势股票，并在行内展开异动解读。</p>
        </div>
        <div class="hero-actions">
          <button class="icon-btn sync-entry-btn" id="sync-entry" type="button" aria-label="打开同步面板">⟳ 更新数据</button>
        </div>
      </section>
      ${renderLoginBanner()}
      <section class="panel filter-panel">
        <div class="filter-panel-head">
          <div class="filter-chip-row ${state.sectorPanelExpanded ? 'expanded-chip-row' : 'single-line-chip-row'}">${renderSectorTabs()}</div>
          <button class="icon-btn sector-toggle-btn" id="toggle-sector-panel" type="button" aria-label="${state.sectorPanelExpanded ? '收起板块' : '展开板块'}">${state.sectorPanelExpanded ? '∧' : '∨'}</button>
        </div>
        ${state.sectorPanelExpanded ? '<div class="panel-foot"><button class="text-btn" id="collapse-sector-panel" type="button">收起</button></div>' : ''}
      </section>
      <section class="panel date-panel">
        ${renderDateNavigator()}
      </section>
      <section class="panel list-panel sketch-list-panel">
        <div class="list-panel-head">
          <div class="section-title">股票列表</div>
          <div class="list-hint">单击整行展开异动解读，再次点击收起；双击任意行折叠全部。</div>
        </div>
        <div class="stocks-wrap compact-stocks-wrap">
          ${renderStocks() || '<div class="empty-inline">暂无数据，请先执行同步。</div>'}
        </div>
      </section>
      ${renderSyncPanel(syncBusy, syncButtonText, syncStatusText, syncStatusClass, syncStageText, syncProgress)}
    </main>
  `;

  document.querySelector('#sync-entry')?.addEventListener('click', () => {
    state.syncPanelOpen = true;
    render();
  });

  document.querySelector('#sync-close')?.addEventListener('click', () => {
    state.syncPanelOpen = false;
    render();
  });

  document.querySelector('#sync-mask')?.addEventListener('click', (event) => {
    if (event.target.id !== 'sync-mask') return;
    state.syncPanelOpen = false;
    render();
  });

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

  document.querySelector('#toggle-sector-panel')?.addEventListener('click', () => {
    state.sectorPanelExpanded = !state.sectorPanelExpanded;
    render();
  });

  document.querySelector('#collapse-sector-panel')?.addEventListener('click', () => {
    state.sectorPanelExpanded = false;
    render();
  });

  document.querySelectorAll('[data-sector-chip]').forEach((button) => {
    button.addEventListener('click', async () => {
      state.selectedSector = button.dataset.sectorChip || '';
      window.localStorage.setItem('selectedSector', state.selectedSector);
      clearDetailState();
      await loadStocks();
      render();
    });
  });

  document.querySelector('#date-prev')?.addEventListener('click', async () => {
    const index = getTradeDateIndex();
    if (index < 0 || index >= state.tradeDates.length - 1) return;
    state.selectedTradeDate = state.tradeDates[index + 1];
    window.localStorage.setItem('selectedTradeDate', state.selectedTradeDate);
    clearDetailState();
    await loadStocks();
    render();
  });

  document.querySelector('#date-next')?.addEventListener('click', async () => {
    const index = getTradeDateIndex();
    if (index <= 0) return;
    state.selectedTradeDate = state.tradeDates[index - 1];
    window.localStorage.setItem('selectedTradeDate', state.selectedTradeDate);
    clearDetailState();
    await loadStocks();
    render();
  });

  document.querySelector('#date-today')?.addEventListener('click', async () => {
    const latestTradeDate = state.tradeDates[0];
    if (!latestTradeDate || latestTradeDate === state.selectedTradeDate) return;
    state.selectedTradeDate = latestTradeDate;
    window.localStorage.setItem('selectedTradeDate', state.selectedTradeDate);
    clearDetailState();
    await loadStocks();
    render();
  });

  document.querySelectorAll('.stock-row').forEach((button) => {
    button.addEventListener('click', async () => {
      const code = button.dataset.code;
      setExpandedCode(state.expandedCode === code ? '' : code);
      render();
      if (state.expandedCode) {
        const detail = await loadDetail(code);
        render();
        await ensureStockAnalysis(code, detail);
        render();
      }
    });
    button.addEventListener('dblclick', () => {
      setExpandedCode('');
      render();
    });
  });

  document.querySelector('#token-form')?.addEventListener('submit', saveToken);
  document.querySelector('#load-qr')?.addEventListener('click', async () => {
    await ensureQrCode();
    startQrPolling();
    render();
  });
  if (state.qrcode?.session_id) {
    startQrPolling();
  }
}

async function bootstrap() {
  try {
    await loadDashboard();
    await loadStocks();
    await restoreExpandedStock();
    await restoreSyncTask();
  } catch (error) {
    console.error(error);
  }
  render();
}

bootstrap();
