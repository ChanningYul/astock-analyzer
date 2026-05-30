import {
  apiBase,
  formatSyncStage,
  formatTradeDate,
  renderNav,
  request,
  wsBase,
} from './shared.js';

const state = {
  overview: null,
  tasks: {
    market: null,
    sectors: null,
    zsxq: null,
  },
  options: {
    marketTopN: 200,
    zsxqDays: 7,
    sectorsDays: 14,
    sectorsFullRefresh: false,
  },
  sockets: {},
  qrcode: null,
  qrPollTimer: null,
};

const app = document.querySelector('#app');

const SOURCE_CONFIG = {
  market: {
    endpoint: '/api/sync/market',
    buildPayload: () => ({ top_n: state.options.marketTopN }),
  },
  sectors: {
    endpoint: '/api/sync/sectors',
    buildPayload: () => ({
      days: state.options.sectorsDays,
      akshare_full_refresh: state.options.sectorsFullRefresh,
    }),
  },
  zsxq: {
    endpoint: '/api/sync/zsxq',
    buildPayload: () => ({ days: state.options.zsxqDays }),
  },
};

function isTaskBusy(task) {
  return task && (task.status === 'pending' || task.status === 'running');
}

function applyTaskSnapshot(sourceId, task) {
  if (!task) {
    state.tasks[sourceId] = null;
    return;
  }
  state.tasks[sourceId] = {
    task_id: task.task_id || '',
    status: task.status || 'pending',
    stage: task.stage || 'queued',
    progress: Number.isFinite(task.progress) ? task.progress : 0,
    message: task.message || '',
    error: task.error || '',
  };
}

function closeSocket(sourceId) {
  const socket = state.sockets[sourceId];
  if (!socket) return;
  socket.onclose = null;
  socket.close();
  delete state.sockets[sourceId];
}

function connectSocket(sourceId, taskId) {
  if (!taskId) return;
  closeSocket(sourceId);
  const socket = new WebSocket(`${wsBase}/ws/sync/${taskId}`);
  state.sockets[sourceId] = socket;

  socket.onmessage = async (event) => {
    const payload = JSON.parse(event.data);
    applyTaskSnapshot(sourceId, { ...payload, task_id: payload.task_id || taskId });
    render();

    if (payload.status === 'completed') {
      closeSocket(sourceId);
      await loadOverview();
      render();
      return;
    }

    if (payload.status === 'failed') {
      closeSocket(sourceId);
      render();
    }
  };

  socket.onerror = () => {
    applyTaskSnapshot(sourceId, {
      task_id: taskId,
      status: 'failed',
      stage: 'failed',
      progress: 0,
      error: 'WebSocket 连接失败，无法接收同步进度。',
      message: '',
    });
    render();
  };

  socket.onclose = () => {
    if (state.sockets[sourceId] === socket) {
      delete state.sockets[sourceId];
    }
    const task = state.tasks[sourceId];
    if (isTaskBusy(task)) {
      applyTaskSnapshot(sourceId, {
        ...task,
        status: 'failed',
        stage: 'failed',
        error: '连接已断开，请刷新页面后重试。',
        message: '',
      });
      render();
    }
  };
}

async function loadOverview() {
  state.overview = await request('/api/data/sources');
  for (const source of state.overview.sources || []) {
    applyTaskSnapshot(source.id, source.task);
    if (source.task?.task_id && isTaskBusy(source.task)) {
      connectSocket(source.id, source.task.task_id);
    }
  }
}

async function triggerSync(sourceId) {
  const config = SOURCE_CONFIG[sourceId];
  const response = await request(config.endpoint, {
    method: 'POST',
    body: JSON.stringify(config.buildPayload()),
  });
  applyTaskSnapshot(sourceId, response);
  connectSocket(sourceId, response.task_id);
  render();
}

function renderSourceStats(source) {
  const stats = source.stats || {};
  if (source.id === 'market') {
    return `
      <div class="data-stat-grid">
        <div class="data-stat"><span class="data-stat-label">股票数量</span><strong>${stats.stock_profiles || 0}</strong></div>
        <div class="data-stat"><span class="data-stat-label">K线条数</span><strong>${stats.market_bars || 0}</strong></div>
        <div class="data-stat"><span class="data-stat-label">最新交易日</span><strong>${formatTradeDate(stats.latest_trade_date)}</strong></div>
      </div>
    `;
  }
  if (source.id === 'sectors') {
    return `
      <div class="data-stat-grid">
        <div class="data-stat"><span class="data-stat-label">板块数量</span><strong>${stats.sectors || 0}</strong></div>
        <div class="data-stat"><span class="data-stat-label">东财映射</span><strong>${stats.akshare_mappings || 0}</strong></div>
        <div class="data-stat"><span class="data-stat-label">话题映射</span><strong>${stats.classifier_mappings || 0}</strong></div>
      </div>
    `;
  }
  return `
    <div class="data-stat-grid">
      <div class="data-stat"><span class="data-stat-label">话题数量</span><strong>${stats.research_items || 0}</strong></div>
      <div class="data-stat"><span class="data-stat-label">已配置分组</span><strong>${stats.groups || 0}</strong></div>
      <div class="data-stat"><span class="data-stat-label">Token 状态</span><strong>${state.overview?.auth?.login_required ? '未配置' : '已配置'}</strong></div>
    </div>
  `;
}

function renderSourceOptions(source) {
  if (source.id === 'market') {
    return `
      <label class="data-option">
        <span>同步条数上限</span>
        <input type="number" min="50" max="500" step="50" data-option="marketTopN" value="${state.options.marketTopN}" />
      </label>
    `;
  }
  if (source.id === 'sectors') {
    return `
      <label class="data-option">
        <span>投研回溯天数</span>
        <input type="number" min="7" max="30" step="1" data-option="sectorsDays" value="${state.options.sectorsDays}" />
      </label>
      <label class="data-option checkbox-option">
        <input type="checkbox" data-option="sectorsFullRefresh" ${state.options.sectorsFullRefresh ? 'checked' : ''} />
        <span>全量刷新东财板块成分（忽略 TTL）</span>
      </label>
    `;
  }
  return `
    <label class="data-option">
      <span>同步天数</span>
      <input type="number" min="1" max="30" step="1" data-option="zsxqDays" value="${state.options.zsxqDays}" />
    </label>
  `;
}

function renderTaskBlock(sourceId) {
  const task = state.tasks[sourceId];
  if (!task) return '';
  const busy = isTaskBusy(task);
  const progress = Math.max(0, Math.min(100, Number(task.progress) || 0));
  const statusClass = task.error
    ? 'sync-status error'
    : busy
      ? 'sync-status running'
      : task.status === 'completed'
        ? 'sync-status success'
        : 'sync-status';
  const statusText = task.error || task.message;
  return `
    <div class="data-task-block">
      ${statusText ? `<div class="${statusClass}">${statusText}</div>` : ''}
      <div class="sync-meta compact-sync-meta">
        <span>阶段：${formatSyncStage(task.stage)}</span>
        <span>${progress}%</span>
      </div>
      <div class="sync-progress compact-sync-progress">
        <span class="sync-progress-bar" style="width:${progress}%"></span>
      </div>
    </div>
  `;
}

function renderSourceCard(source) {
  const task = state.tasks[source.id];
  const busy = isTaskBusy(task);
  return `
    <section class="panel data-source-card" data-source="${source.id}">
      <div class="data-source-head">
        <div>
          <h2 class="section-title">${source.name}</h2>
          <p class="data-source-desc">${source.description}</p>
        </div>
        <button class="data-sync-btn" data-sync="${source.id}" type="button" ${busy ? 'disabled' : ''}>
          ${busy ? '同步中...' : '开始同步'}
        </button>
      </div>
      ${renderSourceStats(source)}
      <div class="data-source-options">${renderSourceOptions(source)}</div>
      ${renderTaskBlock(source.id)}
    </section>
  `;
}

function renderLoginPanel() {
  if (!state.overview?.auth?.login_required) return '';
  const qr = state.qrcode;
  const qrBox = qr
    ? `<div class="qr-box"><img src="${qr.qr_data_url || ''}" alt="知识星球登录二维码" loading="lazy" /></div>`
    : '<button class="secondary-btn" id="load-qr" type="button">获取登录二维码</button>';
  const guideUrl = qr?.guide_url || (qr?.guide_path ? `${apiBase}${qr.guide_path}` : '');
  return `
    <section class="panel warning-panel">
      <div>
        <h2>知识星球登录</h2>
        <p>同步知识星球数据前，请先配置可用 token。</p>
      </div>
      <div class="login-grid">
        <div class="login-qr-col">
          ${qrBox}
          ${guideUrl ? `<a class="guide-link" href="${guideUrl}" target="_blank" rel="noreferrer">在电脑端打开引导页 →</a>` : ''}
        </div>
        <form id="token-form" class="token-form">
          <label>粘贴 zsxq_access_token</label>
          <textarea name="token" rows="3" placeholder="粘贴 zsxq_access_token"></textarea>
          <button type="submit">保存 token</button>
        </form>
      </div>
    </section>
  `;
}

function render() {
  const sources = state.overview?.sources || [];
  app.innerHTML = `
    <main class="layout data-layout">
      ${renderNav('data')}
      <section class="panel hero-panel">
        <div class="hero-copy">
          <h1 class="data-page-title">数据管理</h1>
          <p>三类数据源独立同步，可按需分别触发。各流程互不影响，可并行执行。</p>
        </div>
        <button class="secondary-btn" id="refresh-overview" type="button">刷新统计</button>
      </section>
      ${renderLoginPanel()}
      ${sources.map(renderSourceCard).join('') || '<section class="panel"><div class="empty-inline">正在加载数据源信息...</div></section>'}
    </main>
  `;

  document.querySelector('#refresh-overview')?.addEventListener('click', async () => {
    const button = document.querySelector('#refresh-overview');
    if (button) {
      button.disabled = true;
      button.textContent = '刷新中...';
    }
    try {
      await loadOverview();
      render();
    } catch (error) {
      alert(error.message || '刷新失败');
    } finally {
      if (button) {
        button.disabled = false;
        button.textContent = '刷新统计';
      }
    }
  });

  document.querySelectorAll('[data-sync]').forEach((button) => {
    button.addEventListener('click', async () => {
      const sourceId = button.dataset.sync;
      button.disabled = true;
      button.textContent = '同步中...';
      try {
        await triggerSync(sourceId);
      } catch (error) {
        applyTaskSnapshot(sourceId, {
          status: 'failed',
          stage: 'failed',
          progress: 0,
          error: error.message || '同步失败',
          message: '',
        });
        alert(error.message || '同步失败');
        render();
      }
    });
  });

  document.querySelectorAll('[data-option]').forEach((input) => {
    input.addEventListener('change', () => {
      const key = input.dataset.option;
      if (input.type === 'checkbox') {
        state.options[key] = input.checked;
      } else {
        state.options[key] = Number(input.value) || state.options[key];
      }
    });
  });

  document.querySelector('#token-form')?.addEventListener('submit', async (event) => {
    event.preventDefault();
    const formData = new FormData(event.currentTarget);
    const token = String(formData.get('token') || '').trim();
    if (!token) return;
    await request('/api/zsxq/token', {
      method: 'POST',
      body: JSON.stringify({ token }),
    });
    state.qrcode = null;
    await loadOverview();
    render();
  });

  document.querySelector('#load-qr')?.addEventListener('click', async () => {
    state.qrcode = await request('/api/zsxq/login/qrcode', { method: 'POST' });
    render();
    startQrPolling();
  });

  if (state.qrcode?.session_id) {
    startQrPolling();
  }
}

function startQrPolling() {
  if (state.qrPollTimer || !state.qrcode?.session_id) return;
  const sid = state.qrcode.session_id;
  state.qrPollTimer = setInterval(async () => {
    try {
      const res = await request(`/api/zsxq/login/status/${sid}`);
      if (res.status === 'completed') {
        clearInterval(state.qrPollTimer);
        state.qrPollTimer = null;
        state.qrcode = null;
        await loadOverview();
        render();
      }
    } catch {
      // ignore poll errors
    }
  }, 3000);
}

export async function initDataSourcesPage() {
  Object.keys(state.sockets).forEach(closeSocket);
  try {
    await loadOverview();
  } catch (error) {
    console.error(error);
    app.innerHTML = `
      <main class="layout data-layout">
        ${renderNav('data')}
        <section class="panel warning-panel">
          <h2>加载失败</h2>
          <p>${error.message || '无法连接后端 API'}</p>
          <button class="secondary-btn" id="retry-load" type="button">重试</button>
        </section>
      </main>
    `;
    document.querySelector('#retry-load')?.addEventListener('click', () => {
      initDataSourcesPage().catch(console.error);
    });
    return;
  }
  render();
}

export function teardownDataSourcesPage() {
  if (state.qrPollTimer) {
    clearInterval(state.qrPollTimer);
    state.qrPollTimer = null;
  }
  Object.keys(state.sockets).forEach(closeSocket);
}
