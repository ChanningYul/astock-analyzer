function resolveApiBase() {
  const fromStorage = window.localStorage.getItem('apiBase');
  if (fromStorage) return fromStorage.replace(/\/$/, '');
  const fromEnv = import.meta.env.VITE_API_BASE;
  if (fromEnv) return String(fromEnv).replace(/\/$/, '');
  // 默认同源：配合 Vite 代理，远程开发只需转发 5173
  return window.location.origin;
}

export const apiBase = resolveApiBase();

export const wsBase = (() => {
  const base = apiBase || window.location.origin;
  return base.replace(/^http/i, (protocol) => (protocol.toLowerCase() === 'https' ? 'wss' : 'ws'));
})();

export async function request(path, options = {}) {
  const response = await fetch(`${apiBase}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  if (!response.ok) {
    const text = await response.text();
    let message = text || `HTTP ${response.status}`;
    try {
      const parsed = JSON.parse(text);
      if (parsed.detail) {
        message = typeof parsed.detail === 'string' ? parsed.detail : JSON.stringify(parsed.detail);
      }
    } catch {
      // keep raw text
    }
    if (response.status === 404 && message === 'Not Found') {
      message = '接口不存在，请重启后端：uvicorn app.main:app --reload';
    }
    throw new Error(message);
  }
  return response.json();
}

export function formatTradeDate(dateStr) {
  if (!dateStr) return '--';
  const [year, month, day] = String(dateStr).split('-');
  if (!year || !month || !day) return dateStr;
  return `${year}年${month}月${day}日`;
}

export function formatSyncStage(stage) {
  const labels = {
    queued: '排队中',
    starting: '准备启动',
    stock_master: '同步股票基础信息',
    market: '同步当日K线',
    catalog: '检查板块目录',
    mapping: '同步板块映射',
    zsxq: '同步知识星球',
    loading_context: '准备分析上下文',
    llm: '调用 LLM 分析',
    persisting: '保存分析结果',
    finalizing: '整理结果',
    completed: '已完成',
    failed: '失败',
  };
  return labels[stage] || stage || '';
}

export function renderNav(activePage) {
  return `
    <nav class="app-nav">
      <a class="nav-link ${activePage === 'feed' ? 'active' : ''}" href="#/">知识星球</a>
      <a class="nav-link ${activePage === 'stocks' ? 'active' : ''}" href="#/stocks">股票看板</a>
      <a class="nav-link ${activePage === 'data' ? 'active' : ''}" href="#/data">数据管理</a>
    </nav>
  `;
}
