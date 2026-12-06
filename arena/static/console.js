/**
 * Strategy Arena · Team console
 *
 * Security guarantees (unchanged from the previous console):
 *  - The access token lives only in page memory (no cookies and no Web Storage).
 *  - Every API request uses credentials:'omit' and redirect:'error'.
 *  - DOM is built programmatically; no innerHTML.
 */

const MAX_BYTES = 32_768;
const OFFSET_MS = 8 * 3600_000;
const DAY_MS = 86_400_000;
const NAME_ALLOWED = /[^A-Za-z0-9\u3400-\u4dbf\u4e00-\u9fff ·_-]/u;
const NAME_REQUIRED = /[A-Za-z0-9\u3400-\u4dbf\u4e00-\u9fff]/u;
const SVG_NS = 'http://www.w3.org/2000/svg';

const $ = (id) => document.getElementById(id);

const pad2 = (n) => String(n).padStart(2, '0');
function bjParts(ms) {
  const d = new Date(ms + OFFSET_MS);
  return {
    y: d.getUTCFullYear(), m: pad2(d.getUTCMonth() + 1), d: pad2(d.getUTCDate()),
    H: pad2(d.getUTCHours()), M: pad2(d.getUTCMinutes()), S: pad2(d.getUTCSeconds()),
  };
}
const clockFormatter = { format: (ms) => { const p = bjParts(ms); return `${p.H}:${p.M}:${p.S}`; } };
const stampFormatter = { format: (ms) => { const p = bjParts(ms); return `${p.m}/${p.d} ${p.H}:${p.M}`; } };
const fullFormatter = { format: (ms) => { const p = bjParts(ms); return `${p.y}/${p.m}/${p.d} ${p.H}:${p.M}:${p.S}`; } };

// In-memory session state only — cleared on refresh or sign-out.
const session = {
  epoch: 0,
  profileRequest: 0,
  profileRequestedAt: 0,
  token: '',
  profile: null,
  submitting: false,
  estimateSubmitting: false,
  uploadMode: 'file',
  selectedFile: null,
  selectedBytes: null,
  selectedSha256: null,
  selectedUtf8Ok: false,
  selectedHint: '请先选择 .py 文件',
  pasteBytes: null,
  pasteSha256: null,
  pasteHint: '请先粘贴 Python 策略代码',
  pasteSeq: 0,
  pasteHashTimer: 0,
  estimateTimer: 0,
  issuedPending: false,
  issuedVisible: true,
  clockOffsetMs: 0,
};

/* ---------- DOM helpers ---------- */
function h(tag, props, ...children) {
  const node = document.createElement(tag);
  if (props) {
    for (const [key, value] of Object.entries(props)) {
      if (value === undefined || value === null || value === false) continue;
      if (key === 'className') node.className = value;
      else if (key === 'text') node.textContent = String(value);
      else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2).toLowerCase(), value);
      else if (value === true) node.setAttribute(key, '');
      else node.setAttribute(key, String(value));
    }
  }
  for (const child of children) if (child !== null && child !== undefined && child !== false) node.append(child);
  return node;
}

function strokeIcon(...paths) {
  const svg = document.createElementNS(SVG_NS, 'svg');
  for (const [k, v] of Object.entries({ viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': '2.4', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' })) svg.setAttribute(k, v);
  for (const d of paths) {
    const p = document.createElementNS(SVG_NS, 'path');
    p.setAttribute('d', d);
    svg.append(p);
  }
  return svg;
}
const ICON_CHECK = 'M5 12.5l4.5 4.5L19 7.5';
const ICON_X = 'M17 7L7 17M7 7l10 10';

function toast(message, kind = 'info') {
  const node = h('div', { className: `toast toast-${kind}`, role: kind === 'error' ? 'alert' : 'status' }, message);
  $('toast-region').append(node);
  window.setTimeout(() => {
    node.classList.add('is-leaving');
    window.setTimeout(() => node.remove(), 220);
  }, kind === 'error' ? 5000 : 3200);
}

async function copyText(text, message) {
  const epoch = session.epoch;
  try {
    await navigator.clipboard.writeText(text);
    if (epoch === session.epoch) toast(message, 'success');
    return true;
  } catch {
    if (epoch === session.epoch) toast('复制失败，请手动选中复制', 'error');
    return false;
  }
}

function setBusy(button, busy) {
  button.disabled = busy;
  button.classList.toggle('is-busy', busy);
}

function shortHash(hex) {
  if (!hex || hex.length < 16) return hex || '—';
  return `${hex.slice(0, 10)}…${hex.slice(-6)}`;
}

function vLabel(seq, id) {
  return `v${seq ?? id}`;
}

const MINUS = '\u2212';
function formatSignedInt(n) {
  if (n > 0) return `+${n.toLocaleString('zh-CN')}`;
  if (n < 0) return `${MINUS}${(-n).toLocaleString('zh-CN')}`;
  return '0';
}
function formatSignedFloat(n) {
  const fixed = Math.abs(n).toFixed(2);
  if (n > 0) return `+${fixed}`;
  if (n < 0) return `${MINUS}${fixed}`;
  return '0.00';
}

/* ---------- Theme (memory only, by design) ---------- */
function initTheme() {
  $('theme-toggle').addEventListener('click', () => {
    const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
    const current = document.documentElement.dataset.theme || (prefersDark ? 'dark' : 'light');
    document.documentElement.dataset.theme = current === 'dark' ? 'light' : 'dark';
  });
}

/* ---------- Clocks ---------- */
function formatDuration(ms) {
  const total = Math.max(0, Math.ceil(ms / 1000));
  return [Math.floor(total / 3600), Math.floor((total % 3600) / 60), total % 60].map((v) => String(v).padStart(2, '0')).join(':');
}

let profileWindow;
function updateClocks() {
  const localNow = Date.now();
  const now = localNow + session.clockOffsetMs;
  const nextFreeze = Math.floor((now + OFFSET_MS) / DAY_MS) * DAY_MS - OFFSET_MS + DAY_MS;
  const countdown = formatDuration(nextFreeze - now);
  const clock = clockFormatter.format(now);
  $('freeze-countdown').textContent = countdown;
  $('pipe-countdown').textContent = countdown;
  $('auth-beijing-clock').textContent = clock;
  $('ws-beijing-clock').textContent = clock;
  const elapsed = now - (nextFreeze - DAY_MS);
  // The host's once-a-minute tick may still be saving the freeze or publication at the boundary.
  const release = 8 * 3600_000;
  const estimateClose = (23 * 60 + 30) * 60_000;
  const boundary = [0, 60_000, release, estimateClose]
    .findLast((time) => elapsed >= time);
  const currentWindow = nextFreeze - DAY_MS + boundary;
  const crossedBoundary = profileWindow !== undefined && profileWindow !== currentWindow;
  const waitingForPublication = elapsed >= release
    && session.profile?.estimate?.publication_pending && localNow - session.profileRequestedAt >= 60_000;
  if (document.hidden) return;
  if (session.profile && (crossedBoundary || waitingForPublication)) {
    guarded(() => refreshProfile({ silent: true })).catch(() => {});
  }
  profileWindow = currentWindow;
}

/* ---------- API ---------- */
class ApiError extends Error {
  constructor(message, status, requestId = '') {
    super(message);
    this.status = status;
    this.requestId = requestId;
  }
}

async function api(path, { method = 'GET', data, contentType = 'application/json', auth = true } = {}) {
  const epoch = session.epoch;
  const headers = {};
  if (auth) {
    if (!session.token) throw new ApiError('请先输入小组访问令牌', 401);
    headers.Authorization = `Bearer ${session.token}`;
  }
  if (method === 'POST') headers['Content-Type'] = contentType;
  const body = data === undefined ? undefined : contentType === 'application/json' ? JSON.stringify(data) : data;

  let response;
  try {
    response = await fetch(`./api/${path}`, { method, headers, credentials: 'omit', redirect: 'error', body });
  } catch {
    throw new ApiError('无法连接托管服务器，请检查网络或稍后重试', 0);
  }
  if (epoch !== session.epoch) throw new ApiError('会话已切换', 0);
  const serverMs = Date.parse(response.headers.get('date') || '');
  if (Number.isFinite(serverMs)) {
    const diff = serverMs - Date.now();
    session.clockOffsetMs = Math.abs(diff) > 2000 ? diff : 0;
  }
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    // Reverse proxies may return non-JSON error pages.
  }
  if (epoch !== session.epoch) throw new ApiError('会话已切换', 0);
  if (!response.ok) {
    const fallback = response.status === 429 ? '请求过于频繁，请稍后再试'
      : response.status >= 500 ? `服务暂不可用（HTTP ${response.status}）`
        : `请求失败（HTTP ${response.status}）`;
    throw new ApiError(payload?.error || fallback, response.status, payload?.request_id);
  }
  if (payload === null) throw new ApiError('无法读取服务返回的回执', 0);
  return payload;
}

/** Run an authenticated action; a 401 ends the session instead of leaving a dead workspace. */
async function guarded(action) {
  const epoch = session.epoch;
  try {
    const result = await action();
    return epoch === session.epoch ? result : undefined;
  } catch (err) {
    if (epoch !== session.epoch) return undefined;
    if (err instanceof ApiError && err.status === 401 && session.profile) {
      signOut('', '登录已失效或令牌已被撤销，请重新登录。');
      return undefined;
    }
    throw err;
  }
}

/* ---------- Dialogs ---------- */
function confirmDialog({ title, desc, ok = '确认', tone = 'accent' }) {
  const dialog = $('confirm-modal');
  $('confirm-title').textContent = title;
  $('confirm-desc').textContent = desc;
  $('confirm-ok').textContent = ok;
  $('confirm-ok').className = tone === 'danger' ? 'btn btn-danger' : 'btn btn-primary';
  $('confirm-icon').className = `dialog-icon${tone === 'danger' ? ' is-bad' : tone === 'warn' ? ' is-warn' : ''}`;
  return new Promise((resolve) => {
    const done = (value) => {
      $('confirm-ok').removeEventListener('click', onOk);
      $('confirm-cancel').removeEventListener('click', onCancel);
      dialog.removeEventListener('close', onClose);
      if (dialog.open) dialog.close();
      resolve(value);
    };
    const onOk = () => done(true);
    const onCancel = () => done(false);
    const onClose = () => done(false);
    $('confirm-ok').addEventListener('click', onOk);
    $('confirm-cancel').addEventListener('click', onCancel);
    dialog.addEventListener('close', onClose);
    dialog.showModal();
    $('confirm-cancel').focus();
  });
}

function closeOnBackdrop(dialog) {
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) dialog.close();
  });
}

/* ---------- Views ---------- */
function showAuthView(errorMsg = '') {
  $('auth-view').hidden = false;
  $('workspace-view').hidden = true;
  $('issued-profile').hidden = true;
  $('signout-btn').hidden = true;
  const err = $('auth-error');
  err.textContent = errorMsg;
  err.hidden = !errorMsg;
}

function showWorkspaceView() {
  $('auth-view').hidden = true;
  $('workspace-view').hidden = !session.profile;
  $('issued-profile').hidden = Boolean(session.profile);
  $('signout-btn').hidden = false;
  $('auth-error').hidden = true;
}

function signOut(notice = '已退出登录，访问令牌已从页面内存清除', authError = '') {
  session.epoch += 1;
  session.token = '';
  session.profile = null;
  session.submitting = false;
  session.estimateSubmitting = false;
  session.issuedPending = false;
  for (const id of ['login-submit', 'enroll-submit', 'retry-issued-profile', 'refresh-me-btn', 'team-name-save', 'toggle-membership-btn', 'run-estimate-btn', 'submit-strategy-btn', 'confirm-delete-btn']) {
    setBusy($(id), false);
  }
  $('submit-strategy-btn').textContent = '验证并提交';
  stopEstimatePolling();
  clearSelectedFile();
  clearPastedCode();
  setUploadMode('file');
  $('token-input').value = '';
  $('invite-input').value = '';
  $('team-name-input').value = '';
  $('new-token-banner').hidden = true;
  $('issued-token-value').textContent = '';
  $('versions-body').replaceChildren();
  $('events-list').replaceChildren();
  $('submit-feedback').hidden = true;
  $('estimate-status-box').hidden = true;
  $('estimate-result-grid').hidden = true;
  $('estimate-result-grid').replaceChildren();
  $('estimate-footnote').hidden = true;
  for (const dialog of document.querySelectorAll('dialog[open]')) dialog.close();
  showAuthView(authError);
  if (notice) toast(notice);
}

/* ---------- Render ---------- */
function renderProfile(profile) {
  if (profile.group !== session.profile?.group || profile.name !== session.profile?.name) {
    $('team-name-input').value = profile.name ?? '';
  }
  session.profile = profile;

  const groupLabel = `第 ${profile.group} 组`;
  $('team-heading').textContent = profile.name || groupLabel;
  $('team-avatar').textContent = profile.name ? [...profile.name][0].toUpperCase() : String(profile.group).slice(-2);
  $('team-sub').replaceChildren(
    profile.name ? `${groupLabel} · ` : '',
    '北京时间 ',
    h('time', { id: 'ws-beijing-clock', text: clockFormatter.format(Date.now() + session.clockOffsetMs) }),
  );

  const badge = $('membership-badge');
  badge.className = `badge badge-dot ${profile.active ? 'badge-ok' : 'badge-warn'}`;
  $('membership-badge-text').textContent = profile.active ? '参赛中' : '已暂停';
  $('toggle-membership-btn').textContent = profile.active ? '暂停参赛' : '恢复参赛';

  renderPipeline(profile);
  renderEstimate(profile);
  renderVersions(profile);
  renderEvents(profile.events);
}

function stopEstimatePolling() {
  if (session.estimateTimer) {
    window.clearInterval(session.estimateTimer);
    session.estimateTimer = 0;
  }
}

function ensureEstimatePolling() {
  if (session.estimateTimer) return;
  session.estimateTimer = window.setInterval(() => {
    if (document.hidden || !session.token) return;
    const st = session.profile?.estimate?.record?.status;
    if (st !== 'queued' && st !== 'running') {
      stopEstimatePolling();
      return;
    }
    guarded(() => refreshProfile({ silent: true })).catch(() => {});
  }, 5000);
}

function renderEstimate(profile) {
  const est = profile.estimate;
  const rec = est?.record || null;
  const badge = $('estimate-badge');
  const btn = $('run-estimate-btn');
  const hint = $('estimate-hint');
  const statusBox = $('estimate-status-box');
  const grid = $('estimate-result-grid');
  const foot = $('estimate-footnote');

  const currentTag = profile.current !== null ? vLabel(profile.current_seq, profile.current) : null;
  btn.textContent = currentTag ? `估算 ${currentTag} 今日排名` : '估算当前版本今日排名';
  btn.disabled = session.estimateSubmitting || !est?.available;

  if (rec?.status === 'queued') {
    badge.className = 'badge badge-dot badge-warn';
    badge.textContent = '排队中';
    hint.textContent = est.reason || '已加入串行队列';
    const recTag = vLabel(rec.version_seq, rec.version);
    const ahead = rec.queue_position > 0 ? `（前方 ${rec.queue_position} 个任务）` : '（即将开始）';
    statusBox.className = 'callout';
    statusBox.replaceChildren(h('span', null,
      h('strong', { text: `${recTag} 已进入今日估榜队列${ahead}。` }),
      ' 后台每分钟自动调度，通常需 10–60 秒，完成后本页将自动刷新结果。',
    ));
    statusBox.hidden = false;
    grid.hidden = true;
    foot.hidden = true;
    ensureEstimatePolling();
    return;
  }

  if (rec?.status === 'running') {
    badge.className = 'badge badge-dot badge-accent';
    badge.textContent = '估测中';
    hint.textContent = est.reason || '正在隔离沙箱中估测';
    const recTag = vLabel(rec.version_seq, rec.version);
    statusBox.className = 'callout';
    statusBox.replaceChildren(h('span', null,
      h('strong', { text: `正在隔离沙箱中估测 ${recTag}…` }),
      ' 完成后本页会自动显示估测位次与得分。',
    ));
    statusBox.hidden = false;
    grid.hidden = true;
    foot.hidden = true;
    ensureEstimatePolling();
    return;
  }

  stopEstimatePolling();

  if (rec?.status === 'ready' && rec.result) {
    const r = rec.result;
    badge.className = 'badge badge-dot badge-ok';
    badge.textContent = '今日已估测';
    hint.textContent = est.reason || '今日估榜名额已使用（每组每日限 1 次）';
    statusBox.hidden = true;

    const errObj = r.errors || {};
    const errTotal = Object.values(errObj).reduce((acc, n) => acc + n, 0);
    const errParts = [`超时 ${errObj.timeout || 0}`, `异常 ${errObj.exception || 0}`, `非法返回 ${errObj.invalid || 0}`];
    const rankSub = r.baseline_rank !== null && r.baseline_rank !== undefined
      ? `今日正式第 ${r.baseline_rank} 名`
      : '今日正式榜未参评';
    const deltaPart = r.score_delta !== null && r.score_delta !== undefined
      ? ` · 较今日 ${formatSignedInt(r.score_delta)}`
      : '';
    const cells = [
      h('div', { className: 'estimate-cell' },
        h('span', { className: 'stat-label', text: '估测排名' }),
        h('span', { className: 'stat-value num', text: `第 ${r.rank} / ${r.total_groups} 名` }),
        h('span', { className: 'stat-foot', text: rankSub }),
      ),
      h('div', { className: 'estimate-cell' },
        h('span', { className: 'stat-label', text: '估测总分' }),
        h('span', { className: `stat-value num${r.score < 0 ? ' tone-neg' : ''}`, text: formatSignedInt(r.score) }),
        h('span', { className: 'stat-foot num', text: `场均 ${formatSignedFloat(r.avg)}${deltaPart}` }),
      ),
    ];
    if (r.ref_games > 0 && typeof r.ref_score === 'number') {
      const refSelf = r.ref_score / r.ref_games;
      const refOpp = typeof r.ref_opp_score === 'number' ? r.ref_opp_score / r.ref_games : null;
      const refStr = refOpp !== null ? `${formatSignedFloat(refSelf)} / ${formatSignedFloat(refOpp)}` : formatSignedFloat(refSelf);
      cells.push(h('div', { className: 'estimate-cell' },
        h('span', { className: 'stat-label', text: '估测对强基准' }),
        h('span', { className: `stat-value num${refSelf < 0 ? ' tone-neg' : ''}`, text: refStr }),
        h('span', { className: 'stat-foot', text: `${r.ref_name || '强基准'} · ${r.ref_games} 场` }),
      ));
    }
    cells.push(h('div', { className: 'estimate-cell' },
      h('span', { className: 'stat-label', text: '估测运行错误' }),
      h('span', { className: `stat-value num${errTotal > 0 ? ' tone-neg' : ''}`, text: String(errTotal) }),
      h('span', { className: 'stat-foot', text: errParts.join(' · ') }),
    ));
    grid.replaceChildren(...cells);
    grid.hidden = false;

    const modeLabel = r.mode === 'exact' ? '小规模全量精算' : '均值场增量近似';
    const recTag = vLabel(r.version_seq, r.version);
    foot.textContent = `估测版本 ${recTag} · 复用今日 ${r.seed_count} 个种子 · ${modeLabel}（共 ${r.roster_size} 方）· 仅供参考，不上公开榜，以次日 08:00 正式榜为准。`;
    foot.hidden = false;
    return;
  }

  if (rec?.status === 'failed') {
    badge.className = 'badge badge-warn';
    badge.textContent = '可重试';
    hint.textContent = est?.available ? '上次估榜中断，未消耗今日名额，可重试' : (est?.reason || '');
    statusBox.className = 'callout callout-bad';
    statusBox.replaceChildren(strokeIcon(ICON_X), h('span', { text: rec.error || '估榜执行中断，未消耗今日名额。' }));
    statusBox.hidden = false;
    grid.hidden = true;
    foot.hidden = true;
    return;
  }

  badge.className = 'badge badge-outline';
  badge.textContent = est?.available ? '今日可用 · 1 次' : '每日 1 次';
  hint.textContent = est?.available
    ? `北京时间 ${est.window || '08:00–23:30'} 开放；${est.mode === 'exact' ? '当前人数较少将执行全量精算' : '将采用均值场增量近似'}（仅消耗今日 1 次名额）`
    : (est?.reason || '暂不可用');
  statusBox.hidden = true;
  grid.hidden = true;
  foot.hidden = true;
}

function renderPipeline(profile) {
  const frozen = profile.frozen;
  const current = profile.versions.find((v) => v.id === profile.current) || null;
  const currentHash = profile.current_sha256 ?? current?.sha256;
  const frozenTag = frozen ? vLabel(frozen.seq, frozen.version) : null;
  const currentTag = profile.current !== null ? vLabel(profile.current_seq ?? current?.seq, profile.current) : null;

  $('kpi-frozen').textContent = frozenTag || '—';
  $('kpi-frozen').classList.toggle('muted', !frozen);
  $('kpi-frozen-hash').textContent = frozen ? shortHash(frozen.sha256) : '今日 00:00 未纳入参赛名单';
  $('kpi-frozen-hash').title = frozen?.sha256 || '';

  $('kpi-current').textContent = currentTag || '—';
  $('kpi-current').classList.toggle('muted', profile.current === null);
  $('kpi-current-hash').textContent = currentHash ? shortHash(currentHash)
    : profile.current === null ? '尚未提交通过验证的策略' : '当前版本不在最近版本列表中';
  $('kpi-current-hash').title = currentHash || '';

  const badge = $('schedule-sync-badge');
  const text = $('schedule-sync-text');
  let tone = 'badge-accent';
  let label = '';
  let detail = '';
  if (!profile.active) {
    tone = 'badge-warn';
    label = '已暂停参赛';
    detail = '下次冻结不会纳入本组。恢复参赛需在 00:00 前操作。';
  } else if (profile.current === null) {
    tone = 'badge-warn';
    label = '缺少生效版本';
    detail = '提交一份通过验证的策略，才能参加下次评测。';
  } else if (!frozen) {
    label = '将首次参赛';
    detail = `${currentTag} 会在下次 00:00 冻结并参加评测。`;
  } else if (frozen.version === profile.current) {
    tone = 'badge-ok';
    label = '版本一致';
    detail = '下次冻结继续使用今日参赛的版本。';
  } else {
    label = '已排期更新';
    detail = `下次 00:00 将从 ${frozenTag} 切换到 ${currentTag}。`;
  }
  badge.className = `badge badge-dot ${tone}`;
  badge.textContent = label;
  badge.hidden = false;
  text.textContent = detail;

  const published = profile.errors !== null && profile.errors !== undefined;
  const errs = published ? profile.errors : {};
  const known = ['timeout', 'exception', 'invalid'];
  const total = Object.values(errs).reduce((acc, n) => acc + n, 0);
  const totalEl = $('kpi-errors-total');
  totalEl.textContent = published ? String(total) : '—';
  totalEl.classList.toggle('tone-neg', total > 0);
  totalEl.classList.toggle('muted', !published);
  if (!published) {
    $('kpi-errors-detail').textContent = '北京时间 08:00 后公布当日统计';
  } else {
    const parts = [`超时 ${errs.timeout || 0}`, `异常 ${errs.exception || 0}`, `非法返回 ${errs.invalid || 0}`];
    for (const [k, v] of Object.entries(errs)) if (!known.includes(k)) parts.push(`${k} ${v}`);
    if (profile.review_seeds) parts.push('需人工复核（' + profile.review_seeds + ' 个种子）');
    $('kpi-errors-detail').textContent = parts.join(' · ');
  }
}

function renderVersions(profile) {
  const versions = profile.versions;
  const frozen = profile.frozen;
  $('versions-count').textContent = `${versions.length} 个版本`;
  $('versions-table-wrap').hidden = versions.length === 0;
  $('versions-empty').hidden = versions.length > 0;

  const rows = versions.map((v) => {
    const isCurrent = v.id === profile.current;
    const isFrozen = Boolean(frozen && v.id === frozen.version);
    const tag = vLabel(v.seq, v.id);
    const badges = [];
    if (isCurrent) badges.push(h('span', { className: 'badge badge-accent', text: '下次冻结' }));
    if (isFrozen) badges.push(h('span', { className: 'badge badge-ok', text: '今日参赛' }));
    if (!badges.length) badges.push(h('span', { className: 'badge badge-outline', text: '留存' }));

    const action = isCurrent
      ? h('span', { className: 'hint', text: '当前' })
      : h('button', {
        className: 'btn btn-secondary btn-xs',
        type: 'button',
        text: '设为下次版本',
        onclick: (event) => handleRestoreVersion(v.id, tag, event.currentTarget),
      });

    return h('tr', { className: isCurrent ? 'is-current' : null },
      h('td', { className: 'version-id', text: tag }),
      h('td', null, h('div', { className: 'badge-group' }, ...badges)),
      h('td', null, h('div', { className: 'hash-cell' },
        h('code', { className: 'hash', text: shortHash(v.sha256), title: v.sha256 }),
        h('button', {
          className: 'btn btn-ghost btn-xs', type: 'button', text: '复制', 'aria-label': `复制 ${tag} 的 SHA-256`,
          onclick: () => copyText(v.sha256, `已复制 ${tag} 的 SHA-256`),
        }),
      )),
      h('td', { className: 'r time-cell', text: stampFormatter.format(v.created / 1000), title: fullFormatter.format(v.created / 1000) }),
      h('td', { className: 'r' }, action),
    );
  });
  $('versions-body').replaceChildren(...rows);
}

function renderEvents(events) {
  $('events-list').hidden = events.length === 0;
  $('events-empty').hidden = events.length > 0;
  $('events-list').replaceChildren(...events.map((ev) => {
    const ok = ev.status === 'validated';
    return h('li', { className: 'event-item' },
      h('span', { className: `event-mark ${ok ? 'is-ok' : 'is-bad'}` }, strokeIcon(ok ? ICON_CHECK : ICON_X)),
      h('span', { className: 'event-text' },
        ok ? '验证通过' : '验证未通过',
        h('small', { text: ok ? '已成为下次冻结版本' : '保留原有版本' }),
      ),
      h('time', { className: 'event-time', text: stampFormatter.format(ev.at / 1000), title: fullFormatter.format(ev.at / 1000) }),
    );
  }));
}

async function refreshProfile({ silent = false } = {}) {
  const epoch = session.epoch;
  const request = ++session.profileRequest;
  session.profileRequestedAt = Date.now();
  const data = await api('me');
  if (epoch !== session.epoch || request !== session.profileRequest) return undefined;
  renderProfile(data);
  if (!silent) showWorkspaceView();
  return data;
}

async function refreshAfterChange(epoch) {
  try {
    await guarded(() => refreshProfile({ silent: true }));
  } catch {
    if (epoch === session.epoch) toast('操作已完成，暂时无法刷新小组资料。', 'info');
  }
}

/* ---------- File selection, paste editor & local pre-check ---------- */
const utf8Encoder = new TextEncoder();

async function sha256Hex(bytes) {
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('');
}

function buildPrecheckHint(decodedText, size, utf8Ok, { emptyMsg, oversizeMsg }) {
  if (!size) return emptyMsg;
  if (size > MAX_BYTES) return oversizeMsg;
  if (!utf8Ok) return '请将文件另存为 UTF-8 编码';
  const warnings = [];
  if (decodedText) {
    if (!/\bdef\s+strategy\s*\(/.test(decodedText)) warnings.push('未检测到 def strategy(...) 入口定义');
    if (/^[ \t]*(?:global|nonlocal)\s+/m.test(decodedText)) warnings.push('检测到 global/nonlocal 语句（课程规则禁止）');
  }
  return warnings.length
    ? `提示：${warnings.join('；')}（仍可尝试提交由沙箱最终判定）`
    : '本地预检通过，可以提交到沙箱验证';
}

function activeSubmission() {
  if (session.uploadMode === 'paste') {
    const bytes = session.pasteBytes;
    const ready = Boolean(bytes && bytes.length > 0 && bytes.length <= MAX_BYTES);
    return {
      mode: 'paste',
      ready,
      bytes,
      sha256: session.pasteSha256,
      hint: session.pasteHint,
    };
  }
  const bytes = session.selectedBytes;
  const ready = Boolean(session.selectedFile && bytes && session.selectedUtf8Ok && bytes.length > 0 && bytes.length <= MAX_BYTES);
  return {
    mode: 'file',
    ready,
    bytes,
    sha256: session.selectedSha256,
    hint: session.selectedHint,
  };
}

function syncSubmitControls() {
  const sub = activeSubmission();
  $('submit-strategy-btn').disabled = session.submitting || !sub.ready;
  $('submit-hint').textContent = session.submitting ? '正在隔离沙箱中验证，通常需要几秒钟' : sub.hint;
}

function setUploadMode(mode) {
  session.uploadMode = mode === 'paste' ? 'paste' : 'file';
  const isFile = session.uploadMode === 'file';
  $('tab-upload-file').setAttribute('aria-selected', String(isFile));
  $('tab-upload-file').tabIndex = isFile ? 0 : -1;
  $('tab-upload-paste').setAttribute('aria-selected', String(!isFile));
  $('tab-upload-paste').tabIndex = isFile ? -1 : 0;
  $('panel-upload-file').hidden = !isFile;
  $('panel-upload-paste').hidden = isFile;
  syncSubmitControls();
}

function clearSelectedFile() {
  session.selectedFile = null;
  session.selectedBytes = null;
  session.selectedSha256 = null;
  session.selectedUtf8Ok = false;
  session.selectedHint = '请先选择 .py 文件';
  $('file-input').value = '';
  $('file-preview-box').hidden = true;
  $('dropzone').hidden = false;
  $('code-preview-details').open = false;
  $('code-preview-text').textContent = '';
  if (session.uploadMode === 'file') syncSubmitControls();
}

function clearPastedCode() {
  if (session.pasteHashTimer) {
    window.clearTimeout(session.pasteHashTimer);
    session.pasteHashTimer = 0;
  }
  session.pasteSeq += 1;
  session.pasteBytes = null;
  session.pasteSha256 = null;
  session.pasteHint = '请先粘贴 Python 策略代码';
  $('code-paste-input').value = '';
  $('paste-size-text').textContent = `0 / ${MAX_BYTES.toLocaleString('zh-CN')} 字节`;
  const meter = $('paste-size-meter');
  meter.style.setProperty('--p', '0');
  meter.className = 'meter';
  $('paste-check-utf8').textContent = '—';
  $('paste-check-utf8').className = '';
  $('paste-check-sha256').textContent = '—';
  $('paste-check-sha256').title = '';
  $('clear-paste-btn').disabled = true;
  if (session.uploadMode === 'paste') syncSubmitControls();
}

function inspectPastedCode(rawText) {
  if (session.pasteHashTimer) {
    window.clearTimeout(session.pasteHashTimer);
    session.pasteHashTimer = 0;
  }
  const seq = ++session.pasteSeq;
  session.pasteSha256 = null;
  $('submit-feedback').hidden = true;
  $('clear-paste-btn').disabled = rawText.length === 0;

  const meter = $('paste-size-meter');
  const utf8El = $('paste-check-utf8');
  const shaEl = $('paste-check-sha256');
  shaEl.title = '';

  if (!rawText.length) {
    session.pasteBytes = null;
    session.pasteHint = '请先粘贴 Python 策略代码';
    $('paste-size-text').textContent = `0 / ${MAX_BYTES.toLocaleString('zh-CN')} 字节`;
    meter.style.setProperty('--p', '0');
    meter.className = 'meter';
    utf8El.textContent = '—';
    utf8El.className = '';
    shaEl.textContent = '—';
    syncSubmitControls();
    return;
  }

  // Avoid encoding megabyte accidental pastes; UTF-8 byte length is always >= JS string length.
  if (rawText.length > MAX_BYTES * 2) {
    session.pasteBytes = null;
    session.pasteHint = '代码超过 32 KiB 上限，请精简后再试';
    $('paste-size-text').textContent = `> ${(MAX_BYTES * 2).toLocaleString('zh-CN')} / ${MAX_BYTES.toLocaleString('zh-CN')} 字节`;
    meter.style.setProperty('--p', '1');
    meter.className = 'meter is-bad';
    utf8El.textContent = '— 已跳过（超过 32 KiB 上限）';
    utf8El.className = 'muted';
    shaEl.textContent = '—';
    syncSubmitControls();
    return;
  }

  const bytes = utf8Encoder.encode(rawText);
  const size = bytes.length;
  const sizeOk = size > 0 && size <= MAX_BYTES;
  $('paste-size-text').textContent = `${size.toLocaleString('zh-CN')} / ${MAX_BYTES.toLocaleString('zh-CN')} 字节`;
  meter.style.setProperty('--p', Math.min(1, size / MAX_BYTES).toFixed(4));
  meter.className = `meter ${!sizeOk ? 'is-bad' : size > MAX_BYTES * 0.85 ? 'is-warn' : 'is-ok'}`;

  if (!sizeOk) {
    session.pasteBytes = null;
    session.pasteHint = `超出 32 KiB 上限（${size.toLocaleString('zh-CN')} 字节）`;
    utf8El.textContent = '— 已跳过（超过 32 KiB 上限）';
    utf8El.className = 'muted';
    shaEl.textContent = '—';
    syncSubmitControls();
    return;
  }

  session.pasteBytes = bytes;
  utf8El.textContent = '✓ 合法';
  utf8El.className = 'check-ok';
  session.pasteHint = buildPrecheckHint(rawText, size, true, {
    emptyMsg: '请先粘贴 Python 策略代码',
    oversizeMsg: `超出 32 KiB 上限（${size.toLocaleString('zh-CN')} 字节）`,
  });
  syncSubmitControls();

  if (globalThis.crypto?.subtle) {
    shaEl.textContent = '计算中…';
    session.pasteHashTimer = window.setTimeout(async () => {
      session.pasteHashTimer = 0;
      try {
        const hex = await sha256Hex(bytes);
        if (session.pasteSeq !== seq) return;
        session.pasteSha256 = hex;
        shaEl.textContent = shortHash(hex);
        shaEl.title = hex;
      } catch {
        if (session.pasteSeq === seq) shaEl.textContent = '当前环境不可用';
      }
    }, 120);
  } else {
    shaEl.textContent = '仅在 HTTPS 下可用';
  }
}

async function inspectSelectedFile(file) {
  if (!file) return clearSelectedFile();
  session.selectedFile = file;
  session.selectedBytes = null;
  session.selectedSha256 = null;
  session.selectedUtf8Ok = false;
  session.selectedHint = '正在读取文件…';
  $('submit-feedback').hidden = true;

  const size = file.size;
  const sizeOk = size > 0 && size <= MAX_BYTES;
  $('dropzone').hidden = true;
  $('file-preview-box').hidden = false;
  $('file-name').textContent = file.name;
  $('file-name').title = file.name;
  $('file-size-text').textContent = `${size.toLocaleString('zh-CN')} / ${MAX_BYTES.toLocaleString('zh-CN')} 字节`;
  const meter = $('size-meter');
  meter.style.setProperty('--p', Math.min(1, size / MAX_BYTES).toFixed(4));
  meter.className = `meter ${!sizeOk ? 'is-bad' : size > MAX_BYTES * 0.85 ? 'is-warn' : 'is-ok'}`;

  const utf8El = $('check-utf8');
  const shaEl = $('check-sha256');
  shaEl.title = '';
  syncSubmitControls();

  if (!sizeOk) {
    utf8El.textContent = size === 0 ? '✕ 文件为空' : '— 已跳过（超过 32 KiB 上限）';
    utf8El.className = size === 0 ? 'check-bad' : 'muted';
    shaEl.textContent = '—';
    $('code-preview-text').textContent = size === 0 ? '文件为空。' : '文件超过 32,768 字节上限，未在浏览器中读取预览。';
    session.selectedHint = size === 0 ? '文件为空，无法提交' : '文件超过 32 KiB 上限，请精简后再试';
    syncSubmitControls();
    return;
  }

  shaEl.textContent = '计算中…';
  let bytes;
  try {
    bytes = new Uint8Array(await file.arrayBuffer());
  } catch {
    if (session.selectedFile !== file) return;
    utf8El.textContent = '✕ 无法读取';
    utf8El.className = 'check-bad';
    shaEl.textContent = '—';
    session.selectedHint = '无法读取文件，请重新选择一个 .py 文件';
    $('code-preview-text').textContent = session.selectedHint;
    syncSubmitControls();
    return;
  }
  if (session.selectedFile !== file) return;
  session.selectedBytes = bytes;

  let decodedText = '';
  try {
    decodedText = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
    session.selectedUtf8Ok = true;
    utf8El.textContent = '✓ 合法';
    utf8El.className = 'check-ok';
    $('code-preview-text').textContent = decodedText.slice(0, 12_000) + (decodedText.length > 12_000 ? '\n…（仅预览前 12,000 个字符）' : '');
  } catch {
    utf8El.textContent = '✕ 不是合法的 UTF-8';
    utf8El.className = 'check-bad';
    $('code-preview-text').textContent = '无法按 UTF-8 解码该文件。';
  }

  if (globalThis.crypto?.subtle) {
    try {
      const hex = await sha256Hex(bytes);
      if (session.selectedFile !== file) return;
      session.selectedSha256 = hex;
      shaEl.textContent = shortHash(hex);
      shaEl.title = hex;
    } catch {
      if (session.selectedFile !== file) return;
      shaEl.textContent = '当前环境不可用';
    }
  } else {
    shaEl.textContent = '仅在 HTTPS 下可用';
  }

  session.selectedHint = buildPrecheckHint(decodedText, size, session.selectedUtf8Ok, {
    emptyMsg: '文件为空，无法提交',
    oversizeMsg: `超出 32 KiB 上限（${size.toLocaleString('zh-CN')} 字节）`,
  });
  syncSubmitControls();
}

/* ---------- Actions ---------- */
async function handleRestoreVersion(versionId, versionTag, button) {
  const epoch = session.epoch;
  const ok = await confirmDialog({
    title: `将 ${versionTag} 设为下次冻结版本？`,
    desc: '今日已冻结的参赛版本不受影响；更改会在下次北京时间 00:00 冻结时生效，之前可随时改回。',
    ok: '设为下次版本',
  });
  if (!ok || epoch !== session.epoch) return;
  setBusy(button, true);
  try {
    const restored = await guarded(() => api('restore', { method: 'POST', data: { version: versionId } }));
    if (restored && epoch === session.epoch) {
      toast(`${versionTag} 已设为下次冻结版本`, 'success');
      await refreshAfterChange(epoch);
    }
  } catch (err) {
    if (epoch === session.epoch) toast(err.message, 'error');
  } finally {
    if (epoch === session.epoch && button.isConnected) setBusy(button, false);
  }
}

async function handleToggleMembership() {
  if (!session.profile) return;
  const epoch = session.epoch;
  const nextActive = !session.profile.active;
  const ok = await confirmDialog(nextActive
    ? { title: '恢复参赛？', desc: '本组会从下次北京时间 00:00 冻结起重新参加评测。', ok: '恢复参赛' }
    : { title: '暂停参赛？', desc: '本组将不参加下次冻结及之后的评测，今日已冻结的场次照常进行。令牌和版本都会保留，可随时恢复。', ok: '暂停参赛', tone: 'warn' });
  if (!ok || epoch !== session.epoch) return;
  const button = $('toggle-membership-btn');
  setBusy(button, true);
  try {
    const updated = await guarded(() => api('membership', { method: 'POST', data: { active: nextActive } }));
    if (updated && epoch === session.epoch) {
      toast(nextActive ? '已设置为下次冻结起恢复参赛' : '已设置为下次冻结起暂停参赛', 'success');
      await refreshAfterChange(epoch);
    }
  } catch (err) {
    if (epoch === session.epoch) toast(err.message, 'error');
  } finally {
    if (epoch === session.epoch) setBusy(button, false);
  }
}

async function handleRequestEstimate() {
  const profile = session.profile;
  if (!profile?.estimate?.available || profile.current === null || session.estimateSubmitting) return;
  const epoch = session.epoch;
  const version = profile.current;
  const tag = vLabel(profile.current_seq, version);
  const ok = await confirmDialog({
    title: `估算 ${tag} 今日大致排名？`,
    desc: `将使用当前生效版本 ${tag} 对照今日已公布场次在隔离沙箱中异步估测。每组每日仅限 1 次（不上公开榜、不暴露单场对手分），结果仅供参考。`,
    ok: '开始估算',
  });
  if (!ok || epoch !== session.epoch) return;
  const button = $('run-estimate-btn');
  session.estimateSubmitting = true;
  setBusy(button, true);
  try {
    const estimate = await guarded(() => api('estimate', { method: 'POST', data: { version } }));
    if (estimate && epoch === session.epoch) {
      session.profileRequest += 1;
      session.profile = { ...session.profile, estimate };
      renderEstimate(session.profile);
      toast('已加入今日估榜队列，完成后自动更新', 'success');
      await refreshAfterChange(epoch);
    }
  } catch (err) {
    if (epoch === session.epoch) {
      toast(err.message, 'error');
      if (err.status === 409) await guarded(() => refreshProfile({ silent: true })).catch(() => {});
    }
  } finally {
    if (epoch === session.epoch) {
      session.estimateSubmitting = false;
      setBusy(button, false);
      renderEstimate(session.profile);
    }
  }
}

async function handleSubmitStrategy() {
  const sub = activeSubmission();
  if (!session.profile || session.submitting || !sub.ready || !sub.bytes) return;
  const epoch = session.epoch;
  const payload = sub.bytes;
  const mode = sub.mode;
  let expectedSha = sub.sha256;
  const button = $('submit-strategy-btn');
  const feedback = $('submit-feedback');
  session.submitting = true;
  setBusy(button, true);
  button.textContent = '验证中…';
  syncSubmitControls();
  feedback.hidden = true;

  try {
    if (!expectedSha && globalThis.crypto?.subtle) {
      expectedSha = await sha256Hex(payload).catch(() => null);
    }
    if (epoch !== session.epoch) return;
    const result = await guarded(() => api('strategy', {
      method: 'POST',
      data: payload,
      contentType: 'application/octet-stream',
    }));
    if (!result || epoch !== session.epoch) return;
    const tag = vLabel(result.seq, result.id);
    const mismatch = expectedSha && result.sha256 !== expectedSha;
    feedback.className = `callout ${mismatch ? 'callout-warn' : 'callout-ok'}`;
    feedback.replaceChildren(
      strokeIcon(mismatch ? ICON_X : ICON_CHECK),
      h('span', null,
        h('strong', { text: mismatch ? `服务器确认已入库为 ${tag}，但摘要与本地内容不一致。` : `验证通过，已入库为 ${tag}。` }),
        mismatch ? '请核对版本列表与服务端回执。'
          : ` ${expectedSha ? '摘要与本地一致' : '服务端摘要'}（${shortHash(result.sha256)}），将在下次北京时间 00:00 冻结。`,
      ),
    );
    feedback.hidden = false;
    if (!mismatch) {
      if (mode === 'paste' && session.pasteBytes === payload) clearPastedCode();
      if (mode === 'file' && session.selectedBytes === payload) clearSelectedFile();
      toast(`${tag} 验证通过`, 'success');
    }
    await refreshAfterChange(epoch);
  } catch (err) {
    if (epoch !== session.epoch) return;
    const rejected = err.status >= 400 && err.status < 500;
    feedback.className = 'callout callout-bad';
    feedback.replaceChildren(
      strokeIcon(ICON_X),
      h('span', null,
        h('strong', { text: rejected ? '验证未通过：' : '未能确认提交结果：' }), err.message, h('br'),
        rejected ? '原有版本保持不变。' : '请先刷新版本列表确认提交状态，再决定是否重试。',
        err.requestId ? ` 请求编号 ${err.requestId}。` : '',
      ),
    );
    feedback.hidden = false;
    await guarded(() => refreshProfile({ silent: true })).catch(() => {});
  } finally {
    if (epoch === session.epoch) {
      session.submitting = false;
      button.classList.remove('is-busy');
      button.textContent = '验证并提交';
      syncSubmitControls();
    }
  }
}

async function handleSaveName(event) {
  event.preventDefault();
  const input = $('team-name-input');
  const name = input.value.replace(/^ +| +$/g, '');
  if (!name || name.length > 12 || NAME_ALLOWED.test(name) || !NAME_REQUIRED.test(name)) {
    input.setAttribute('aria-invalid', 'true');
    toast('组名须为 1–12 个字符，包含汉字、字母或数字', 'error');
    input.focus();
    return;
  }
  input.removeAttribute('aria-invalid');
  const epoch = session.epoch;
  const button = $('team-name-save');
  setBusy(button, true);
  try {
    const saved = await guarded(() => api('name', { method: 'POST', data: { name } }));
    if (!saved || epoch !== session.epoch) return;
    session.profileRequest += 1;
    renderProfile({ ...session.profile, name: saved.name });
    input.value = saved.name;
    toast('组名已保存，下次冻结后随榜单公开', 'success');
    await refreshAfterChange(epoch);
  } catch (err) {
    if (epoch === session.epoch) toast(err.message, 'error');
  } finally {
    if (epoch === session.epoch) setBusy(button, false);
  }
}

/* ---------- Auth ---------- */
function setAuthTab(mode) {
  const isLogin = mode === 'login';
  for (const [tab, active] of [[$('tab-login'), isLogin], [$('tab-enroll'), !isLogin]]) {
    tab.setAttribute('aria-selected', String(active));
    tab.tabIndex = active ? 0 : -1;
  }
  $('panel-login').hidden = !isLogin;
  $('panel-enroll').hidden = isLogin;
  $('auth-error').hidden = true;
  (isLogin ? $('token-input') : $('invite-input')).focus({ preventScroll: true });
}

function bindVisibilityToggle(buttonId, inputId) {
  $(buttonId).addEventListener('click', () => {
    const input = $(inputId);
    const showing = input.type === 'text';
    input.type = showing ? 'password' : 'text';
    $(buttonId).textContent = showing ? '显示' : '隐藏';
  });
}

function showIssuedTokenBanner(token) {
  session.issuedPending = true;
  session.issuedVisible = true;
  $('issued-token-value').textContent = token;
  $('toggle-issued-btn').textContent = '隐藏';
  $('issued-ack').checked = false;
  $('dismiss-issued-btn').disabled = true;
  $('new-token-banner').hidden = false;
}

async function loadIssuedProfile() {
  const button = $('retry-issued-profile');
  if (!session.token || session.profile || button.disabled) return;
  const epoch = session.epoch;
  const status = $('issued-profile-status');
  status.textContent = '令牌已签发，正在加载小组资料…';
  setBusy(button, true);
  try {
    await refreshProfile();
  } catch (err) {
    if (epoch === session.epoch) {
      status.textContent = `令牌已签发，小组资料暂未加载。${err.message}。请先保存令牌，再重新加载控制台。`;
    }
  } finally {
    if (epoch === session.epoch) setBusy(button, false);
  }
}

function setAuthBusy(busy) {
  setBusy($('login-submit'), busy);
  setBusy($('enroll-submit'), busy);
}

/* ---------- Wiring ---------- */
function bindEvents() {
  $('tab-login').addEventListener('click', () => setAuthTab('login'));
  $('tab-enroll').addEventListener('click', () => setAuthTab('enroll'));
  for (const tab of [$('tab-login'), $('tab-enroll')]) {
    tab.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        e.preventDefault();
        const next = tab.id === 'tab-login' ? 'enroll' : 'login';
        setAuthTab(next);
        $(`tab-${next}`).focus();
      }
    });
  }
  bindVisibilityToggle('toggle-token-vis', 'token-input');
  bindVisibilityToggle('toggle-invite-vis', 'invite-input');

  $('panel-login').addEventListener('submit', async (e) => {
    e.preventDefault();
    const raw = $('token-input').value.trim();
    if (!raw || $('login-submit').disabled || session.token) return;
    const epoch = ++session.epoch;
    setAuthBusy(true);
    $('auth-error').hidden = true;
    try {
      session.token = raw;
      const profile = await refreshProfile();
      if (!profile || epoch !== session.epoch) return;
      $('token-input').value = '';
      toast(`已进入第 ${profile.group} 组控制台`, 'success');
    } catch (err) {
      if (epoch !== session.epoch) return;
      session.token = '';
      showAuthView(err.status === 401 ? '令牌无效或已被撤销，请检查后重试。' : err.message);
    } finally {
      if (epoch === session.epoch) setAuthBusy(false);
    }
  });

  $('panel-enroll').addEventListener('submit', async (e) => {
    e.preventDefault();
    const invite = $('invite-input').value.trim();
    if (!invite || $('enroll-submit').disabled || session.token) return;
    const epoch = ++session.epoch;
    setAuthBusy(true);
    $('auth-error').hidden = true;
    try {
      const enrolled = await api('enroll', { method: 'POST', data: { invite }, auth: false });
      if (epoch !== session.epoch) return;
      $('invite-input').value = '';
      session.token = enrolled.token;
      showIssuedTokenBanner(enrolled.token);
      showWorkspaceView();
      toast(`第 ${enrolled.group} 组激活成功，请立即备份访问令牌`, 'success');
    } catch (err) {
      if (epoch === session.epoch) showAuthView(err.status === 401 ? '邀请码无效或已被使用。' : err.message);
      return;
    } finally {
      if (epoch === session.epoch) setAuthBusy(false);
    }
    if (epoch === session.epoch) await loadIssuedProfile();
  });
  $('retry-issued-profile').addEventListener('click', loadIssuedProfile);

  $('toggle-issued-btn').addEventListener('click', () => {
    session.issuedVisible = !session.issuedVisible;
    $('issued-token-value').textContent = session.issuedVisible ? session.token : '•'.repeat(43);
    $('toggle-issued-btn').textContent = session.issuedVisible ? '隐藏' : '显示';
  });
  $('copy-issued-btn').addEventListener('click', async () => {
    const epoch = session.epoch;
    if (session.token && await copyText(session.token, '已复制访问令牌，请妥善保存') && epoch === session.epoch) {
      $('issued-ack').checked = true;
      $('dismiss-issued-btn').disabled = false;
    }
  });
  $('issued-ack').addEventListener('change', (e) => { $('dismiss-issued-btn').disabled = !e.target.checked; });
  $('dismiss-issued-btn').addEventListener('click', () => {
    session.issuedPending = false;
    $('new-token-banner').hidden = true;
    $('issued-token-value').textContent = '';
  });
  window.addEventListener('beforeunload', (e) => {
    if (session.issuedPending) {
      e.preventDefault();
      e.returnValue = '';
    }
  });

  $('signout-btn').addEventListener('click', async () => {
    const epoch = session.epoch;
    if (session.issuedPending && !(await confirmDialog({
      title: '还没确认保存令牌',
      desc: '退出后令牌将从页面清除且无法再次显示。确定已经保存好了吗？',
      ok: '仍然退出',
      tone: 'warn',
    }))) return;
    if (epoch === session.epoch) signOut();
  });

  $('refresh-me-btn').addEventListener('click', async () => {
    const epoch = session.epoch;
    const button = $('refresh-me-btn');
    setBusy(button, true);
    try {
      if (await guarded(() => refreshProfile({ silent: true })) && epoch === session.epoch) toast('已刷新本组状态');
    } catch (err) {
      if (epoch === session.epoch) toast(err.message, 'error');
    } finally {
      if (epoch === session.epoch) setBusy(button, false);
    }
  });
  $('toggle-membership-btn').addEventListener('click', handleToggleMembership);
  $('team-name-form').addEventListener('submit', handleSaveName);
  $('team-name-input').addEventListener('input', (e) => e.target.removeAttribute('aria-invalid'));

  $('tab-upload-file').addEventListener('click', () => setUploadMode('file'));
  $('tab-upload-paste').addEventListener('click', () => {
    setUploadMode('paste');
    $('code-paste-input').focus();
  });
  for (const tab of [$('tab-upload-file'), $('tab-upload-paste')]) {
    tab.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        e.preventDefault();
        const next = tab.id === 'tab-upload-file' ? 'paste' : 'file';
        setUploadMode(next);
        $(`tab-upload-${next}`).focus();
      }
    });
  }
  $('code-paste-input').addEventListener('input', (e) => inspectPastedCode(e.target.value));
  $('clear-paste-btn').addEventListener('click', () => {
    clearPastedCode();
    $('code-paste-input').focus();
  });

  const dropzone = $('dropzone');
  const fileInput = $('file-input');
  dropzone.addEventListener('click', () => fileInput.click());
  dropzone.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      fileInput.click();
    }
  });
  dropzone.addEventListener('dragover', (e) => {
    e.preventDefault();
    dropzone.classList.add('is-dragover');
  });
  dropzone.addEventListener('dragleave', () => dropzone.classList.remove('is-dragover'));
  dropzone.addEventListener('drop', (e) => {
    e.preventDefault();
    dropzone.classList.remove('is-dragover');
    if (e.dataTransfer?.items?.[0]?.webkitGetAsEntry?.()?.isDirectory) {
      toast('请选择单个 .py 文件', 'error');
      return;
    }
    const file = e.dataTransfer?.files?.[0];
    if (file) inspectSelectedFile(file);
  });
  fileInput.addEventListener('change', (e) => {
    const file = e.target.files?.[0];
    if (file) inspectSelectedFile(file);
  });
  $('clear-file-btn').addEventListener('click', () => {
    clearSelectedFile();
    $('dropzone').focus();
  });
  $('submit-strategy-btn').addEventListener('click', handleSubmitStrategy);
  $('run-estimate-btn').addEventListener('click', handleRequestEstimate);

  // Delete flow (native <dialog> provides focus trap, Esc and inert background).
  const deleteModal = $('delete-modal');
  closeOnBackdrop(deleteModal);
  closeOnBackdrop($('confirm-modal'));
  $('open-delete-modal-btn').addEventListener('click', () => {
    $('delete-confirm-input').value = '';
    $('confirm-delete-btn').disabled = true;
    deleteModal.showModal();
    $('delete-confirm-input').focus();
  });
  $('cancel-delete-btn').addEventListener('click', () => deleteModal.close());
  deleteModal.addEventListener('close', () => { $('delete-confirm-input').value = ''; });
  $('delete-confirm-input').addEventListener('input', (e) => {
    $('confirm-delete-btn').disabled = e.target.value.trim() !== 'DELETE';
  });
  $('delete-form').addEventListener('submit', (e) => e.preventDefault());
  $('confirm-delete-btn').addEventListener('click', async () => {
    const epoch = session.epoch;
    const button = $('confirm-delete-btn');
    setBusy(button, true);
    try {
      const deleted = await guarded(() => api('delete', { method: 'POST', data: { confirm: true } }));
      if (!deleted || epoch !== session.epoch) return;
      deleteModal.close();
      session.issuedPending = false;
      signOut('删除请求已记录，访问令牌已立即撤销。');
    } catch (err) {
      if (epoch === session.epoch) toast(err.message, 'error');
    } finally {
      if (epoch === session.epoch) {
        setBusy(button, $('delete-confirm-input').value.trim() !== 'DELETE');
        button.classList.remove('is-busy');
      }
    }
  });
}

/* ---------- Boot ---------- */
$('host-origin').textContent = new URL('.', window.location.href).href;
initTheme();
bindEvents();
updateClocks();
window.setInterval(updateClocks, 1000);
