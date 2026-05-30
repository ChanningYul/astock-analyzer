import { formatTradeDate, renderNav, request } from './shared.js';

const LS_SECTORS = 'researchFeedPinsSectors';
const LS_STOCKS = 'researchFeedPinsStocks';

const state = {
  date: '',
  mode: 'sector', // sector | stock
  meta: null,
  posts: [],
  loadingMeta: false,
  loadingPosts: false,
  error: '',
  hotPanelOpen: false,
  allSectors: [],
  hotSectorDraft: '',
  hotStockDraft: '',
  sectorSuggestTimer: null,
  stockSuggestTimer: null,
  stockSearchGen: 0,
};

const app = document.querySelector('#app');

function loadJson(key, fallback) {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return fallback;
    const v = JSON.parse(raw);
    return Array.isArray(v) ? v : fallback;
  } catch {
    return fallback;
  }
}

function saveJson(key, arr) {
  window.localStorage.setItem(key, JSON.stringify(arr));
}

function getPins() {
  return {
    sectors: loadJson(LS_SECTORS, []),
    stocks: loadJson(LS_STOCKS, []),
  };
}

function orderBuckets(buckets, pinnedIds) {
  const byKey = new Map((buckets || []).map((b) => [b.key, b]));
  const seen = new Set();
  const out = [];
  for (const pk of pinnedIds) {
    const b = byKey.get(pk);
    if (b) {
      out.push(b);
      seen.add(b.key);
    }
  }
  for (const b of buckets || []) {
    if (!seen.has(b.key)) out.push(b);
  }
  return out;
}

/** 把「仅热门配置、当日尚无 bucket」的补充为 0 条占位标签 */
function augmentBuckets(rawBuckets, pinnedIds, mode) {
  const map = new Map((rawBuckets || []).map((b) => [b.key, { ...b }]));
  for (const pk of pinnedIds) {
    if (map.has(pk)) continue;
    if (mode === 'sector') {
      const cat = state.allSectors.find((s) => s.sector_id === pk);
      map.set(pk, {
        key: pk,
        label: cat?.name || pk,
        last_published_at: null,
        post_count: 0,
      });
    } else {
      map.set(pk, { key: pk, label: pk, last_published_at: null, post_count: 0 });
    }
  }
  return Array.from(map.values());
}

/** 在热门中优先选当日有帖子且更新时间最新的一条；仅有空热门占位时选第一个热门；否则任选列表第一项 */
function pickDefaultKey(orderedBuckets, pinnedIds) {
  if (!orderedBuckets.length) return '';

  const pinsWithPosts = pinnedIds.filter((pk) => {
    const b = orderedBuckets.find((x) => x.key === pk);
    return b && b.post_count > 0;
  });
  const evaluateIds = pinsWithPosts.length
    ? pinsWithPosts
    : pinnedIds.filter((pk) => orderedBuckets.some((b) => b.key === pk));

  if (evaluateIds.length) {
    let bestKey = evaluateIds[0];
    let bestTs = -1;
    for (const pk of evaluateIds) {
      const b = orderedBuckets.find((x) => x.key === pk);
      if (!b) continue;
      const t = Date.parse(b.last_published_at || '') || 0;
      if (t >= bestTs) {
        bestTs = t;
        bestKey = pk;
      }
    }
    return bestKey;
  }
  return orderedBuckets[0].key;
}

function escapeHtml(str) {
  return String(str ?? '').replace(/[&<>"']/g, (c) =>
    ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;',
    })[c]);
}

function fmtMatchSources(sources) {
  if (!sources?.length) return '';
  const parts = sources.map((s) => {
    if (s === 'sector_name') return '正文含板块名';
    if (s === 'mentioned_stock') return '正文提及个股';
    const m = /^via_stock=(.+)$/.exec(s);
    if (m) return `经由个股 ${m[1]} 映射板块`;
    return s;
  });
  return parts.join(' · ');
}

function clearSectorSuggestTimer() {
  if (state.sectorSuggestTimer) {
    clearTimeout(state.sectorSuggestTimer);
    state.sectorSuggestTimer = null;
  }
}

function clearStockSuggestTimer() {
  if (state.stockSuggestTimer) {
    clearTimeout(state.stockSuggestTimer);
    state.stockSuggestTimer = null;
  }
}

/** substring 最优；空格多词需全文同时包含；亦可按字符顺序子序列匹配（拆字容错） */
function fuzzySectorScore(haystack, needleRaw) {
  const needle = needleRaw.trim();
  if (!needle) return -1;
  const hl = haystack.trim().toLowerCase();
  const parts = needle.trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return -1;

  if (parts.length > 1) {
    let score = 0;
    let from = 0;
    for (const p of parts) {
      const pl = p.toLowerCase();
      const ix = hl.indexOf(pl, from);
      if (ix < 0) return -1;
      score += 2000 - Math.min(ix, 1999);
      from = ix + pl.length;
    }
    return score;
  }

  const nl = parts[0].toLowerCase();
  const ixFull = hl.indexOf(nl);
  if (ixFull >= 0) return 10000 - Math.min(ixFull, 9999);

  let j = 0;
  for (let i = 0; i < hl.length && j < nl.length; i += 1) {
    if (hl[i] === nl[j]) j += 1;
  }
  return j === nl.length ? 1500 : -1;
}

function filterSectorsFuzzy(sectors, query, limit = 48) {
  const q = query.trim();
  if (!q) return [];
  return sectors
    .map((s) => ({
      item: s,
      sc: fuzzySectorScore(`${s.name || ''} ${s.sector_id || ''}`, q),
    }))
    .filter((x) => x.sc >= 0)
    .sort((a, b) => b.sc - a.sc)
    .slice(0, limit)
    .map((x) => x.item);
}

function sectorChipLabel(sectorId) {
  const found = state.allSectors.find((s) => s.sector_id === sectorId);
  return found?.name ? `${found.name}` : sectorId;
}

function renderSectorSuggestionsHtml(matches) {
  if (!matches.length) {
    return '<div class="search-suggest-empty muted">未匹配到板块</div>';
  }
  return matches
    .map(
      (s) => `
        <button type="button" class="search-suggest-item" data-pick-sector="${escapeHtml(s.sector_id)}">
          <span class="suggest-title">${escapeHtml(s.name || s.sector_id)}</span>
          <span class="suggest-meta">${escapeHtml(s.sector_type || '')}${s.sector_id ? ` · ${escapeHtml(s.sector_id)}` : ''}</span>
        </button>`,
    )
    .join('');
}

function updateSectorSuggestionsUi(root) {
  const box = root.querySelector('#hotSectorSuggest');
  if (!box) return;
  const q = state.hotSectorDraft.trim();
  box.classList.add('open');
  if (!q) {
    box.innerHTML = '<div class="search-suggest-hint muted">输入板块关键词，前端实时模糊筛选</div>';
    return;
  }
  box.innerHTML = renderSectorSuggestionsHtml(filterSectorsFuzzy(state.allSectors, q, 48));
}

async function updateStockSuggestionsApi(root, text) {
  const box = root.querySelector('#hotStockSuggest');
  if (!box) return;

  clearStockSuggestTimer();

  const q = text.trim();
  box.classList.add('open');
  if (!q) {
    box.innerHTML = '<div class="search-suggest-hint muted">输入代码或简称，防抖请求服务端</div>';
    return;
  }

  box.innerHTML = '<div class="search-suggest-hint muted">检索中…</div>';

  state.stockSuggestTimer = setTimeout(async () => {
    state.stockSuggestTimer = null;
    const myGen = ++state.stockSearchGen;
    try {
      const data = await request(`/api/stocks/search?q=${encodeURIComponent(q)}`);
      if (myGen !== state.stockSearchGen) return;
      const rows = data.items || [];
      if (!rows.length) {
        box.innerHTML = '<div class="search-suggest-empty muted">无匹配个股</div>';
        return;
      }
      box.innerHTML = rows
        .map(
          (row) =>
            `<button type="button" class="search-suggest-item" data-pick-stock="${escapeHtml(row.code)}">
               <span class="suggest-title">${escapeHtml(row.name || '')}</span>
               <span class="suggest-meta">${escapeHtml(row.code)}</span>
             </button>`,
        )
        .join('');
    } catch {
      if (myGen !== state.stockSearchGen) return;
      box.innerHTML = '<div class="search-suggest-empty muted">检索失败</div>';
    }
  }, 180);
}

function syncAfterPinnedChange(kind) {
  state.hotPanelOpen = true;
  renderSync();
  if (!state.meta) return;
  const pins = getPins();
  if (kind === 'sector') {
    const merged = augmentBuckets(state.meta.sectors, pins.sectors, 'sector');
    const ordered = orderBuckets(merged, pins.sectors);
    selectedBucketKey = pickDefaultKey(ordered, pins.sectors);
  } else {
    const merged = augmentBuckets(state.meta.stocks, pins.stocks, 'stock');
    const ordered = orderBuckets(merged, pins.stocks);
    selectedBucketKey = pickDefaultKey(ordered, pins.stocks);
  }
  fetchPosts();
}

function bindHotSearchCombos(root) {
  const panel = root.querySelector('.feed-hot-panel');
  if (!panel) return;

  let sectorBlurT;
  let stockBlurT;

  const secIn = panel.querySelector('#hotSectorSearch');
  if (secIn) {
    secIn.value = state.hotSectorDraft;
    secIn.addEventListener('input', () => {
      state.hotSectorDraft = secIn.value;
      clearSectorSuggestTimer();
      state.sectorSuggestTimer = setTimeout(() => {
        state.sectorSuggestTimer = null;
        updateSectorSuggestionsUi(root);
      }, 120);
    });
    secIn.addEventListener('focus', () => {
      clearTimeout(sectorBlurT);
      updateSectorSuggestionsUi(root);
    });
    secIn.addEventListener('blur', () => {
      sectorBlurT = setTimeout(() => {
        const box = root.querySelector('#hotSectorSuggest');
        if (box) box.classList.remove('open');
      }, 200);
    });
  }

  const stkIn = panel.querySelector('#hotStockSearch');
  if (stkIn) {
    stkIn.value = state.hotStockDraft;
    stkIn.addEventListener('input', () => {
      state.hotStockDraft = stkIn.value;
      updateStockSuggestionsApi(root, stkIn.value);
    });
    stkIn.addEventListener('focus', () => {
      clearTimeout(stockBlurT);
      updateStockSuggestionsApi(root, stkIn.value);
    });
    stkIn.addEventListener('blur', () => {
      stockBlurT = setTimeout(() => {
        const box = root.querySelector('#hotStockSuggest');
        if (box) box.classList.remove('open');
      }, 200);
    });
  }

  panel.addEventListener('mousedown', (ev) => {
    const pickS = ev.target.closest('[data-pick-sector]');
    if (pickS && panel.contains(pickS)) {
      ev.preventDefault();
      const id = pickS.getAttribute('data-pick-sector');
      if (!id) return;
      const arr = [...loadJson(LS_SECTORS, [])];
      if (!arr.includes(id)) arr.push(id);
      saveJson(LS_SECTORS, arr);
      state.hotSectorDraft = '';
      syncAfterPinnedChange('sector');
    }
    const pickK = ev.target.closest('[data-pick-stock]');
    if (pickK && panel.contains(pickK)) {
      ev.preventDefault();
      const code = pickK.getAttribute('data-pick-stock');
      if (!code) return;
      const arr = [...loadJson(LS_STOCKS, [])];
      if (!arr.includes(code)) arr.push(code);
      saveJson(LS_STOCKS, arr);
      state.hotStockDraft = '';
      syncAfterPinnedChange('stock');
    }
  });

  updateSectorSuggestionsUi(root);
  updateStockSuggestionsApi(root, state.hotStockDraft);
}

let selectedBucketKey = '';

async function fetchMeta(dateStr) {
  state.loadingMeta = true;
  state.error = '';
  renderSync();
  try {
    const qs = dateStr ? `?date=${encodeURIComponent(dateStr)}` : '';
    const data = await request(`/api/research/daily-meta${qs}`);
    state.meta = data;
    state.date = data.date || dateStr;
    const pins = getPins();
    const pinList = pins[state.mode === 'sector' ? 'sectors' : 'stocks'];
    const raw = state.mode === 'sector' ? data.sectors : data.stocks;
    const merged = augmentBuckets(raw, pinList, state.mode);
    const ordered = orderBuckets(merged, pinList);
    const nextKey = pickDefaultKey(ordered, pinList);
    if (!ordered.some((b) => b.key === selectedBucketKey)) {
      selectedBucketKey = nextKey;
    }
  } catch (e) {
    state.error = e.message || String(e);
    state.meta = null;
  } finally {
    state.loadingMeta = false;
    renderSync();
  }
}

async function fetchPosts() {
  if (!state.date || !selectedBucketKey) {
    state.posts = [];
    renderSync();
    return;
  }
  state.loadingPosts = true;
  state.error = '';
  renderSync();
  try {
    const params = new URLSearchParams({
      date: state.date,
      group_by: state.mode,
      key: selectedBucketKey,
    });
    const data = await request(`/api/research/daily-posts?${params.toString()}`);
    state.posts = data.items || [];
  } catch (e) {
    state.error = e.message || String(e);
    state.posts = [];
  } finally {
    state.loadingPosts = false;
    renderSync();
  }
}

function togglePin(key) {
  const storageKey = state.mode === 'sector' ? LS_SECTORS : LS_STOCKS;
  const arr = [...loadJson(storageKey, [])];
  const i = arr.indexOf(key);
  if (i >= 0) arr.splice(i, 1);
  else arr.push(key);
  saveJson(storageKey, arr);
}

function attachHandlers(root) {
  const dateEl = root.querySelector('#researchDate');
  if (dateEl) {
    dateEl.addEventListener('change', async () => {
      selectedBucketKey = '';
      await fetchMeta(dateEl.value);
      await fetchPosts();
    });
  }

  root.querySelectorAll('[data-feed-mode]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const mode = btn.getAttribute('data-feed-mode');
      if (mode === state.mode) return;
      state.mode = mode;
      const pins = getPins();
      const pinList = pins[state.mode === 'sector' ? 'sectors' : 'stocks'];
      const raw = state.mode === 'sector' ? state.meta?.sectors : state.meta?.stocks;
      const merged = augmentBuckets(raw || [], pinList, state.mode);
      const ordered = orderBuckets(merged, pinList);
      selectedBucketKey = pickDefaultKey(ordered, pinList);
      renderSync();
      await fetchPosts();
    });
  });

  root.querySelectorAll('[data-bucket-key]').forEach((btn) => {
    btn.addEventListener('click', async (ev) => {
      if (ev.target.closest('[data-pin-bucket]')) return;
      const k = btn.getAttribute('data-bucket-key');
      if (!k || k === selectedBucketKey) return;
      selectedBucketKey = k;
      renderSync();
      await fetchPosts();
    });
  });

  root.querySelectorAll('[data-pin-bucket]').forEach((pinBtn) => {
    pinBtn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      const k = pinBtn.getAttribute('data-pin-bucket');
      if (!k) return;
      togglePin(k);
      renderSync();
      if (state.meta) fetchPosts();
    });
  });

  const hotBtn = root.querySelector('#openHotSettings');
  if (hotBtn) {
    hotBtn.addEventListener('click', () => {
      state.hotPanelOpen = !state.hotPanelOpen;
      renderSync();
    });
  }

  bindHotSearchCombos(root);

  root.querySelectorAll('[data-remove-pin]').forEach((b) => {
    b.addEventListener('click', () => {
      const k = b.getAttribute('data-remove-pin');
      const which = b.getAttribute('data-pin-type');
      const sk = which === 'stock' ? LS_STOCKS : LS_SECTORS;
      const arr = loadJson(sk, []).filter((x) => x !== k);
      saveJson(sk, arr);
      renderSync();
      if (state.meta) fetchPosts();
    });
  });
}

function renderBucketTabs() {
  if (!state.meta) return '<p class="muted">暂无数据</p>';
  const pins = getPins();
  const pinList = pins[state.mode === 'sector' ? 'sectors' : 'stocks'];
  const raw = state.mode === 'sector' ? state.meta.sectors : state.meta.stocks;
  const merged = augmentBuckets(raw || [], pinList, state.mode);
  if (!merged.length) {
    return `<p class="muted">该日暂无帖子分类，可先同步知识星球或在「热门设置」中添加板块/代码。</p>`;
  }
  const ordered = orderBuckets(merged, pinList);
  const pinSet = new Set(pinList);

  return `
    <div class="feed-bucket-scroll" role="tablist">
      ${ordered
        .map((b) => {
          const active = b.key === selectedBucketKey;
          const pinned = pinSet.has(b.key);
          return `
            <div class="feed-bucket ${active ? 'active' : ''}" data-bucket-key="${escapeHtml(b.key)}" role="tab" aria-selected="${active}">
              <button type="button" class="feed-pin ${pinned ? 'pinned' : ''}" data-pin-bucket="${escapeHtml(b.key)}" title="${pinned ? '取消热门' : '设为热门'}">★</button>
              <span class="feed-bucket-label">${escapeHtml(b.label)}</span>
              <span class="feed-bucket-count">${b.post_count}</span>
            </div>
          `;
        })
        .join('')}
    </div>
  `;
}

function renderPosts() {
  if (state.loadingPosts) return '<p class="muted">加载帖子中…</p>';
  if (!state.posts.length) return '<p class="muted">当前分类下暂无帖子。</p>';
  return state.posts
    .map((p) => {
      const time = p.published_at ? p.published_at.replace('T', ' ').slice(0, 19) : '--';
      const ms = fmtMatchSources(p.match_sources);
      const stocks =
        p.stock_codes_detail?.map((x) => `${escapeHtml(x.name)}(${escapeHtml(x.code)})`).join('、') || '';
      const bodyRaw = String(p.content || '');
      const body =
        escapeHtml(bodyRaw).slice(0, 2000) + (bodyRaw.length > 2000 ? '…' : '');
      return `
        <article class="feed-post panel">
          <header class="feed-post-head">
            <h3 class="feed-post-title">${escapeHtml(p.title || '（无标题）')}</h3>
            <div class="feed-post-meta">
              <span>${escapeHtml(p.group_name || '')}</span>
              <time datetime="${escapeHtml(p.published_at || '')}">${escapeHtml(time)}</time>
            </div>
          </header>
          ${ms ? `<div class="feed-match">${escapeHtml(ms)}</div>` : ''}
          ${stocks ? `<div class="feed-stocks">${escapeHtml(stocks)}</div>` : ''}
          <div class="feed-body">${body}</div>
        </article>
      `;
    })
    .join('');
}

async function ensureSectorsCatalog() {
  if (state.allSectors.length) return;
  try {
    const data = await request('/api/sectors');
    state.allSectors = data.items || [];
  } catch {
    state.allSectors = [];
  }
}

function renderSync() {
  const pins = getPins();

  app.innerHTML = `
    <div class="layout">
      ${renderNav('feed')}
      <section class="panel feed-hero">
        <div class="hero-title-row">
          <div>
            <p class="eyebrow">知识星球 · 当日投研流</p>
            <h1 class="feed-page-title">${formatTradeDate(state.date)}</h1>
            <p class="muted">自然日的划分以上海时区为准；列表按发布时间倒序。归类规则：正文出现板块全称，或由文中识别的个股取其主映射板块。</p>
          </div>
          <button type="button" class="nav-btn" id="openHotSettings">${state.hotPanelOpen ? '收起热门设置' : '热门设置'}</button>
        </div>
        <div class="date-switcher feed-date-row">
          <label for="researchDate">选择日期</label>
          <input type="date" id="researchDate" value="${escapeHtml(state.date)}" />
        </div>
        ${
          state.hotPanelOpen
            ? `
        <div class="feed-hot-panel panel">
          <p class="muted" style="margin-top:0">热门项会排到分类导航最前；若在热门中配置了当天有数据的分类，默认展示其中「站内最新帖子」时间最晚的那一个。</p>
          <div class="feed-hot-grid">
            <div>
              <strong>热门板块（${pins.sectors.length}）</strong>
              <div class="pin-chip-row">
                ${pins.sectors.map((id) => `<span class="pin-chip">${escapeHtml(sectorChipLabel(id))}<span class="pin-chip-code">${escapeHtml(id)}</span><button type="button" data-remove-pin="${escapeHtml(id)}" data-pin-type="sector" aria-label="移除">×</button></span>`).join('') || '<span class="muted">暂无</span>'}
              </div>
              <div class="search-combo">
                <input type="text" id="hotSectorSearch" maxlength="120" autocomplete="off" spellcheck="false" placeholder="模糊搜索板块名（实时）…" aria-label="搜索板块" />
                <div id="hotSectorSuggest" class="search-suggest-list"></div>
              </div>
            </div>
            <div>
              <strong>热门个股（${pins.stocks.length}）</strong>
              <div class="pin-chip-row">
                ${pins.stocks.map((c) => `<span class="pin-chip">${escapeHtml(c)} <button type="button" data-remove-pin="${escapeHtml(c)}" data-pin-type="stock" aria-label="移除">×</button></span>`).join('') || '<span class="muted">暂无</span>'}
              </div>
              <div class="search-combo">
                <input type="text" id="hotStockSearch" maxlength="64" autocomplete="off" spellcheck="false" placeholder="代码或简称（防抖检索）…" aria-label="搜索股票" />
                <div id="hotStockSuggest" class="search-suggest-list"></div>
              </div>
            </div>
          </div>
        </div>`
            : ''
        }
        ${state.error ? `<div class="warning-panel">${escapeHtml(state.error)}</div>` : ''}
        ${state.loadingMeta ? '<p class="muted">加载元数据…</p>' : ''}
        <div class="feed-main-tabs">
          <button type="button" class="filter-chip ${state.mode === 'sector' ? 'active' : ''}" data-feed-mode="sector">板块分类</button>
          <button type="button" class="filter-chip ${state.mode === 'stock' ? 'active' : ''}" data-feed-mode="stock">个股分类</button>
        </div>
      </section>

      ${!state.loadingMeta && state.meta ? `<section class="panel feed-buckets-panel">${renderBucketTabs()}</section>` : ''}

      <section class="feed-posts">${renderPosts()}</section>
    </div>
  `;
  attachHandlers(app);
}

export async function initResearchFeedPage() {
  selectedBucketKey = '';
  await ensureSectorsCatalog();
  await fetchMeta('');
  await fetchPosts();
}

export function teardownResearchFeedPage() {
  clearSectorSuggestTimer();
  clearStockSuggestTimer();
  state.meta = null;
  state.posts = [];
  state.error = '';
  state.hotPanelOpen = false;
}
