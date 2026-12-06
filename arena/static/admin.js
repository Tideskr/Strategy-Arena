/**
 * Strategy Arena · Trustee dashboard
 * Served under /admin/{access,password}/ (proxied to /admin/workspace/). CSP: 'self' only,
 * so no inline scripts or style attributes; dynamic sizes use CSSOM custom properties.
 */

const $ = (id) => document.getElementById(id);
const SVG_NS = 'http://www.w3.org/2000/svg';
const OFFSET_MS = 8 * 3600_000;
const DAY_MS = 86_400_000;
const BATCH_LIMIT = 47;
const REFRESH_MS = 30_000;

const pad2 = (n) => String(n).padStart(2, '0');
function bjParts(ms) {
  const d = new Date(ms + OFFSET_MS);
  return {
    m: pad2(d.getUTCMonth() + 1), d: pad2(d.getUTCDate()),
    H: pad2(d.getUTCHours()), M: pad2(d.getUTCMinutes()), S: pad2(d.getUTCSeconds()),
  };
}
const timeFmt = { format: (ms) => { const p = bjParts(ms); return `${p.H}:${p.M}:${p.S}`; } };
const stampFmt = { format: (ms) => { const p = bjParts(ms); return `${p.m}/${p.d} ${p.H}:${p.M}`; } };
const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 2 });
let clockOffsetMs = 0;
const serverNow = () => Date.now() + clockOffsetMs;

const RUN_STATUS = {
  frozen: { label: '已冻结', tone: 'badge-accent' },
  running: { label: '评测中', tone: 'badge-accent' },
  ready: { label: '已完成', tone: 'badge-ok' },
  empty: { label: '未成赛', tone: '' },
  expired: { label: '已超期', tone: 'badge-bad' },
};
const BASELINE = { allc: 'AllC', alld: 'AllD', tft: 'TFT', grim: 'Grim', random: 'Random', bayes_lite: 'BayesLite' };
const RULE_FIELDS = [
  ['轮数', (r) => `${r.rounds} 轮`],
  ['随机种子', (r) => `${r.seed_count} 个 · ${r.fixed_seeds ? '固定' : '每日随机'}`],
  ['计分汇总', (r) => (r.aggregation === 'sum' ? '种子总分相加' : '取最高种子')],
  ['对局顺序', (r) => (r.schedule === 'shuffle' ? '每轮随机' : '按组号')],
  ['历史更新', (r) => (r.history === 'immediate' ? '每场结束后' : '每轮结束后')],
  ['历史遮蔽', (r) => r.course ? '课程规则 · 按场固定' : `${percent.format(r.mask)} · ${r.sampling === 'match' ? '按场固定' : '按调用重采'}`],
  ['基准策略', (r) => Object.entries(r.baselines || {}).map(([k, w]) => `${BASELINE[k] || k}×${w}`).join('、') || '无'],
  ['强基准（不计分）', (r) => r.reference || '无'],
];

const state = {
  overview: null,
  filter: 'all',
  query: '',
  busy: false,
  refreshing: null,
  lastSync: 0,
  flash: new Set(),
  issued: [],
  issuedCopiedGroups: new Set(),
  inviteMode: 'single',
};

/* ---------- Helpers ---------- */
function h(tag, props, ...children) {
  const node = document.createElement(tag);
  if (props) {
    for (const [key, value] of Object.entries(props)) {
      if (value === undefined || value === null || value === false) continue;
      if (key === 'className') node.className = value;
      else if (key === 'text') node.textContent = String(value);
      else if (key === 'dataset') Object.assign(node.dataset, value);
      else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2).toLowerCase(), value);
      else if (value === true) node.setAttribute(key, '');
      else node.setAttribute(key, String(value));
    }
  }
  for (const child of children) if (child !== null && child !== undefined && child !== false) node.append(child);
  return node;
}

function icon(...paths) {
  const svg = document.createElementNS(SVG_NS, 'svg');
  for (const [k, v] of Object.entries({ viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': '2', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' })) svg.setAttribute(k, v);
  for (const d of paths) {
    const p = document.createElementNS(SVG_NS, 'path');
    p.setAttribute('d', d);
    svg.append(p);
  }
  return svg;
}
const I = {
  alert: ['M12 9v4M12 17h.01', 'M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z'],
  info: ['M12 3.5a8.5 8.5 0 1 0 0 17a8.5 8.5 0 1 0 0-17z', 'M12 11v5M12 8h.01'],
  check: ['M5 12.5l4.5 4.5L19 7.5'],
  ticket: ['M4 7a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v2a2 2 0 0 0 0 4v2a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-2a2 2 0 0 0 0-4z', 'M10 5v12'],
  pause: ['M9 6v12M15 6v12'],
  code: ['M9 8l-4 4 4 4M15 8l4 4-4 4'],
  sliders: ['M4 7h10M18 7h2M4 17h4M12 17h8', 'M16 5v4M10 15v4'],
  clock: ['M12 3.5a8.5 8.5 0 1 0 0 17a8.5 8.5 0 1 0 0-17z', 'M12 7.5V12l3 2'],
};

function toast(message, kind = 'info') {
  const node = h('div', { className: `toast toast-${kind}`, role: kind === 'error' ? 'alert' : 'status' }, message);
  $('toast-region').append(node);
  window.setTimeout(() => {
    node.classList.add('is-leaving');
    window.setTimeout(() => node.remove(), 220);
  }, kind === 'error' ? 5000 : 3200);
}

function setMeter(el, ratio, tone = '') {
  el.style.setProperty('--p', Math.max(0, Math.min(1, ratio)).toFixed(4));
  el.className = `meter${tone ? ` ${tone}` : ''}`;
}

function beijingHour(ms = serverNow()) {
  return (((ms + OFFSET_MS) % DAY_MS) + DAY_MS) % DAY_MS / 3600_000;
}

function formatDuration(ms) {
  const t = Math.max(0, Math.ceil(ms / 1000));
  const hh = Math.floor(t / 3600);
  const mm = Math.floor((t % 3600) / 60);
  return hh ? `${hh} 小时 ${mm} 分` : `${mm} 分钟`;
}

function anyDialogOpen() {
  return Boolean(document.querySelector('dialog[open]'));
}

/* ---------- Theme (shared with public site preference) ---------- */
function initTheme() {
  const root = document.documentElement;
  try {
    const saved = localStorage.getItem('arena-theme');
    if (saved === 'light' || saved === 'dark') root.dataset.theme = saved;
  } catch { /* storage unavailable */ }
  $('theme-toggle').addEventListener('click', () => {
    const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
    const next = (root.dataset.theme || (prefersDark ? 'dark' : 'light')) === 'dark' ? 'light' : 'dark';
    root.dataset.theme = next;
    try { localStorage.setItem('arena-theme', next); } catch { /* ignore */ }
  });
}

/* ---------- API ---------- */
async function api(path, body) {
  const options = { credentials: 'same-origin', redirect: 'error', cache: 'no-store' };
  if (body !== undefined) {
    Object.assign(options, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  }
  let response;
  try {
    response = await fetch(`./api/${path}`, options);
  } catch {
    throw new Error('无法连接后台。登录可能已过期，请刷新页面重新验证。');
  }
  const serverMs = Date.parse(response.headers.get('date') || '');
  if (Number.isFinite(serverMs)) {
    const diff = serverMs - Date.now();
    clockOffsetMs = Math.abs(diff) > 2000 ? diff : 0;
  }
  if (response.status === 401) throw new Error('登录已失效，请刷新页面重新登录。');
  let data = null;
  try {
    data = await response.json();
  } catch { /* gateway error pages are not JSON */ }
  if (!response.ok) throw new Error(data?.error || `请求失败（HTTP ${response.status}）`);
  if (!data) throw new Error('后台返回了无法识别的数据。');
  return data;
}

/* ---------- Derived data ---------- */
function teamStatus(t) {
  if (!t.activated) return 'pending';
  return t.active ? 'active' : 'paused';
}

function teamCounts(teams) {
  const c = { all: teams.length, active: 0, paused: 0, pending: 0, noversion: 0 };
  for (const t of teams) {
    c[teamStatus(t)] += 1;
    if (t.activated && t.version === null) c.noversion += 1;
  }
  return c;
}

function matchesFilter(t, filter) {
  if (filter === 'all') return true;
  if (filter === 'noversion') return Boolean(t.activated) && t.version === null;
  return teamStatus(t) === filter;
}

/* ---------- Render ---------- */
function runPublication(run) {
  if (run.status === 'expired') return run.published ? '已同步超期状态' : '待同步超期状态';
  if (run.status === 'empty') return run.published ? '已同步未成赛状态' : '待同步未成赛状态';
  if (run.published) return run.review_teams?.length
    ? `榜单已发布 · 需人工复核的组号 ${run.review_teams.join('、')}` : '榜单已发布';
  return beijingHour() >= 8 ? '公布延迟' : '等待 08:00 公布';
}

function renderKpis(o, counts) {
  const used = o.capacity - o.remaining;
  $('kpi-used').textContent = String(used);
  $('kpi-capacity').textContent = `/ ${o.capacity}`;
  setMeter($('kpi-capacity-meter'), used / o.capacity, o.remaining === 0 ? 'is-bad' : o.remaining <= 3 ? 'is-warn' : '');
  $('kpi-remaining').textContent = o.remaining === 0 ? '名额已满' : `剩余 ${o.remaining} 个名额`;
  $('kpi-active').textContent = String(counts.active);
  $('kpi-active-foot').textContent = counts.paused ? `另有 ${counts.paused} 组已暂停` : '已激活且未暂停';
  $('kpi-pending').textContent = String(counts.pending);
  $('kpi-noversion').textContent = String(counts.noversion);
  $('kpi-noversion').classList.toggle('tone-warn', counts.noversion > 0);

  const today = o.runs.find((r) => r.day === o.today);
  const meta = today ? RUN_STATUS[today.status] || { label: today.status } : null;
  $('kpi-run').textContent = meta ? meta.label : '待冻结';
  const foot = $('kpi-run-foot');
  if (!today) {
    setMeter($('kpi-run-meter'), 0);
    foot.textContent = '今日尚未生成冻结清单';
  } else {
    const ratio = today.seed_count ? today.finished / today.seed_count : 0;
    const late = !today.published && beijingHour() >= 8 && !['empty', 'expired'].includes(today.status);
    setMeter($('kpi-run-meter'), ratio, today.status === 'expired' ? 'is-bad' : late ? 'is-warn' : today.published ? 'is-ok' : '');
    foot.textContent = `${today.status === 'empty' ? '无对局' : `${today.finished} / ${today.seed_count} 种子`} · ${runPublication(today)}`;
  }
}

function attentionItems(o, counts) {
  const items = [];
  const hour = beijingHour();
  const today = o.runs.find((r) => r.day === o.today);
  if (today?.status === 'expired') {
    items.push({ tone: 'bad', icon: I.alert, html: ['今日评测', h('strong', { text: '超出重试窗口' }), '，不会发布榜单。'] });
  } else if (today && !today.published && hour >= 8 && today.status !== 'empty') {
    items.push({ tone: 'warn', icon: I.clock, html: ['已过 08:00，今日榜单', h('strong', { text: '尚未发布' }), `（${today.finished} / ${today.seed_count} 个种子完成）。`] });
  } else if (!today && hour >= 0.1) {
    items.push({ tone: 'warn', icon: I.clock, html: ['今日', h('strong', { text: '尚未生成冻结清单' }), '，请检查 tick 定时任务。'] });
  }
  if (today?.ref_error_count > 0) {
    items.push({ tone: 'bad', icon: I.alert, html: ['今日强基准表演赛出现 ', h('strong', { text: `${today.ref_error_count} 次错误` }), '，请检查日志确认强基准是否发生超时降级。'] });
  }
  if (counts.noversion) {
    items.push({ tone: 'warn', icon: I.code, filter: 'noversion', html: [h('strong', { text: `${counts.noversion} 个小组` }), '已激活但没有生效版本，不会参加下次评测。'] });
  }
  if (o.remaining <= 3) {
    items.push({ tone: o.remaining ? 'warn' : 'bad', icon: I.alert, html: o.remaining ? ['正式名额仅剩 ', h('strong', { text: `${o.remaining} 个` }), '。'] : ['正式名额', h('strong', { text: '已满' }), '，无法再签发新组。'] });
  }
  if (counts.pending) {
    items.push({ tone: 'info', icon: I.ticket, filter: 'pending', html: [h('strong', { text: `${counts.pending} 个邀请码` }), '尚未激活，仍占用名额。'] });
  }
  if (counts.paused) {
    items.push({ tone: 'info', icon: I.pause, filter: 'paused', html: [h('strong', { text: `${counts.paused} 个小组` }), '已暂停参赛。'] });
  }
  const changed = RULE_FIELDS.filter(([, f]) => f(o.rules) !== f(o.next_rules));
  if (changed.length) {
    const summary = changed.slice(0, 2).map(([label, f]) => `${label} ${f(o.rules)} → ${f(o.next_rules)}`).join('；');
    items.push({ tone: 'info', icon: I.sliders, anchor: '#rules', html: ['下次冻结', h('strong', { text: '赛制有变更' }), `：${summary}${changed.length > 2 ? ' 等' : ''}。`] });
  }
  return items;
}

function renderAttention(o, counts) {
  const items = attentionItems(o, counts);
  const urgent = items.filter((i) => i.tone !== 'info').length;
  $('attention-count').textContent = items.length ? `${items.length} 项` : '';
  $('attention-count').className = `badge ${urgent ? 'badge-warn' : items.length ? 'badge-accent' : ''}`;
  $('attention-count').hidden = !items.length;
  if (!items.length) {
    $('attention-list').replaceChildren(h('li', { className: 'attention-ok' }, icon(...I.check), '一切正常，没有需要处理的事项。'));
    return;
  }
  $('attention-list').replaceChildren(...items.map((item) => {
    let action = null;
    if (item.filter) {
      action = h('button', { className: 'btn btn-ghost btn-xs', type: 'button', text: '查看', onclick: () => { setFilter(item.filter); $('teams').scrollIntoView({ behavior: 'smooth', block: 'start' }); } });
    } else if (item.anchor) {
      action = h('a', { className: 'btn btn-ghost btn-xs', href: item.anchor, text: '查看' });
    }
    return h('li', null,
      h('span', { className: `attention-mark is-${item.tone}` }, icon(...item.icon)),
      h('span', { className: 'attention-text' }, ...item.html),
      action,
    );
  }));
}

function renderTeams() {
  const o = state.overview;
  const counts = teamCounts(o.teams);
  for (const node of document.querySelectorAll('[data-count]')) node.textContent = String(counts[node.dataset.count]);
  for (const btn of $('team-filter').querySelectorAll('button')) btn.setAttribute('aria-pressed', String(btn.dataset.filter === state.filter));

  const q = state.query.trim().toLowerCase();
  const rows = o.teams.filter((t) => matchesFilter(t, state.filter) && (!q || String(t.team).includes(q) || t.name?.toLowerCase().includes(q)));
  $('teams-total').textContent = `${o.teams.length} 组占用名额 · 显示 ${rows.length} 组`;

  if (!rows.length) {
    $('teams-body').replaceChildren(h('tr', null, h('td', { className: 'table-empty', colspan: '6', text: q || state.filter !== 'all' ? '没有符合条件的小组。' : '还没有签发任何邀请码。' })));
    return;
  }
  $('teams-body').replaceChildren(...rows.map((t) => {
    const status = teamStatus(t);
    const statusBadge = status === 'active' ? h('span', { className: 'badge badge-dot badge-ok', text: '参赛中' })
      : status === 'paused' ? h('span', { className: 'badge badge-dot badge-warn', text: '已暂停' })
        : h('span', { className: 'badge badge-dot', text: '待激活' });
    const version = t.version === null
      ? h('span', { className: t.activated ? 'tone-warn' : 'muted', text: t.activated ? '无' : '—' })
      : h('span', { className: 'num', text: `v${t.version_seq ?? t.version}`, title: `全局版本 #${t.version}` });
    const reissue = h('button', {
      className: 'btn btn-secondary btn-xs',
      type: 'button',
      text: '补发',
      'aria-label': `为第 ${t.team} 组重新签发邀请码`,
      onclick: () => confirmReissue(t),
    });
    return h('tr', { className: state.flash.has(t.team) ? 'is-flash' : null },
      h('td', { className: 'team-no', text: t.team }),
      h('td', null, h('span', { className: `team-name${t.name ? '' : ' is-empty'}`, text: t.name || '未设置' })),
      h('td', null, statusBadge),
      h('td', null, t.pending_invite ? h('span', { className: 'badge badge-outline', text: '待使用' }) : h('span', { className: 'muted', text: '—' })),
      h('td', null, version),
      h('td', { className: 'r' }, reissue),
    );
  }));
  state.flash.clear();
}

function renderRuns(o) {
  const today = o.runs.find((r) => r.day === o.today);
  const box = $('runs-today');
  if (today) {
    const meta = RUN_STATUS[today.status] || { label: today.status, tone: '' };
    const meter = h('div', { className: 'meter', 'aria-hidden': 'true' }, h('span'));
    setMeter(meter, today.seed_count ? today.finished / today.seed_count : 0, today.status === 'expired' ? 'is-bad' : today.published ? 'is-ok' : '');
    box.replaceChildren(
      h('div', { className: 'runs-today-top' },
        h('span', { className: 'stat-label', text: `今日 · ${o.today}` }),
        h('span', { className: `badge badge-dot ${meta.tone}`, text: meta.label }),
      ),
      h('span', { className: 'stat-value', text: today.status === 'empty' ? '无对局' : `${today.finished} / ${today.seed_count}` }),
      today.status === 'empty' ? null : meter,
      h('span', { className: 'stat-foot', text: runPublication(today) }),
    );
  } else {
    box.replaceChildren(
      h('div', { className: 'runs-today-top' }, h('span', { className: 'stat-label', text: `今日 · ${o.today}` }), h('span', { className: 'badge', text: '待冻结' })),
      h('span', { className: 'stat-foot', text: '00:00 冻结后会在这里显示评测进度。' }),
    );
  }

  const past = o.runs.filter((r) => r.day !== o.today);
  if (!past.length) {
    $('runs-list').replaceChildren(h('li', { className: 'table-empty', text: '暂无历史评测记录。' }));
    return;
  }
  $('runs-list').replaceChildren(...past.map((run) => {
    const meta = RUN_STATUS[run.status] || { label: run.status, tone: '' };
    const noSeeds = run.status === 'empty';
    return h('li', null,
      h('span', { className: 'run-day', text: run.day.slice(5) }),
      h('span', { className: 'run-seeds', text: run.seed_count === 0 ? '未冻结' : noSeeds ? '无对局' : `${run.finished}/${run.seed_count} 种子${run.published ? '' : ' · 未发布'}` }),
      h('span', { className: `badge ${meta.tone}`, text: meta.label }),
    );
  }));
}

function renderRules(o) {
  let diff = 0;
  $('rules-body').replaceChildren(...RULE_FIELDS.map(([label, format]) => {
    const now = format(o.rules);
    const next = format(o.next_rules);
    const changed = now !== next;
    if (changed) diff += 1;
    return h('tr', { className: changed ? 'is-changed' : null },
      h('td', { text: label }),
      h('td', { text: now }),
      h('td', { text: next }),
    );
  }));
  $('rules-diff').hidden = !diff;
  $('rules-diff').className = 'badge badge-warn';
  $('rules-diff').textContent = `${diff} 项变更`;
}

function renderAudit(o) {
  if (!o.audit.length) {
    $('audit-list').replaceChildren(h('li', { className: 'table-empty', text: '暂无签发记录。' }));
    return;
  }
  $('audit-list').replaceChildren(...o.audit.map((e) => h('li', null,
    h('span', { className: `badge ${e.action === 'issue' ? 'badge-accent' : 'badge-warn'}`, text: { issue: '签发', reissue: '补发', revoke: '补发并吊销' }[e.action] }),
    h('span', { className: 'who truncate' }, h('strong', { className: 'num', text: `第 ${e.team} 组` }), ` · ${e.actor}`),
    h('time', { className: 'when', text: stampFmt.format(e.at / 1000) }),
  )));
}

function renderSubtitle() {
  if (!state.overview) return;
  const now = serverNow();
  const nextFreeze = Math.floor((now + OFFSET_MS) / DAY_MS) * DAY_MS - OFFSET_MS + DAY_MS;
  const today = new Date(now + OFFSET_MS).toISOString().slice(0, 10);
  const nextDay = new Date(nextFreeze + OFFSET_MS).toISOString().slice(0, 10);
  $('admin-subtitle').textContent = `北京时间 ${today} ${timeFmt.format(now)} · 下次冻结 ${nextDay} 00:00（${formatDuration(nextFreeze - now)}后）`;
  $('next-freeze').textContent = `下次冻结 ${nextDay} 00:00`;
}

function renderOverview() {
  const o = state.overview;
  const counts = teamCounts(o.teams);
  renderKpis(o, counts);
  renderAttention(o, counts);
  renderTeams();
  renderRuns(o);
  renderRules(o);
  renderAudit(o);
  renderSubtitle();
  $('admin-skeleton').hidden = true;
  $('admin-content').hidden = false;
  $('open-invite').disabled = o.remaining === 0;
  $('open-invite').title = o.remaining === 0 ? '名额已满' : '';
}

function renderSync() {
  const el = $('sync-state');
  if (!state.lastSync) return;
  const age = Date.now() - state.lastSync;
  if (!el.classList.contains('is-error')) {
    el.classList.toggle('is-stale', age > REFRESH_MS * 3);
    el.textContent = `已同步 ${timeFmt.format(state.lastSync + clockOffsetMs)}`;
  }
}

/* ---------- Data flow ---------- */
function refresh(options) {
  state.refreshing ??= fetchOverview(options).finally(() => { state.refreshing = null; });
  return state.refreshing;
}

async function fetchOverview({ quiet = false } = {}) {
  const button = $('refresh-admin');
  button.classList.add('is-busy');
  try {
    state.overview = await api('overview');
    state.lastSync = Date.now();
    $('sync-state').className = 'sync-state';
    $('admin-error').hidden = true;
    renderOverview();
    renderSync();
  } catch (error) {
    $('sync-state').className = 'sync-state is-error';
    $('sync-state').textContent = '同步失败';
    if (!quiet || !state.overview) {
      $('admin-error').textContent = error.message;
      $('admin-error').hidden = false;
    }
    if (!state.overview) $('admin-skeleton').hidden = true;
  } finally {
    button.classList.remove('is-busy');
  }
}

async function run(action) {
  if (state.busy) return;
  state.busy = true;
  try {
    await state.refreshing;
    await action();
  } finally {
    state.busy = false;
  }
}

function setFilter(filter) {
  state.filter = filter;
  if (state.overview) renderTeams();
}

/* ---------- Dialogs ---------- */
function confirmDialog({ title, desc, ok, canRevoke = false }) {
  const dialog = $('confirm-dialog');
  $('confirm-title').textContent = title;
  $('confirm-desc').textContent = desc;
  $('confirm-ok').textContent = ok;
  $('confirm-revoke-option').hidden = !canRevoke;
  $('confirm-revoke').checked = false;
  return new Promise((resolve) => {
    const finish = (value) => {
      $('confirm-ok').removeEventListener('click', yes);
      $('confirm-cancel').removeEventListener('click', no);
      dialog.removeEventListener('close', no);
      if (dialog.open) dialog.close();
      resolve(value);
    };
    const yes = () => finish({ revoke: canRevoke && $('confirm-revoke').checked });
    const no = () => finish(null);
    $('confirm-ok').addEventListener('click', yes);
    $('confirm-cancel').addEventListener('click', no);
    dialog.addEventListener('close', no);
    dialog.showModal();
    $('confirm-cancel').focus();
  });
}

async function confirmReissue(team) {
  if (state.busy) return;
  const label = team.name ? `「${team.name}」第 ${team.team} 组` : `第 ${team.team} 组`;
  const confirmed = await confirmDialog({
    title: `为${label}重新签发邀请码？`,
    desc: team.activated
      ? '未使用的旧邀请码立即作废。通常在激活新邀请码时替换旧令牌；如令牌已泄露，可同时吊销。'
      : '尚未使用的旧邀请码会立即作废。',
    ok: '重新签发',
    canRevoke: team.activated,
  });
  if (!confirmed) return;
  await run(async () => {
    try {
      const result = await api('invite', { group: team.team, reissue: true, revoke: confirmed.revoke });
      showIssued([result]);
      state.flash.add(team.team);
      await refresh({ quiet: true });
    } catch (error) {
      toast(error.message, 'error');
    }
  });
}

function setInviteMode(mode) {
  state.inviteMode = mode;
  const single = mode === 'single';
  for (const [tab, on] of [[$('mode-single'), single], [$('mode-batch'), !single]]) {
    tab.setAttribute('aria-selected', String(on));
    tab.tabIndex = on ? 0 : -1;
  }
  $('invite-form').hidden = !single;
  $('invite-batch-form').hidden = single;
  $('invite-error').hidden = true;
  $('invite-submit').textContent = single ? '签发' : '签发这一批';
  $('invite-submit').setAttribute('form', single ? 'invite-form' : 'invite-batch-form');
  (single ? $('issue-group') : $('batch-first')).focus();
  updateBatchPreview();
}

function updateBatchPreview() {
  const o = state.overview;
  if (!o) return;
  const max = Math.min(o.remaining, BATCH_LIMIT);
  $('batch-count').max = String(max);
  const first = $('batch-first').valueAsNumber;
  const count = $('batch-count').valueAsNumber;
  const preview = $('batch-preview');
  if (!Number.isInteger(first) || !Number.isInteger(count)) {
    preview.textContent = `每批最多 ${max} 组（受剩余名额限制）。`;
    preview.className = 'invite-preview';
    return;
  }
  const last = first + count - 1;
  const taken = [...o.teams.map((t) => t.team), ...o.retired].filter((n) => n >= first && n <= last);
  if (count < 1 || count > max || first < 1 || last > 99) {
    preview.textContent = `组号须在 1–99 之间，本批最多 ${max} 组。`;
    preview.className = 'invite-preview tone-neg';
  } else if (taken.length) {
    preview.textContent = `组号 ${taken.slice(0, 5).join('、')}${taken.length > 5 ? ' 等' : ''} 已被使用，请调整起始组号。`;
    preview.className = 'invite-preview tone-neg';
  } else {
    preview.textContent = `将签发第 ${first}–${last} 组，共 ${count} 个；签发后剩余 ${o.remaining - count} 个名额。`;
    preview.className = 'invite-preview';
  }
}

function openInviteDialog() {
  const o = state.overview;
  if (!o) return;
  $('invite-form').reset();
  $('invite-batch-form').reset();
  $('invite-capacity').textContent = `当前剩余 ${o.remaining} 个正式名额。待激活的邀请码同样占用名额。`;
  const groups = o.teams.map((t) => t.team);
  const used = new Set([...groups, ...o.retired]);
  let nextFree = Math.max(0, ...groups) % 99 + 1;
  for (let i = 0; i < used.size && used.has(nextFree); i += 1) nextFree = nextFree % 99 + 1;
  $('issue-group').value = $('batch-first').value = used.has(nextFree) ? '' : String(nextFree);
  $('invite-dialog').showModal();
  setInviteMode(state.inviteMode);
}

function inviteError(message) {
  $('invite-error').textContent = message;
  $('invite-error').hidden = false;
}

async function submitInvite() {
  $('invite-error').hidden = true;
  const button = $('invite-submit');
  const single = state.inviteMode === 'single';
  let payload;
  if (single) {
    const group = $('issue-group').valueAsNumber;
    if (!Number.isInteger(group) || group < 1 || group > 99) return inviteError('请填写 1–99 之间的组号。');
    if (state.overview.teams.some((t) => t.team === group)) return inviteError(`第 ${group} 组已存在，请在小组列表中使用「补发」。`);
    if (state.overview.retired.includes(group)) return inviteError(`第 ${group} 组已退役，请使用其他组号。`);
    payload = { group, reissue: false };
  } else {
    const first = $('batch-first').valueAsNumber;
    const count = $('batch-count').valueAsNumber;
    if (!Number.isInteger(first) || !Number.isInteger(count)) return inviteError('请填写起始组号和数量。');
    payload = { first, count };
  }
  await run(async () => {
    button.disabled = true;
    button.classList.add('is-busy');
    try {
      const result = single ? [await api('invite', payload)] : (await api('invite-batch', payload)).invites;
      $('invite-dialog').close();
      for (const item of result) state.flash.add(item.group);
      showIssued(result);
      await refresh({ quiet: true });
    } catch (error) {
      inviteError(error.message);
    } finally {
      button.disabled = false;
      button.classList.remove('is-busy');
    }
  });
}

function invitationText({ group, invite }) {
  const consoleUrl = new URL(state.overview.console_url, window.location.origin);
  return `Strategy Arena 第 ${group} 组\n控制台 ${consoleUrl}\n一次性邀请码 ${invite}`;
}

async function copyInvitations(list, button) {
  const issued = state.issued;
  try {
    await navigator.clipboard.writeText(list.map(invitationText).join('\n\n'));
    if (state.issued !== issued) return;
    for (const item of list) state.issuedCopiedGroups.add(item.group);
    if (button) {
      const originalLabel = button === $('copy-invite') ? copyLabel(issued) : '复制';
      button.textContent = '已复制';
      window.setTimeout(() => { if (state.issued === issued) button.textContent = originalLabel; }, 1600);
    }
    toast(list.length > 1 ? `已复制 ${list.length} 条邀请` : `已复制第 ${list[0].group} 组邀请`, 'success');
  } catch {
    toast('复制失败，请手动选中复制', 'error');
  }
}

const copyLabel = (list) => list.length > 1 ? '复制全部邀请' : '复制发给小组的信息';

function showIssued(list) {
  state.issued = list;
  state.issuedCopiedGroups = new Set();
  const multiple = list.length > 1;
  $('issued-heading').textContent = multiple ? `已签发 ${list.length} 个邀请码` : `第 ${list[0].group} 组的邀请码`;
  $('issued-codes').replaceChildren(...list.map((entry) => {
    const copy = h('button', { className: 'btn btn-secondary btn-xs', type: 'button', text: '复制', 'aria-label': `复制第 ${entry.group} 组邀请` });
    copy.addEventListener('click', () => copyInvitations([entry], copy));
    return h('li', { className: 'invite-item' },
      h('strong', { text: `第 ${entry.group} 组` }),
      h('code', { text: entry.invite }),
      copy,
    );
  }));
  $('copy-invite').textContent = copyLabel(list);
  $('issued-dialog').showModal();
}

async function closeIssued() {
  const missing = state.issued.filter((item) => !state.issuedCopiedGroups.has(item.group));
  if (missing.length > 0) {
    $('issued-dialog').close();
    const ok = await confirmDialog({
      title: missing.length === state.issued.length ? '还没有复制邀请码' : `还有 ${missing.length} 条邀请码未复制`,
      desc: '关闭后邀请码无法再次查看，只能重新补发。确定关闭吗？',
      ok: '仍然关闭',
    });
    if (!ok) {
      $('issued-dialog').showModal();
      return;
    }
  } else {
    $('issued-dialog').close();
  }
  state.issued = [];
  state.issuedCopiedGroups = new Set();
  $('issued-codes').replaceChildren();
}

/* ---------- Wiring ---------- */
function bindEvents() {
  $('refresh-admin').addEventListener('click', () => { if (!state.busy) refresh(); });
  $('open-invite').addEventListener('click', openInviteDialog);
  $('team-query').addEventListener('input', (e) => {
    state.query = e.target.value;
    renderTeams();
  });
  for (const btn of document.querySelectorAll('[data-filter]')) {
    btn.addEventListener('click', () => {
      setFilter(btn.dataset.filter === state.filter && btn.classList.contains('kpi-btn') ? 'all' : btn.dataset.filter);
      if (btn.classList.contains('kpi-btn')) $('teams').scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  }

  $('mode-single').addEventListener('click', () => setInviteMode('single'));
  $('mode-batch').addEventListener('click', () => setInviteMode('batch'));
  for (const tab of [$('mode-single'), $('mode-batch')]) {
    tab.addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      e.preventDefault();
      const next = state.inviteMode === 'single' ? 'batch' : 'single';
      setInviteMode(next);
      $(`mode-${next}`).focus();
    });
  }
  $('batch-first').addEventListener('input', updateBatchPreview);
  $('batch-count').addEventListener('input', updateBatchPreview);
  for (const form of [$('invite-form'), $('invite-batch-form')]) {
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      submitInvite();
    });
  }
  for (const dialog of document.querySelectorAll('dialog')) {
    for (const btn of dialog.querySelectorAll('[data-close]')) btn.addEventListener('click', () => dialog.close());
    if (dialog.id !== 'issued-dialog') {
      dialog.addEventListener('click', (e) => { if (e.target === dialog) dialog.close(); });
    }
  }

  $('copy-invite').addEventListener('click', () => copyInvitations(state.issued, $('copy-invite')));
  $('hide-invite').addEventListener('click', closeIssued);
  $('issued-dialog').addEventListener('cancel', (e) => {
    e.preventDefault();
    closeIssued();
  });

  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && Date.now() - state.lastSync > REFRESH_MS && !anyDialogOpen() && !state.busy) refresh({ quiet: true });
  });
}

/* ---------- Boot ---------- */
initTheme();
bindEvents();
refresh();
window.setInterval(() => {
  renderSubtitle();
  renderSync();
}, 1000);
window.setInterval(() => {
  if (!document.hidden && !anyDialogOpen() && !state.busy) refresh({ quiet: true });
}, REFRESH_MS);
