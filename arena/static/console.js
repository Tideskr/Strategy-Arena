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
  token: '',
  profile: null,
  uploadMode: 'file',
  selectedFile: null,
  selectedBytes: null,
  selectedSha256: null,
  selectedUtf8Ok: false,
  selectedHint: '请先选择 .py 文件',
  pasteText: '',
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
  try {
    await navigator.clipboard.writeText(text);
    toast(message, 'success');
    return true;
  } catch {
    toast('复制失败，请手动选中复制', 'error');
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

function updateClocks() {
  const now = Date.now() + session.clockOffsetMs;
  const nextFreeze = Math.floor((now + OFFSET_MS) / DAY_MS) * DAY_MS - OFFSET_MS + DAY_MS;
  const countdown = formatDuration(nextFreeze - now);
  const clock = clockFormatter.format(now);
  $('freeze-countdown').textContent = countdown;
  $('pipe-countdown').textContent = countdown;
  $('auth-beijing-clock').textContent = clock;
  $('ws-beijing-clock').textContent = clock;
}

/* ---------- API ---------- */
class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

async function api(path, { method = 'GET', data, contentType = 'application/json', auth = true } = {}) {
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
  if (!response.ok) {
    const fallback = response.status === 429 ? '请求过于频繁，请稍后再试'
      : response.status >= 500 ? `服务暂不可用（HTTP ${response.status}）`
        : `请求失败（HTTP ${response.status}）`;
    throw new ApiError(payload?.error || fallback, response.status);
  }
  return payload ?? {};
}

/** Run an authenticated action; a 401 ends the session instead of leaving a dead workspace. */
async function guarded(action) {
  try {
    return await action();
  } catch (err) {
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
  $('signout-btn').hidden = true;
  const err = $('auth-error');
  err.textContent = errorMsg;
  err.hidden = !errorMsg;
}

function showWorkspaceView() {
  $('auth-view').hidden = true;
  $('workspace-view').hidden = false;
  $('signout-btn').hidden = false;
  $('auth-error').hidden = true;
}

function signOut(notice = '已退出登录，访问令牌已从页面内存清除', authError = '') {
  session.token = '';
  session.profile = null;
  session.issuedPending = false;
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
  btn.disabled = !est?.available;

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
  const frozenTag = frozen ? vLabel(frozen.seq, frozen.version) : null;
  const currentTag = profile.current !== null ? vLabel(profile.current_seq ?? current?.seq, profile.current) : null;

  $('kpi-frozen').textContent = frozenTag || '—';
  $('kpi-frozen').classList.toggle('muted', !frozen);
  $('kpi-frozen-hash').textContent = frozen ? shortHash(frozen.sha256) : '今日 00:00 未纳入参赛名单';
  $('kpi-frozen-hash').title = frozen?.sha256 || '';

  $('kpi-current').textContent = currentTag || '—';
  $('kpi-current').classList.toggle('muted', profile.current === null);
  $('kpi-current-hash').textContent = current ? shortHash(current.sha256) : '尚未提交通过验证的策略';
  $('kpi-current-hash').title = current?.sha256 || '';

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
  const data = await api('me');
  renderProfile(data);
  if (!silent) showWorkspaceView();
  return data;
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
      hasContent: session.pasteText.length > 0,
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
    hasContent: Boolean(session.selectedFile),
    hint: session.selectedHint,
  };
}

function syncSubmitControls() {
  const sub = activeSubmission();
  $('submit-strategy-btn').disabled = !sub.ready;
  $('submit-hint').textContent = sub.hint;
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
  session.pasteText = '';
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
  session.pasteText = rawText;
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
  const bytes = new Uint8Array(await file.arrayBuffer());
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
  const ok = await confirmDialog({
    title: `将 ${versionTag} 设为下次冻结版本？`,
    desc: '今日已冻结的参赛版本不受影响；更改会在下次北京时间 00:00 冻结时生效，之前可随时改回。',
    ok: '设为下次版本',
  });
  if (!ok) return;
  setBusy(button, true);
  try {
    await guarded(async () => {
      await api('restore', { method: 'POST', data: { version: versionId } });
      await refreshProfile({ silent: true });
      toast(`${versionTag} 已设为下次冻结版本`, 'success');
    });
  } catch (err) {
    toast(err.message, 'error');
  } finally {
    if (button.isConnected) setBusy(button, false);
  }
}

async function handleToggleMembership() {
  if (!session.profile) return;
  const nextActive = !session.profile.active;
  const ok = await confirmDialog(nextActive
    ? { title: '恢复参赛？', desc: '本组会从下次北京时间 00:00 冻结起重新参加评测。', ok: '恢复参赛' }
    : { title: '暂停参赛？', desc: '本组将不参加下次冻结及之后的评测，今日已冻结的场次照常进行。令牌和版本都会保留，可随时恢复。', ok: '暂停参赛', tone: 'warn' });
  if (!ok) return;
  const button = $('toggle-membership-btn');
  setBusy(button, true);
  try {
    await guarded(async () => {
      await api('membership', { method: 'POST', data: { active: nextActive } });
      await refreshProfile({ silent: true });
      toast(nextActive ? '已设置为下次冻结起恢复参赛' : '已设置为下次冻结起暂停参赛', 'success');
    });
  } catch (err) {
    toast(err.message, 'error');
  } finally {
    setBusy(button, false);
  }
}

async function handleRequestEstimate() {
  const est = session.profile?.estimate;
  if (!est?.available || session.profile?.current === null) return;
  const tag = vLabel(session.profile.current_seq, session.profile.current);
  const ok = await confirmDialog({
    title: `估算 ${tag} 今日大致排名？`,
    desc: `将使用当前生效版本 ${tag} 对照今日已公布场次在隔离沙箱中异步估测。每组每日仅限 1 次（不上公开榜、不暴露单场对手分），结果仅供参考。`,
    ok: '开始估算',
  });
  if (!ok) return;
  const button = $('run-estimate-btn');
  setBusy(button, true);
  try {
    await guarded(async () => {
      await api('estimate', { method: 'POST', data: {} });
      await refreshProfile({ silent: true });
      toast('已加入今日估榜队列，完成后自动更新', 'success');
    });
  } catch (err) {
    toast(err.message, 'error');
  } finally {
    if (button.isConnected) setBusy(button, false);
    if (session.profile) renderEstimate(session.profile);
  }
}

async function handleSubmitStrategy() {
  const sub = activeSubmission();
  if (!sub.ready || !sub.bytes) return;
  const payload = sub.bytes;
  const mode = sub.mode;
  let expectedSha = sub.sha256;
  const button = $('submit-strategy-btn');
  const feedback = $('submit-feedback');
  setBusy(button, true);
  button.textContent = '验证中…';
  $('submit-hint').textContent = '正在隔离沙箱中验证，通常需要几秒钟';
  feedback.hidden = true;

  try {
    if (!expectedSha && globalThis.crypto?.subtle) {
      expectedSha = await sha256Hex(payload).catch(() => null);
    }
    const result = await guarded(() => api('strategy', {
      method: 'POST',
      data: payload,
      contentType: 'application/octet-stream',
    }));
    if (!result) return;
    if (expectedSha && result.sha256 !== expectedSha) {
      throw new ApiError('服务端回执的 SHA-256 与本地内容不一致，请立即检查网络环境', 0);
    }
    const tag = vLabel(result.seq, result.id);
    feedback.className = 'callout callout-ok';
    feedback.replaceChildren(
      strokeIcon(ICON_CHECK),
      h('span', null,
        h('strong', { text: `验证通过，已入库为 ${tag}。` }),
        ` 摘要与本地一致（${shortHash(result.sha256)}），将在下次北京时间 00:00 冻结。`,
      ),
    );
    feedback.hidden = false;
    if (mode === 'paste') clearPastedCode();
    else clearSelectedFile();
    await guarded(() => refreshProfile({ silent: true }));
    toast(`${tag} 验证通过`, 'success');
  } catch (err) {
    feedback.className = 'callout callout-bad';
    feedback.replaceChildren(
      strokeIcon(ICON_X),
      h('span', null, h('strong', { text: '验证未通过：' }), err.message, h('br'), '原有版本保持不变。'),
    );
    feedback.hidden = false;
    if (session.profile) await refreshProfile({ silent: true }).catch(() => {});
  } finally {
    button.classList.remove('is-busy');
    button.textContent = '验证并提交';
    const current = activeSubmission();
    button.disabled = !current.ready;
    if (current.hasContent) {
      $('submit-hint').textContent = current.mode === 'paste'
        ? '修改后可直接再次提交'
        : '修改后可重新选择文件，或再次提交';
    } else {
      $('submit-hint').textContent = current.hint;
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
  const token = session.token;
  const button = $('team-name-save');
  setBusy(button, true);
  try {
    const saved = await guarded(() => api('name', { method: 'POST', data: { name } }));
    if (!saved || session.token !== token) return;
    renderProfile({ ...session.profile, name: saved.name });
    input.value = saved.name;
    toast('组名已保存，下次冻结后随榜单公开', 'success');
  } catch (err) {
    if (session.token === token) toast(err.message, 'error');
  } finally {
    setBusy(button, false);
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
    if (!raw) return;
    const button = $('login-submit');
    setBusy(button, true);
    $('auth-error').hidden = true;
    try {
      session.token = raw;
      await refreshProfile();
      $('token-input').value = '';
      toast(`已进入第 ${session.profile.group} 组控制台`, 'success');
    } catch (err) {
      session.token = '';
      showAuthView(err.status === 401 ? '令牌无效或已被撤销，请检查后重试。' : err.message);
    } finally {
      setBusy(button, false);
    }
  });

  $('panel-enroll').addEventListener('submit', async (e) => {
    e.preventDefault();
    const invite = $('invite-input').value.trim();
    if (!invite) return;
    const button = $('enroll-submit');
    setBusy(button, true);
    $('auth-error').hidden = true;
    try {
      const enrolled = await api('enroll', { method: 'POST', data: { invite }, auth: false });
      $('invite-input').value = '';
      session.token = enrolled.token;
      await refreshProfile();
      showIssuedTokenBanner(enrolled.token);
      toast(`第 ${enrolled.group} 组激活成功，请立即备份访问令牌`, 'success');
    } catch (err) {
      session.token = '';
      showAuthView(err.status === 401 ? '邀请码无效或已被使用。' : err.message);
    } finally {
      setBusy(button, false);
    }
  });

  $('toggle-issued-btn').addEventListener('click', () => {
    session.issuedVisible = !session.issuedVisible;
    $('issued-token-value').textContent = session.issuedVisible ? session.token : '•'.repeat(43);
    $('toggle-issued-btn').textContent = session.issuedVisible ? '隐藏' : '显示';
  });
  $('copy-issued-btn').addEventListener('click', async () => {
    if (session.token && await copyText(session.token, '已复制访问令牌，请妥善保存')) {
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
    if (session.issuedPending && !(await confirmDialog({
      title: '还没确认保存令牌',
      desc: '退出后令牌将从页面清除且无法再次显示。确定已经保存好了吗？',
      ok: '仍然退出',
      tone: 'warn',
    }))) return;
    signOut();
  });

  $('refresh-me-btn').addEventListener('click', async () => {
    const button = $('refresh-me-btn');
    setBusy(button, true);
    try {
      if (await guarded(() => refreshProfile({ silent: true }))) toast('已刷新本组状态');
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      setBusy(button, false);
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
    const button = $('confirm-delete-btn');
    setBusy(button, true);
    try {
      await guarded(() => api('delete', { method: 'POST', data: { confirm: true } }));
      deleteModal.close();
      session.issuedPending = false;
      signOut('删除请求已记录，访问令牌已立即撤销。');
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      setBusy(button, $('delete-confirm-input').value.trim() !== 'DELETE');
      button.classList.remove('is-busy');
    }
  });
}

/* ---------- Boot ---------- */
$('host-origin').textContent = new URL('.', window.location.href).href;
initTheme();
bindEvents();
updateClocks();
window.setInterval(updateClocks, 1000);
