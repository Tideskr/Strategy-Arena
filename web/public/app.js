import { getScheduleTiming } from './js/time.js';
import { buildCliVerifyCommand, verifyProofInBrowser } from './js/verify.js';
import {
  STATUS_META,
  renderManifest,
  renderPodium,
  renderStandingsTable,
  renderSummaryStats,
} from './js/render.js';

const $ = (id) => document.getElementById(id);

const state = {
  snapshot: null,
  availableDays: [],
  selectedDay: null,
  sortKey: 'rank',
  sortDir: 'asc',
  searchQuery: '',
  pinnedGroup: null,
  requestSeq: 0,
};

/* ---------- Theme Management ---------- */
function initTheme() {
  try {
    const saved = localStorage.getItem('arena-theme');
    if (saved === 'light' || saved === 'dark') {
      document.documentElement.dataset.theme = saved;
    }
  } catch {
    // Ignore storage restrictions in private browsing modes.
  }

  $('theme-toggle').addEventListener('click', () => {
    const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
    const current = document.documentElement.dataset.theme || (prefersDark ? 'dark' : 'light');
    const next = current === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem('arena-theme', next);
    } catch {
      // Ignore storage restrictions.
    }
  });
}

/* ---------- Toast Feedback ---------- */
function showToast(message, kind = 'info') {
  const region = $('toast-region');
  const toast = document.createElement('div');
  toast.className = `toast toast-${kind}`;
  toast.textContent = message;
  region.append(toast);
  window.setTimeout(() => {
    toast.remove();
  }, 3000);
}

async function copyText(text, successMsg) {
  try {
    await navigator.clipboard.writeText(text);
    showToast(successMsg, 'success');
  } catch {
    showToast('复制失败，请手动选中复制', 'error');
  }
}

/* ---------- URL Sync ---------- */
function readDayFromUrl() {
  const day = new URLSearchParams(window.location.search).get('day');
  return day && /^20\d{2}-\d{2}-\d{2}$/.test(day) ? day : null;
}

function syncDayToUrl(day, today) {
  const url = new URL(window.location.href);
  if (!day || day === today) {
    url.searchParams.delete('day');
  } else {
    url.searchParams.set('day', day);
  }
  window.history.replaceState(null, '', url.pathname + url.search);
}

/* ---------- Clock & Schedule ---------- */
function updateClock() {
  const timing = getScheduleTiming(Date.now(), state.snapshot);
  $('beijing-clock').textContent = timing.clockText;
  $('freeze-countdown').textContent = timing.freezeCountdown;
  $('freeze-target').textContent = timing.freezeTarget;
  $('release-label').textContent = timing.releaseLabel;
  $('release-countdown').textContent = timing.releaseCountdown;
  $('release-target').textContent = timing.releaseTarget;
}

/* ---------- Date Controls ---------- */
function updateDateControls(snapshot) {
  const select = $('day-select');
  const uniqueDays = [...new Set([snapshot.today, ...(snapshot.days || []), snapshot.day])]
    .filter(Boolean)
    .sort((a, b) => b.localeCompare(a));

  const unchanged =
    uniqueDays.length === state.availableDays.length &&
    uniqueDays.every((d, i) => d === state.availableDays[i]);

  if (!unchanged) {
    state.availableDays = uniqueDays;
    select.replaceChildren(
      ...uniqueDays.map((d) => {
        const label = d === snapshot.today ? `${d}（今日）` : d;
        return new Option(label, d, false, d === snapshot.day);
      }),
    );
  }
  select.value = snapshot.day;

  const idx = uniqueDays.indexOf(snapshot.day);
  $('prev-day').disabled = idx < 0 || idx >= uniqueDays.length - 1;
  $('next-day').disabled = idx <= 0;
  $('today-btn').hidden = snapshot.day === snapshot.today;
}

/* ---------- Sort Header UI ---------- */
function updateSortIndicators() {
  document.querySelectorAll('.sort-btn').forEach((btn) => {
    const key = btn.dataset.sort;
    const isActive = key === state.sortKey;
    btn.classList.toggle('is-active', isActive);
    const indicator = btn.querySelector('.sort-indicator');
    indicator.textContent = isActive ? (state.sortDir === 'asc' ? '▲' : '▼') : '↕';
  });
}

function togglePinGroup(group) {
  state.pinnedGroup = state.pinnedGroup === group ? null : group;
  rerenderBoardViews();
}

function rerenderBoardViews() {
  if (!state.snapshot?.rows?.length) return;
  updateSortIndicators();

  const gamesPerGroup = state.snapshot.manifest?.games_per_group || null;
  const isSearching = Boolean(state.searchQuery.trim());

  if (isSearching) {
    $('podium-section').hidden = true;
  } else {
    renderPodium({
      rows: state.snapshot.rows,
      gamesPerGroup,
      pinnedGroup: state.pinnedGroup,
      onTogglePin: togglePinGroup,
    });
  }

  renderStandingsTable({
    rows: state.snapshot.rows,
    gamesPerGroup,
    sortKey: state.sortKey,
    sortDir: state.sortDir,
    searchQuery: state.searchQuery,
    pinnedGroup: state.pinnedGroup,
    onTogglePin: togglePinGroup,
  });
}

/* ---------- Main Snapshot Render ---------- */
function renderSnapshot(snapshot) {
  state.snapshot = snapshot;
  state.selectedDay = snapshot.day;

  const meta = STATUS_META[snapshot.status] || {
    label: '状态未知',
    badgeClass: 'status-neutral',
    title: '状态未知',
    desc: '未能识别当前场次状态，请稍后刷新。',
  };

  $('status-badge').className = `status-badge ${meta.badgeClass}`;
  $('status-text').textContent = meta.label;
  $('status-sub').textContent = snapshot.day === snapshot.today
    ? `今日场次 · ${snapshot.day}`
    : `归档场次 · ${snapshot.day}`;

  $('config-primary').textContent = `${snapshot.groups} 组 · ${snapshot.rounds} 轮`;
  $('config-secondary').textContent = `${snapshot.seed_count} 个独立种子 · ${snapshot.aggregation === 'sum' ? '总分相加' : '取最高分'}`;

  $('board-subtitle').textContent = `${snapshot.day} · ${snapshot.groups} 组参赛 · ${snapshot.rounds} 轮 · ${snapshot.seed_count} 种子`;

  updateDateControls(snapshot);
  updateClock();

  const hasRows = snapshot.status === 'published' && Array.isArray(snapshot.rows) && snapshot.rows.length > 0;
  $('summary-inline').hidden = !hasRows;
  $('table-toolbar').hidden = !hasRows;
  $('state-panel').hidden = hasRows;
  $('state-retry').hidden = true;
  $('audit-grid').hidden = !hasRows;

  if (!hasRows) {
    $('podium-section').hidden = true;
    $('table-wrap').hidden = true;
    $('table-footnote').hidden = true;
    $('empty-filter-msg').hidden = true;
    $('state-title').textContent = meta.title;
    $('state-desc').textContent = meta.desc;
    return;
  }

  renderSummaryStats(snapshot.rows, snapshot.manifest);
  rerenderBoardViews();
  renderManifest(snapshot, copyText);

  // Proof section
  const isSigned = snapshot.verification === 'signed' && Boolean(snapshot.proof);
  $('proof-signed-body').hidden = !isSigned;
  $('proof-unsigned-body').hidden = isSigned;
  $('verify-result').textContent = '';
  $('verify-result').className = 'verify-result';

  if (isSigned) {
    $('verify-badge').textContent = 'Ed25519 已签名';
    $('verify-badge').className = 'inline-tag tag-accent';
    $('proof-key-id').textContent = snapshot.proof.key_id;
    $('proof-key-id').title = snapshot.proof.key_id;
    $('download-proof-link').href = `/api/proof?day=${encodeURIComponent(snapshot.day)}`;
    $('download-proof-link').download = `arena-${snapshot.day}.json`;
    $('cli-command').textContent = buildCliVerifyCommand(snapshot.day);
  } else {
    $('verify-badge').textContent = '旧版未签名';
    $('verify-badge').className = 'inline-tag tag-warn';
    $('proof-unsigned-text').textContent = snapshot.verification === 'legacy_unsigned'
      ? '该场次为旧版历史榜单，未附带 Ed25519 签名。按协议不因系统升级回溯补签历史榜。'
      : '当前场次无可用的签名信封。';
  }
}

function renderFetchError(message) {
  $('status-badge').className = 'status-badge status-error';
  $('status-text').textContent = '暂不可用';
  $('status-sub').textContent = '数据同步失败';
  $('podium-section').hidden = true;
  $('summary-inline').hidden = true;
  $('table-toolbar').hidden = true;
  $('table-wrap').hidden = true;
  $('table-footnote').hidden = true;
  $('empty-filter-msg').hidden = true;
  $('audit-grid').hidden = true;
  $('state-panel').hidden = false;
  $('state-title').textContent = '暂时无法获取联赛信息';
  $('state-desc').textContent = message || '网络连接异常或公开服务暂不可用，请稍后重试。';
  $('state-retry').hidden = false;
}

/* ---------- Data Fetching ---------- */
async function loadLeague(day, { updateUrl = true, silent = false } = {}) {
  const seq = ++state.requestSeq;
  try {
    const endpoint = day ? `/api/league?day=${encodeURIComponent(day)}` : '/api/league';
    const res = await fetch(endpoint, { credentials: 'omit' });
    if (!res.ok) {
      let errMsg = `服务返回状态码 ${res.status}`;
      try {
        const body = await res.json();
        if (body?.error === 'no league for this date') {
          errMsg = `日期 ${day} 尚无联赛记录。`;
        } else if (body?.error) {
          errMsg = `无法加载：${body.error}`;
        }
      } catch {
        // Ignore JSON parse errors on error body.
      }
      throw new Error(errMsg);
    }

    const data = await res.json();
    if (seq !== state.requestSeq) return;

    renderSnapshot(data);
    if (updateUrl) {
      syncDayToUrl(data.day, data.today);
    }
  } catch (err) {
    if (seq !== state.requestSeq) return;
    if (!silent || !state.snapshot) {
      renderFetchError(err.message);
    }
  }
}

function shouldAutoRefresh() {
  if (!state.snapshot) return true;
  const isFinal = ['published', 'empty', 'expired'].includes(state.snapshot.status);
  if (state.snapshot.day !== state.snapshot.today && isFinal) {
    return false;
  }
  return !isFinal || state.snapshot.day === state.snapshot.today;
}

/* ---------- Event Wiring ---------- */
function bindEvents() {
  $('day-select').addEventListener('change', (e) => {
    loadLeague(e.target.value);
  });

  $('prev-day').addEventListener('click', () => {
    const idx = state.availableDays.indexOf(state.selectedDay);
    if (idx >= 0 && idx < state.availableDays.length - 1) {
      loadLeague(state.availableDays[idx + 1]);
    }
  });

  $('next-day').addEventListener('click', () => {
    const idx = state.availableDays.indexOf(state.selectedDay);
    if (idx > 0) {
      loadLeague(state.availableDays[idx - 1]);
    }
  });

  $('today-btn').addEventListener('click', () => {
    loadLeague(undefined);
  });

  $('refresh-btn').addEventListener('click', async () => {
    const target = state.snapshot && state.selectedDay !== state.snapshot.today ? state.selectedDay : undefined;
    await loadLeague(target);
    showToast('已刷新联赛数据', 'info');
  });

  $('state-retry').addEventListener('click', () => {
    loadLeague(state.selectedDay || readDayFromUrl() || undefined);
  });

  $('group-search').addEventListener('input', (e) => {
    state.searchQuery = e.target.value;
    rerenderBoardViews();
  });

  document.querySelectorAll('.sort-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const key = btn.dataset.sort;
      if (state.sortKey === key) {
        state.sortDir = state.sortDir === 'asc' ? 'desc' : 'asc';
      } else {
        state.sortKey = key;
        state.sortDir = key === 'rank' || key === 'group' ? 'asc' : 'desc';
      }
      rerenderBoardViews();
    });
  });

  $('copy-seeds-btn').addEventListener('click', () => {
    if (state.snapshot?.seeds?.length) {
      copyText(state.snapshot.seeds.join(', '), '已复制公开随机种子');
    }
  });

  $('copy-keyid-btn').addEventListener('click', () => {
    if (state.snapshot?.proof?.key_id) {
      copyText(state.snapshot.proof.key_id, '已复制公钥指纹 key_id');
    }
  });

  $('copy-cli-btn').addEventListener('click', () => {
    const cmd = $('cli-command').textContent;
    if (cmd) copyText(cmd, '已复制 CLI 验签命令');
  });

  $('run-verify-btn').addEventListener('click', async () => {
    const resultEl = $('verify-result');
    resultEl.className = 'verify-result';
    resultEl.textContent = '正在核验签名…';
    try {
      const res = await verifyProofInBrowser(
        state.snapshot?.proof,
        $('pubkey-input').value,
        state.snapshot?.day,
      );
      resultEl.className = 'verify-result verify-ok';
      resultEl.textContent = `✓ 验证通过：${res.day}（${res.groups} 组，key_id ${res.keyId.slice(0, 12)}…）`;
      showToast('浏览器端 Ed25519 签名验证通过', 'success');
    } catch (err) {
      resultEl.className = 'verify-result verify-fail';
      resultEl.textContent = `✕ ${err.message}`;
    }
  });
}

/* ---------- Boot ---------- */
initTheme();
bindEvents();
updateClock();
window.setInterval(updateClock, 1000);

const initialDay = readDayFromUrl();
loadLeague(initialDay || undefined, { updateUrl: false });

window.setInterval(() => {
  if (!shouldAutoRefresh()) return;
  const target = state.snapshot && state.selectedDay !== state.snapshot.today ? state.selectedDay : undefined;
  loadLeague(target, { updateUrl: false, silent: true });
}, 60_000);
