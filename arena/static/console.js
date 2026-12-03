/**
 * Strategy Arena · Trusted Team Console
 * Security guarantees:
 *  - Token is stored strictly in page memory (never cookies/localStorage/sessionStorage).
 *  - Every API request uses credentials:'omit' and redirect:'error'.
 *  - Programmatic DOM rendering without innerHTML.
 */

const MAX_BYTES = 32_768;
const OFFSET_MS = 8 * 3600_000;
const DAY_MS = 86_400_000;

const $ = (id) => document.getElementById(id);

const clockFormatter = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
});

// In-memory session state only — intentionally cleared on page refresh or sign-out.
const session = {
  token: '',
  profile: null,
  selectedFile: null,
  selectedBytes: null,
  selectedSha256: null,
  selectedUtf8Ok: false,
  issuedTokenVisible: true,
};

/* ---------- Theme (In-Memory Only, Zero Web Storage) ---------- */
function initTheme() {
  $('theme-toggle').addEventListener('click', () => {
    const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
    const current = document.documentElement.dataset.theme || (prefersDark ? 'dark' : 'light');
    document.documentElement.dataset.theme = current === 'dark' ? 'light' : 'dark';
  });
}

/* ---------- Toast Feedback ---------- */
function showToast(message, kind = 'info') {
  const region = $('toast-region');
  const toast = document.createElement('div');
  toast.className = `toast toast-${kind}`;
  toast.textContent = message;
  region.append(toast);
  window.setTimeout(() => toast.remove(), 3500);
}

async function copyText(text, successMsg) {
  try {
    await navigator.clipboard.writeText(text);
    showToast(successMsg, 'success');
  } catch {
    showToast('复制失败，请手动选中复制', 'error');
  }
}

/* ---------- Beijing Time & Freeze Countdown ---------- */
function formatDuration(ms) {
  const totalSec = Math.max(0, Math.ceil(ms / 1000));
  const h = Math.floor(totalSec / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  return [h, m, s].map((v) => String(v).padStart(2, '0')).join(':');
}

function updateClocks() {
  const now = Date.now();
  const bjMidnight = Math.floor((now + OFFSET_MS) / DAY_MS) * DAY_MS - OFFSET_MS;
  const nextFreeze = bjMidnight + DAY_MS;
  const nowStr = clockFormatter.format(now);

  $('freeze-countdown').textContent = formatDuration(nextFreeze - now);
  $('auth-beijing-clock').textContent = nowStr;
  $('ws-beijing-clock').textContent = nowStr;
}

/* ---------- API Client ---------- */
async function api(path, { method = 'GET', data, contentType = 'application/json', auth = true } = {}) {
  const headers = {};
  if (auth) {
    if (!session.token) {
      throw new Error('请先输入小组访问令牌');
    }
    headers.Authorization = `Bearer ${session.token}`;
  }
  if (method === 'POST') {
    headers['Content-Type'] = contentType;
  }

  let body;
  if (data !== undefined) {
    body = contentType === 'application/json' ? JSON.stringify(data) : data;
  }

  let response;
  try {
    response = await fetch(`./api/${path}`, {
      method,
      headers,
      credentials: 'omit',
      redirect: 'error',
      body,
    });
  } catch {
    throw new Error('无法连接到托管服务器，请检查网络或确认服务已启动');
  }

  let payload = {};
  try {
    payload = await response.json();
  } catch {
    // Fallback if non-JSON error body returned by reverse proxy.
  }

  if (!response.ok) {
    throw new Error(payload.error || `请求失败（HTTP ${response.status}）`);
  }
  return payload;
}

/* ---------- View Transitions ---------- */
function showAuthView(errorMsg = '') {
  $('auth-hero').hidden = false;
  $('ws-hero').hidden = true;
  $('auth-view').hidden = false;
  $('workspace-view').hidden = true;
  $('signout-btn').hidden = true;
  const errEl = $('auth-error');
  if (errorMsg) {
    errEl.textContent = errorMsg;
    errEl.hidden = false;
  } else {
    errEl.hidden = true;
  }
}

function showWorkspaceView() {
  $('auth-hero').hidden = true;
  $('ws-hero').hidden = false;
  $('auth-view').hidden = true;
  $('workspace-view').hidden = false;
  $('signout-btn').hidden = false;
  $('auth-error').hidden = true;
}

function signOut(notice = '已退出登录，访问令牌已从页面内存清除') {
  session.token = '';
  session.profile = null;
  clearSelectedFile();
  $('token-input').value = '';
  $('invite-input').value = '';
  $('team-name-input').value = '';
  $('new-token-banner').hidden = true;
  $('issued-token-value').textContent = '';
  $('versions-body').replaceChildren();
  $('events-list').replaceChildren();
  $('submit-feedback').hidden = true;
  showAuthView();
  if (notice) showToast(notice, 'info');
}

/* ---------- Render Workspace Profile ---------- */
function shortHash(hex) {
  if (!hex || hex.length < 16) return hex || '—';
  return `${hex.slice(0, 12)}…${hex.slice(-8)}`;
}

function renderProfile(profile) {
  if (profile.group !== session.profile?.group || profile.name !== session.profile?.name) {
    $('team-name-input').value = profile.name ?? '';
  }
  session.profile = profile;

  const groupLabel = `第 ${profile.group} 组`;
  $('team-heading').textContent = profile.name ? `${profile.name} · ${groupLabel}` : groupLabel;

  const badge = $('membership-badge');
  badge.className = `status-badge ${profile.active ? 'status-active' : 'status-inactive'}`;
  $('membership-badge-text').textContent = profile.active ? '已参赛' : '未参赛（已暂停）';
  $('toggle-membership-btn').textContent = profile.active ? '下次冻结起退出' : '下次冻结起恢复参赛';

  const currentVersion = profile.versions.find((v) => v.id === profile.current) || null;
  $('kpi-current').textContent = profile.current !== null ? `v${profile.current}` : '暂无';
  $('kpi-current-hash').textContent = currentVersion
    ? `SHA-256: ${shortHash(currentVersion.sha256)}`
    : '请提交通过验证的策略文件';

  const frozen = profile.frozen;
  $('kpi-frozen').textContent = frozen ? `v${frozen.version}` : '未冻结';
  $('kpi-frozen-hash').textContent = frozen
    ? `SHA-256: ${shortHash(frozen.sha256)}`
    : '今日 00:00 未纳入参赛名单';

  // Sync status badge between current & frozen
  const syncBadge = $('schedule-sync-badge');
  if (profile.current !== null && frozen) {
    syncBadge.hidden = false;
    if (profile.current === frozen.version) {
      syncBadge.textContent = '今日冻结与当前版本一致';
      syncBadge.className = 'inline-tag tag-accent';
    } else {
      syncBadge.textContent = `新版 v${profile.current} 已排期，次日 00:00 冻结`;
      syncBadge.className = 'inline-tag tag-accent';
    }
  } else if (profile.current !== null && !frozen) {
    syncBadge.hidden = false;
    syncBadge.textContent = profile.active
      ? `v${profile.current} 将于下次 00:00 首次冻结`
      : '当前已暂停参赛，不会参与下次冻结';
    syncBadge.className = profile.active ? 'inline-tag tag-accent' : 'inline-tag tag-warn';
  } else {
    syncBadge.hidden = true;
  }

  // Errors breakdown
  const errs = profile.errors || {};
  const timeoutCount = errs.timeout || 0;
  const exceptionCount = errs.exception || 0;
  const invalidCount = errs.invalid || 0;
  const otherEntries = Object.entries(errs).filter(
    ([k]) => !['timeout', 'exception', 'invalid'].includes(k),
  );
  const totalErrors = Object.values(errs).reduce((acc, n) => acc + n, 0);

  const errTotalEl = $('kpi-errors-total');
  errTotalEl.textContent = `${totalErrors} 次`;
  errTotalEl.className = totalErrors > 0 ? 'telemetry-value num has-error' : 'telemetry-value num';
  $('kpi-errors-detail').textContent = totalErrors > 0
    ? '已公布今日错误统计，请查看下方分类'
    : '暂无错误（今日统计于 08:00 后公布）';

  const setErrValue = (id, count) => {
    const node = $(id);
    node.textContent = String(count);
    node.className = count > 0 ? 'num has-error' : 'num';
  };
  setErrValue('err-timeout', timeoutCount);
  setErrValue('err-exception', exceptionCount);
  setErrValue('err-invalid', invalidCount);

  const otherNote = $('err-other-note');
  if (otherEntries.length) {
    otherNote.hidden = false;
    otherNote.textContent = '其他错误：' + otherEntries.map(([k, v]) => `${k} ${v}`).join('，');
  } else {
    otherNote.hidden = true;
  }

  // Version history table
  $('versions-count').textContent = `${profile.versions.length} 个留存版本`;
  const hasVersions = profile.versions.length > 0;
  $('versions-table-wrap').hidden = !hasVersions;
  $('versions-empty').hidden = hasVersions;

  const tbody = $('versions-body');
  const vFrag = document.createDocumentFragment();
  for (const v of profile.versions) {
    const tr = document.createElement('tr');
    const isCurrent = v.id === profile.current;
    const isFrozen = frozen && v.id === frozen.version;
    if (isCurrent) tr.classList.add('row-current');

    const tdId = document.createElement('td');
    tdId.className = 'num version-id';
    tdId.textContent = `v${v.id}`;
    tr.append(tdId);

    const tdStatus = document.createElement('td');
    const badges = document.createElement('div');
    badges.className = 'badge-group';
    if (isCurrent) {
      const b = document.createElement('span');
      b.className = 'inline-tag tag-accent';
      b.textContent = '当前生效';
      badges.append(b);
    }
    if (isFrozen) {
      const b = document.createElement('span');
      b.className = 'inline-tag tag-frozen';
      b.textContent = '今日冻结';
      badges.append(b);
    }
    if (!isCurrent && !isFrozen) {
      const b = document.createElement('span');
      b.className = 'inline-tag';
      b.textContent = '历史留存';
      badges.append(b);
    }
    tdStatus.append(badges);
    tr.append(tdStatus);

    const tdHash = document.createElement('td');
    const hashWrap = document.createElement('div');
    hashWrap.className = 'hash-cell';
    const code = document.createElement('code');
    code.className = 'mono';
    code.textContent = shortHash(v.sha256);
    code.title = v.sha256;
    const copyBtn = document.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'btn btn-ghost btn-xs';
    copyBtn.textContent = '复制';
    copyBtn.addEventListener('click', () => copyText(v.sha256, `已复制 v${v.id} 的 SHA-256`));
    hashWrap.append(code, copyBtn);
    tdHash.append(hashWrap);
    tr.append(tdHash);

    const tdTime = document.createElement('td');
    tdTime.className = 'num is-num time-cell';
    tdTime.textContent = clockFormatter.format(v.created / 1000);
    tr.append(tdTime);

    const tdAction = document.createElement('td');
    tdAction.className = 'col-action';
    const restoreBtn = document.createElement('button');
    restoreBtn.type = 'button';
    restoreBtn.className = 'btn btn-secondary btn-xs';
    restoreBtn.textContent = isCurrent ? '当前版本' : '恢复生效';
    restoreBtn.disabled = isCurrent;
    restoreBtn.addEventListener('click', () => handleRestoreVersion(v.id, restoreBtn));
    tdAction.append(restoreBtn);
    tr.append(tdAction);

    vFrag.append(tr);
  }
  tbody.replaceChildren(vFrag);

  // Recent events list
  const hasEvents = profile.events.length > 0;
  $('events-list').hidden = !hasEvents;
  $('events-empty').hidden = hasEvents;

  const eFrag = document.createDocumentFragment();
  for (const ev of profile.events) {
    const li = document.createElement('li');
    li.className = 'event-item';

    const left = document.createElement('div');
    left.className = 'event-left';

    const ok = ev.status === 'validated';
    const dot = document.createElement('span');
    dot.className = ok ? 'event-dot event-dot-ok' : 'event-dot event-dot-reject';
    dot.setAttribute('aria-hidden', 'true');

    const statusSpan = document.createElement('span');
    statusSpan.className = ok ? 'event-ok' : 'event-reject';
    statusSpan.textContent = ok ? '验证通过（已生效）' : '验证未通过（保留旧版）';

    left.append(dot, statusSpan);

    const timeSpan = document.createElement('span');
    timeSpan.className = 'event-time num';
    timeSpan.textContent = clockFormatter.format(ev.at / 1000);

    li.append(left, timeSpan);
    eFrag.append(li);
  }
  $('events-list').replaceChildren(eFrag);
}

async function refreshProfile({ silent = false } = {}) {
  const data = await api('me');
  renderProfile(data);
  if (!silent) showWorkspaceView();
  return data;
}

/* ---------- File Selection & Client Pre-check ---------- */
function clearSelectedFile() {
  session.selectedFile = null;
  session.selectedBytes = null;
  session.selectedSha256 = null;
  session.selectedUtf8Ok = false;
  $('file-input').value = '';
  $('file-preview-box').hidden = true;
  $('code-preview-details').open = false;
  $('code-preview-text').textContent = '';
  $('submit-strategy-btn').disabled = true;
  $('submit-hint').textContent = '请先选择合规的 .py 文件';
}

async function inspectSelectedFile(file) {
  if (!file) {
    clearSelectedFile();
    return;
  }

  session.selectedFile = file;
  session.selectedBytes = null;
  session.selectedSha256 = null;
  session.selectedUtf8Ok = false;
  $('submit-feedback').hidden = true;

  const size = file.size;
  const sizeOk = size > 0 && size <= MAX_BYTES;

  $('file-preview-box').hidden = false;
  $('file-name').textContent = file.name;
  $('file-size-text').textContent = `${size.toLocaleString('zh-CN')} / ${MAX_BYTES.toLocaleString('zh-CN')} B`;

  const ratio = Math.min(1, size / MAX_BYTES);
  const fill = $('size-meter-fill');
  fill.setAttribute('width', String(Math.max(size > 0 ? 4 : 0, Math.round(ratio * 300))));
  fill.classList.toggle('is-over', !sizeOk);

  const utf8El = $('check-utf8');
  const shaEl = $('check-sha256');
  shaEl.textContent = '计算中…';

  const buffer = await file.arrayBuffer();
  const bytes = new Uint8Array(buffer);
  session.selectedBytes = bytes;

  let decoded = '';
  try {
    decoded = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
    session.selectedUtf8Ok = true;
    utf8El.textContent = '✓ 合法 UTF-8';
    utf8El.className = 'num check-ok';
    $('code-preview-text').textContent = decoded.slice(0, 12_000) + (decoded.length > 12_000 ? '\n…（仅预览前 12,000 字符）' : '');
  } catch {
    session.selectedUtf8Ok = false;
    utf8El.textContent = '✕ 非法 UTF-8 编码';
    utf8El.className = 'num check-bad';
    $('code-preview-text').textContent = '无法按 UTF-8 解码该文件内容。';
  }

  if (globalThis.crypto?.subtle) {
    try {
      const digestBuf = await crypto.subtle.digest('SHA-256', bytes);
      const hex = Array.from(new Uint8Array(digestBuf), (b) => b.toString(16).padStart(2, '0')).join('');
      session.selectedSha256 = hex;
      shaEl.textContent = shortHash(hex);
      shaEl.title = hex;
    } catch {
      shaEl.textContent = '当前环境不可用';
    }
  } else {
    shaEl.textContent = '仅在安全上下文可用';
  }

  const canSubmit = sizeOk && session.selectedUtf8Ok;
  $('submit-strategy-btn').disabled = !canSubmit;
  if (!size) {
    $('submit-hint').textContent = '文件为空，无法提交';
  } else if (size > MAX_BYTES) {
    $('submit-hint').textContent = `超出 32 KiB 体积上限（当前 ${size.toLocaleString('zh-CN')} B）`;
  } else if (!session.selectedUtf8Ok) {
    $('submit-hint').textContent = '请确保文件以 UTF-8 编码保存';
  } else {
    $('submit-hint').textContent = '本地预检通过，可提交至隔离沙箱验证';
  }
}

/* ---------- Action Handlers ---------- */
async function handleRestoreVersion(versionId, btn) {
  btn.disabled = true;
  try {
    await api('restore', { method: 'POST', data: { version: versionId } });
    await refreshProfile({ silent: true });
    showToast(`已将 v${versionId} 设为当前生效版本（下次冻结生效）`, 'success');
  } catch (err) {
    showToast(err.message, 'error');
    btn.disabled = false;
  }
}

async function handleToggleMembership() {
  if (!session.profile) return;
  const btn = $('toggle-membership-btn');
  const nextActive = !session.profile.active;
  btn.disabled = true;
  try {
    await api('membership', { method: 'POST', data: { active: nextActive } });
    await refreshProfile({ silent: true });
    showToast(nextActive ? '已设置为下次冻结起恢复参赛' : '已设置为下次冻结起退出参赛', 'success');
  } catch (err) {
    showToast(err.message, 'error');
  } finally {
    btn.disabled = false;
  }
}

async function handleSubmitStrategy() {
  if (!session.selectedFile || !session.selectedBytes) return;
  const btn = $('submit-strategy-btn');
  const feedback = $('submit-feedback');
  btn.disabled = true;
  $('submit-hint').textContent = '正在沙箱中验证策略，请稍候…';
  feedback.hidden = true;

  try {
    const result = await api('strategy', {
      method: 'POST',
      data: session.selectedBytes,
      contentType: 'application/octet-stream',
    });

    const digestMatched = !session.selectedSha256 || result.sha256 === session.selectedSha256;
    if (!digestMatched) {
      throw new Error('服务端回执的 SHA-256 与本地文件摘要不一致，请立即检查网络环境');
    }

    feedback.hidden = false;
    feedback.className = 'inline-alert inline-alert-success';
    feedback.textContent = `✓ 验证通过并入库为 v${result.id}（SHA-256: ${shortHash(result.sha256)}，摘要核对一致）。将于下次北京时间 00:00 冻结生效。`;

    clearSelectedFile();
    await refreshProfile({ silent: true });
    showToast(`策略 v${result.id} 验证通过并已设为生效版本`, 'success');
  } catch (err) {
    feedback.hidden = false;
    feedback.className = 'inline-alert inline-alert-error';
    feedback.textContent = `✕ 验证未通过：${err.message}（原有生效版本保持不变）`;
    showToast(err.message, 'error');
    // Refresh recent events so the rejected attempt appears immediately.
    await refreshProfile({ silent: true }).catch(() => {});
  } finally {
    if (session.selectedFile) {
      btn.disabled = false;
      $('submit-hint').textContent = '请修正问题后重新选择或再次提交';
    }
  }
}

/* ---------- Auth Tab & Modal Wiring ---------- */
function setAuthTab(mode) {
  const isLogin = mode === 'login';
  $('tab-login').classList.toggle('is-active', isLogin);
  $('tab-login').setAttribute('aria-selected', String(isLogin));
  $('tab-enroll').classList.toggle('is-active', !isLogin);
  $('tab-enroll').setAttribute('aria-selected', String(!isLogin));
  $('panel-login').hidden = !isLogin;
  $('panel-enroll').hidden = isLogin;
  $('auth-error').hidden = true;
}

function showIssuedTokenBanner(token) {
  session.issuedTokenVisible = true;
  $('issued-token-value').textContent = token;
  $('toggle-issued-btn').textContent = '隐藏';
  $('new-token-banner').hidden = false;
}

function bindEvents() {
  // Auth tabs
  $('tab-login').addEventListener('click', () => setAuthTab('login'));
  $('tab-enroll').addEventListener('click', () => setAuthTab('enroll'));

  $('toggle-token-vis').addEventListener('click', () => {
    const input = $('token-input');
    const showing = input.type === 'text';
    input.type = showing ? 'password' : 'text';
    $('toggle-token-vis').textContent = showing ? '显示' : '隐藏';
  });

  $('toggle-invite-vis').addEventListener('click', () => {
    const input = $('invite-input');
    const showing = input.type === 'text';
    input.type = showing ? 'password' : 'text';
    $('toggle-invite-vis').textContent = showing ? '显示' : '隐藏';
  });

  // Login submit
  $('panel-login').addEventListener('submit', async (e) => {
    e.preventDefault();
    const raw = $('token-input').value.trim();
    if (!raw) return;
    const btn = $('login-submit');
    btn.disabled = true;
    $('auth-error').hidden = true;
    try {
      session.token = raw;
      await refreshProfile();
      $('token-input').value = '';
      showToast(`已进入第 ${session.profile.group} 组控制台`, 'success');
    } catch (err) {
      session.token = '';
      showAuthView(err.message);
    } finally {
      btn.disabled = false;
    }
  });

  // Enroll submit
  $('panel-enroll').addEventListener('submit', async (e) => {
    e.preventDefault();
    const invite = $('invite-input').value.trim();
    if (!invite) return;
    const btn = $('enroll-submit');
    btn.disabled = true;
    $('auth-error').hidden = true;
    try {
      const enrolled = await api('enroll', {
        method: 'POST',
        data: { invite },
        auth: false,
      });
      $('invite-input').value = '';
      session.token = enrolled.token;
      await refreshProfile();
      showIssuedTokenBanner(enrolled.token);
      showToast(`第 ${enrolled.group} 组激活成功，请务必备份访问令牌`, 'success');
    } catch (err) {
      session.token = '';
      showAuthView(err.message);
    } finally {
      btn.disabled = false;
    }
  });

  // Issued token banner controls
  $('toggle-issued-btn').addEventListener('click', () => {
    session.issuedTokenVisible = !session.issuedTokenVisible;
    $('issued-token-value').textContent = session.issuedTokenVisible
      ? session.token
      : '•••••••••••••••••••••••••••••••••••••••••••';
    $('toggle-issued-btn').textContent = session.issuedTokenVisible ? '隐藏' : '显示';
  });

  $('copy-issued-btn').addEventListener('click', () => {
    if (session.token) copyText(session.token, '已复制小组访问令牌，请妥善保存');
  });

  $('dismiss-issued-btn').addEventListener('click', () => {
    $('new-token-banner').hidden = true;
    $('issued-token-value').textContent = '';
  });

  // Header & Workspace actions
  $('signout-btn').addEventListener('click', () => signOut());

  $('team-name-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const input = $('team-name-input');
    const name = input.value.replace(/^ +| +$/g, '');
    if (name.length > 12 || /[^A-Za-z0-9\u3400-\u4dbf\u4e00-\u9fff ·_-]/u.test(name)
        || !/[A-Za-z0-9\u3400-\u4dbf\u4e00-\u9fff]/u.test(name)) {
      showToast('请输入 1–12 个字符，包含汉字、英文字母或数字', 'error');
      input.focus();
      return;
    }
    const token = session.token;
    const button = $('team-name-save');
    button.disabled = true;
    try {
      const saved = await api('name', { method: 'POST', data: { name } });
      if (session.token !== token) return;
      renderProfile({ ...session.profile, name: saved.name });
      input.value = saved.name;
      showToast('组名已保存，下次冻结后随新榜单公开', 'success');
    } catch (err) {
      if (session.token === token) showToast(err.message, 'error');
    } finally {
      button.disabled = false;
    }
  });

  $('refresh-me-btn').addEventListener('click', async () => {
    const btn = $('refresh-me-btn');
    btn.disabled = true;
    try {
      await refreshProfile({ silent: true });
      showToast('已刷新本组最新状态', 'info');
    } catch (err) {
      showToast(err.message, 'error');
    } finally {
      btn.disabled = false;
    }
  });

  $('toggle-membership-btn').addEventListener('click', handleToggleMembership);

  // Dropzone & File Input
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

  dropzone.addEventListener('dragleave', () => {
    dropzone.classList.remove('is-dragover');
  });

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

  $('clear-file-btn').addEventListener('click', clearSelectedFile);
  $('submit-strategy-btn').addEventListener('click', handleSubmitStrategy);

  // Delete confirmation modal
  const openDeleteModal = () => {
    $('delete-confirm-input').value = '';
    $('confirm-delete-btn').disabled = true;
    $('delete-modal').hidden = false;
    $('delete-confirm-input').focus();
  };

  const closeDeleteModal = () => {
    $('delete-modal').hidden = true;
    $('delete-confirm-input').value = '';
  };

  $('open-delete-modal-btn').addEventListener('click', openDeleteModal);
  $('cancel-delete-btn').addEventListener('click', closeDeleteModal);
  $('delete-modal').addEventListener('click', (e) => {
    if (e.target === $('delete-modal')) closeDeleteModal();
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !$('delete-modal').hidden) {
      closeDeleteModal();
    }
  });

  $('delete-confirm-input').addEventListener('input', (e) => {
    $('confirm-delete-btn').disabled = e.target.value.trim() !== 'DELETE';
  });

  $('confirm-delete-btn').addEventListener('click', async () => {
    const btn = $('confirm-delete-btn');
    btn.disabled = true;
    try {
      await api('delete', { method: 'POST', data: { confirm: true } });
      closeDeleteModal();
      signOut('删除请求已记录，访问令牌已立即撤销。');
    } catch (err) {
      showToast(err.message, 'error');
      btn.disabled = false;
    }
  });
}

/* ---------- Boot ---------- */
$('host-origin').textContent = new URL('.', window.location.href).href;
initTheme();
bindEvents();
updateClocks();
window.setInterval(updateClocks, 1000);
