import { beijingDayFraction, getScheduleTiming } from './js/time.js';
import { buildCliVerifyCommand, verifyProofInBrowser } from './js/verify.js';
import { copyText, toast } from './js/dom.js';
import {
  STATUS_META,
  renderManifest,
  renderPodium,
  renderStandings,
  renderSummaryStats,
  stateIcon,
} from './js/render.js';

const $ = (id) => document.getElementById(id);

function loadPinnedGroup() {
  try {
    const raw = localStorage.getItem('arena-pinned-group');
    const n = raw ? Number(raw) : NaN;
    return Number.isSafeInteger(n) && n >= 1 && n <= 9999 ? n : null;
  } catch {
    return null;
  }
}

function savePinnedGroup(group) {
  try {
    if (group === null) localStorage.removeItem('arena-pinned-group');
    else localStorage.setItem('arena-pinned-group', String(group));
  } catch {
    // Ignore storage errors in restricted contexts.
  }
}

const state = {
  snapshot: null,
  today: null,
  availableDays: [],
  selectedDay: null,
  targetDay: undefined,
  sortKey: 'rank',
  sortDir: 'asc',
  searchQuery: '',
  pinnedGroup: loadPinnedGroup(),
  requestSeq: 0,
  loading: false,
  verifySeq: 0,
  clockOffsetMs: 0,
};

/* ---------- URL ---------- */
function readDayFromUrl() {
  const day = new URLSearchParams(window.location.search).get('day');
  return day && /^20\d{2}-\d{2}-\d{2}$/.test(day) ? day : null;
}

function syncDayToUrl(day, today) {
  const url = new URL(window.location.href);
  if (!day || day === today) url.searchParams.delete('day');
  else url.searchParams.set('day', day);
  window.history.replaceState(null, '', url.pathname + url.search);
}

/* ---------- Clock & schedule ---------- */
function serverNowMs() {
  return Date.now() + state.clockOffsetMs;
}

function syncClockFromResponse(res) {
  const dateHdr = res.headers?.get('date');
  if (!dateHdr) return;
  const serverMs = Date.parse(dateHdr);
  if (Number.isFinite(serverMs)) {
    const diff = serverMs - Date.now();
    state.clockOffsetMs = Math.abs(diff) > 2000 ? diff : 0;
  }
}

let scheduleWindow;
function updateClock() {
  const now = serverNowMs();
  const timing = getScheduleTiming(now, state.snapshot);
  $('beijing-clock').textContent = timing.timeText;
  $('freeze-countdown').textContent = timing.freezeCountdown;
  $('freeze-target').textContent = timing.freezeTarget;
  $('release-label').textContent = timing.releaseLabel;
  $('release-countdown').textContent = timing.releaseCountdown;
  $('release-target').textContent = timing.releaseTarget;
  $('daybar').style.setProperty('--t', beijingDayFraction(now).toFixed(4));
  return timing;
}

/* ---------- Date controls ---------- */
function updateDateControls(snapshot) {
  const select = $('day-select');
  const days = [...new Set([snapshot.today, ...(snapshot.days || []), snapshot.day])]
    .filter(Boolean)
    .sort((a, b) => b.localeCompare(a));
  const unchanged = snapshot.today === state.today && days.length === state.availableDays.length && days.every((d, i) => d === state.availableDays[i]);
  state.today = snapshot.today;
  if (!unchanged) {
    state.availableDays = days;
    select.replaceChildren(...days.map((d) => new Option(d === snapshot.today ? `${d} 今日` : d, d)));
  }
  select.value = snapshot.day;
  const idx = days.indexOf(snapshot.day);
  $('prev-day').disabled = idx < 0 || idx >= days.length - 1;
  $('next-day').disabled = idx <= 0;
  $('today-btn').hidden = snapshot.day === snapshot.today;
}

/* ---------- Board ---------- */
function updateSortIndicators() {
  document.querySelectorAll('.sort-btn').forEach((btn) => {
    const active = btn.dataset.sort === state.sortKey;
    btn.classList.toggle('is-active', active);
    btn.closest('th').setAttribute('aria-sort', active ? (state.sortDir === 'asc' ? 'ascending' : 'descending') : 'none');
    btn.querySelector('.sort-ind').textContent = active ? (state.sortDir === 'asc' ? '▲' : '▼') : '';
  });
}

function rerenderBoard() {
  if (!state.snapshot?.rows?.length) return;
  const gamesPerGroup = state.snapshot.manifest?.games_per_group || null;
  const refGames = state.snapshot.manifest?.reference?.games_per_group || null;
  if (state.sortKey === 'ref' && !refGames) {
    state.sortKey = 'rank';
    state.sortDir = 'asc';
  }
  updateSortIndicators();
  renderPodium({ rows: state.snapshot.rows, gamesPerGroup });
  renderStandings({
    rows: state.snapshot.rows,
    gamesPerGroup,
    refGames,
    sortKey: state.sortKey,
    sortDir: state.sortDir,
    searchQuery: state.searchQuery,
    pinnedGroup: state.pinnedGroup,
    onTogglePin: (group) => {
      state.pinnedGroup = state.pinnedGroup === group ? null : group;
      savePinnedGroup(state.pinnedGroup);
      rerenderBoard();
    },
  });
}

function showStatePanel({ iconName, tone, title, desc, retry = false }) {
  $('state-icon').className = `empty-icon ${tone || ''}`.trim();
  $('state-icon').replaceChildren(stateIcon(iconName));
  $('state-title').textContent = title;
  $('state-desc').textContent = desc;
  $('state-retry').hidden = !retry;
  $('state-panel').hidden = false;
}

function hideBoardData() {
  $('podium').hidden = true;
  $('board-toolbar').hidden = true;
  $('table-wrap').hidden = true;
  $('table-footnote').hidden = true;
  $('empty-filter-msg').hidden = true;
  $('audit').hidden = true;
}

function renderSnapshot(snapshot) {
  if (snapshot.day === snapshot.today && ['waiting', 'running'].includes(snapshot.status)
      && serverNowMs() >= Date.parse(`${snapshot.day}T08:00:00+08:00`)) {
    snapshot = { ...snapshot, status: 'delayed' };
  }
  state.snapshot = snapshot;
  state.selectedDay = snapshot.day;
  const meta = STATUS_META[snapshot.status] || {
    label: '状态未知', badgeClass: 'status-neutral', icon: 'alert', tone: '',
    title: '无法识别当前场次状态', desc: '请稍后刷新页面。',
  };
  const isToday = snapshot.day === snapshot.today;

  $('status-badge').className = `badge badge-dot badge-lg ${meta.badgeClass}`;
  $('status-text').textContent = meta.label;
  $('status-sub').textContent = `${isToday ? '今日场次' : '归档场次'} · ${snapshot.day}`;
  const noParticipants = snapshot.status === 'expired' && snapshot.groups === 0;
  $('config-primary').textContent = noParticipants ? '—' : `${snapshot.groups} 组 · ${snapshot.rounds} 轮`;
  $('config-secondary').textContent = noParticipants ? '—' : `${snapshot.seed_count} 个种子 · ${snapshot.aggregation === 'sum' ? '总分相加' : '取最高分'}`;
  $('board-subtitle').textContent = noParticipants ? snapshot.day : `${snapshot.day} · ${snapshot.groups} 组参赛 · ${snapshot.rounds} 轮 · ${snapshot.seed_count} 个种子`;

  updateDateControls(snapshot);
  updateClock();

  const hasRows = snapshot.status === 'published' && Array.isArray(snapshot.rows) && snapshot.rows.length > 0;
  if (!hasRows) {
    hideBoardData();
    showStatePanel({ iconName: meta.icon, tone: meta.tone, title: meta.title, desc: meta.desc || '当前场次没有可展示的成绩。' });
    return;
  }

  $('state-panel').hidden = true;
  $('board-toolbar').hidden = false;
  $('audit').hidden = false;
  renderSummaryStats(snapshot.rows, snapshot.manifest);
  rerenderBoard();
  renderManifest(snapshot, copyText);

  const signed = snapshot.verification === 'signed' && Boolean(snapshot.proof);
  $('proof-signed-body').hidden = !signed;
  $('proof-unsigned-body').hidden = signed;
  $('verify-result').textContent = '';
  $('verify-result').className = 'verify-result';
  if (signed) {
    $('verify-badge').textContent = 'Ed25519 已签名';
    $('verify-badge').className = 'badge badge-ok';
    $('proof-key-id').textContent = snapshot.proof.key_id;
    $('proof-key-id').title = snapshot.proof.key_id;
    $('download-proof-link').href = `/api/proof?day=${encodeURIComponent(snapshot.day)}`;
    $('download-proof-link').download = `arena-${snapshot.day}.json`;
    $('cli-command').textContent = buildCliVerifyCommand(snapshot.day);
  } else {
    $('verify-badge').textContent = '旧版未签名';
    $('verify-badge').className = 'badge badge-warn';
    $('proof-unsigned-text').textContent = snapshot.verification === 'legacy_unsigned'
      ? '该场次为旧版历史榜单，未附带 Ed25519 签名。按协议不因系统升级回溯补签。'
      : '当前场次没有可用的签名信封。';
  }
}

function renderFetchError(message, day) {
  state.verifySeq += 1;
  state.snapshot = null;
  state.selectedDay = day ?? state.today;
  updateDateControls({ day: state.selectedDay, today: state.today, days: state.availableDays });
  $('status-badge').className = 'badge badge-dot badge-lg status-error';
  $('status-text').textContent = '暂不可用';
  $('status-sub').textContent = day || '数据同步失败';
  $('config-primary').textContent = '—';
  $('config-secondary').textContent = '—';
  $('board-subtitle').textContent = state.selectedDay || '联赛信息暂不可用';
  updateClock();
  hideBoardData();
  showStatePanel({
    iconName: 'offline',
    tone: 'is-bad',
    title: '暂时无法获取联赛信息',
    desc: message || '网络连接异常或公开服务暂不可用，请稍后重试。',
    retry: true,
  });
}

/* ---------- Data ---------- */
async function loadLeague(day, { updateUrl = true, silent = false } = {}) {
  if (!silent) state.targetDay = day;
  const seq = ++state.requestSeq;
  state.loading = true;
  const refresh = $('refresh-btn');
  if (!silent) refresh.classList.add('is-busy');
  try {
    const endpoint = day ? `/api/league?day=${encodeURIComponent(day)}` : '/api/league';
    const res = await fetch(endpoint, { credentials: 'omit' });
    if (seq !== state.requestSeq) return false;
    syncClockFromResponse(res);
    if (!res.ok) {
      let message = `服务返回状态码 ${res.status}`;
      try {
        const body = await res.json();
        if (body?.error === 'no league for this date') message = `${day} 没有联赛记录。`;
        else if (body?.error) message = `无法加载：${body.error}`;
      } catch {
        // Non-JSON error body.
      }
      throw new Error(message);
    }
    const data = await res.json();
    if (seq !== state.requestSeq) return false;
    renderSnapshot(data);
    if (data.day === data.today) state.targetDay = undefined;
    if (updateUrl) syncDayToUrl(data.day, data.today);
    return true;
  } catch (err) {
    if (seq !== state.requestSeq) return false;
    if (!silent || !state.snapshot) {
      renderFetchError(err.message, day);
      if (updateUrl) syncDayToUrl(day, state.today);
    }
    return false;
  } finally {
    if (seq === state.requestSeq) {
      state.loading = false;
      refresh.classList.remove('is-busy');
    }
  }
}

function shouldAutoRefresh() {
  if (document.hidden || state.loading) return false;
  return state.targetDay === undefined || state.targetDay === state.today || (
    state.snapshot?.day === state.targetDay && ['running', 'waiting', 'delayed'].includes(state.snapshot.status)
  );
}

/* ---------- Events ---------- */
function bindEvents() {
  $('day-select').addEventListener('change', (e) => loadLeague(e.target.value));
  $('prev-day').addEventListener('click', () => {
    const idx = state.availableDays.indexOf(state.targetDay ?? state.selectedDay);
    if (idx >= 0 && idx < state.availableDays.length - 1) loadLeague(state.availableDays[idx + 1]);
  });
  $('next-day').addEventListener('click', () => {
    const idx = state.availableDays.indexOf(state.targetDay ?? state.selectedDay);
    if (idx > 0) loadLeague(state.availableDays[idx - 1]);
  });
  $('today-btn').addEventListener('click', () => loadLeague(undefined));
  $('refresh-btn').addEventListener('click', async () => {
    if (await loadLeague(state.targetDay)) toast('已刷新联赛数据');
  });
  $('state-retry').addEventListener('click', () => loadLeague(state.targetDay));

  $('group-search').addEventListener('input', (e) => {
    state.searchQuery = e.target.value;
    rerenderBoard();
  });

  document.querySelectorAll('.sort-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const key = btn.dataset.sort;
      if (state.sortKey === key) state.sortDir = state.sortDir === 'asc' ? 'desc' : 'asc';
      else {
        state.sortKey = key;
        state.sortDir = key === 'rank' || key === 'group' ? 'asc' : 'desc';
      }
      rerenderBoard();
    });
  });

  $('copy-seeds-btn').addEventListener('click', () => {
    if (state.snapshot?.seeds?.length) copyText(state.snapshot.seeds.join(', '), '已复制公开随机种子');
  });
  $('copy-keyid-btn').addEventListener('click', () => {
    if (state.snapshot?.proof?.key_id) copyText(state.snapshot.proof.key_id, '已复制公钥指纹');
  });
  $('copy-cli-btn').addEventListener('click', () => {
    const cmd = $('cli-command').textContent;
    if (cmd) copyText(cmd, '已复制验签命令');
  });
  $('run-verify-btn').addEventListener('click', async () => {
    const snapshot = state.snapshot;
    if (!snapshot?.proof) return;
    const seq = ++state.verifySeq;
    const out = $('verify-result');
    out.className = 'verify-result';
    out.textContent = '正在核验…';
    try {
      const res = await verifyProofInBrowser(snapshot.proof, $('pubkey-input').value, snapshot.day, snapshot);
      if (snapshot !== state.snapshot || seq !== state.verifySeq) return;
      out.className = 'verify-result verify-ok';
      out.textContent = `✓ 签名有效，榜单及评测清单一致：${res.day} · ${res.groups} 组 · key ${res.keyId.slice(0, 12)}…`;
    } catch (err) {
      if (snapshot !== state.snapshot || seq !== state.verifySeq) return;
      out.className = 'verify-result verify-fail';
      out.textContent = `✕ ${err.message}`;
    }
  });

  document.addEventListener('visibilitychange', () => {
    if (shouldAutoRefresh()) loadLeague(state.targetDay, { updateUrl: false, silent: true });
  });
}

/* ---------- Boot ---------- */
bindEvents();
scheduleWindow = updateClock().scheduleWindow;
window.setInterval(() => {
  const timing = updateClock();
  if (timing.scheduleWindow === scheduleWindow) return;
  const snapshot = state.snapshot;
  if (timing.scheduleWindow === timing.todayReleaseMs && snapshot?.day === state.today
      && ['waiting', 'running'].includes(snapshot.status) && Date.parse(`${snapshot.day}T08:00:00+08:00`) === timing.todayReleaseMs) {
    renderSnapshot(snapshot);
  }
  if (state.loading) return;
  if (shouldAutoRefresh()) loadLeague(state.targetDay, { updateUrl: false, silent: true });
  scheduleWindow = timing.scheduleWindow;
}, 1000);
loadLeague(readDayFromUrl() || undefined, { updateUrl: false });
window.setInterval(() => {
  if (shouldAutoRefresh()) loadLeague(state.targetDay, { updateUrl: false, silent: true });
}, 60_000);
