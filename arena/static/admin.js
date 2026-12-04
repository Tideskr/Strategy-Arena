const $ = (id) => document.getElementById(id);

const runStatus = {
  frozen: '已冻结，等待评测',
  running: '评测中',
  ready: '评测完成',
  empty: '参赛组不足',
  expired: '已超过评测期限',
};
const beijingTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium',
});
const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 2 });
const baselines = (items) => Object.entries(items).map(([name, weight]) => `${name} × ${weight}`).join('、') || '无';
const fields = [
  ['轮数', (rules) => rules.rounds],
  ['随机种子数', (rules) => rules.seed_count],
  ['种子来源', (rules) => rules.fixed_seeds ? '固定种子' : '每日随机'],
  ['计分汇总', (rules) => rules.aggregation === 'sum' ? '种子总分相加' : '每组取最高种子得分'],
  ['对局顺序', (rules) => rules.schedule === 'shuffle' ? '每轮随机' : '按组号排序'],
  ['历史更新', (rules) => rules.history === 'immediate' ? '每场结束后更新' : '每轮结束后更新'],
  ['历史遮蔽', (rules) => `${percent.format(rules.mask)} · ${rules.sampling === 'match' ? '按场固定' : '按调用重采'}`],
  ['基准策略及权重', (rules) => baselines(rules.baselines)],
];
let overview;
let issued = [];
let busy = false;

function tableRow(...values) {
  const row = document.createElement('tr');
  for (const value of values) {
    const cell = row.insertCell();
    if (value instanceof HTMLElement) cell.append(value);
    else cell.textContent = value;
  }
  return row;
}

function emptyRow(message, columns) {
  const row = tableRow(message);
  row.cells[0].colSpan = columns;
  return row;
}

async function api(path, body) {
  const options = { credentials: 'same-origin', redirect: 'error' };
  if (body !== undefined) {
    Object.assign(options, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  }
  const response = await fetch(`./api/${path}`, options).catch(() => {
    throw new Error('无法读取后台数据，请刷新页面。');
  });
  if (response.status === 401) throw new Error('登录已失效，请刷新页面重新登录。');
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `请求失败（${response.status}）`);
  return data;
}

function renderTeams() {
  const query = $('team-query').value.trim().toLowerCase();
  const rows = overview.teams.filter((team) => String(team.team).includes(query) || team.name?.toLowerCase().includes(query));
  const out = rows.map((team) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn btn-secondary btn-xs';
    button.textContent = '补发';
    button.setAttribute('aria-label', `为第 ${team.team} 组重新签发`);
    button.addEventListener('click', () => {
      if (busy) return;
      if (window.confirm(`为第 ${team.team} 组重新签发？未使用的旧邀请码会立即作废。已有令牌在新邀请码激活时作废。`)) {
        issue(team.team, true);
      }
    });
    const status = team.activated ? (team.active ? '已参赛' : '已暂停') : '待激活';
    const row = tableRow(team.team, team.name || '—', status, team.pending_invite ? '有' : '—',
      team.version === null ? '—' : `v${team.version}`, button);
    row.cells[5].classList.add('col-action');
    return row;
  });
  $('teams-body').replaceChildren(...(out.length ? out : [emptyRow('找不到小组。', 6)]));
  $('teams-total').textContent = `已占用 ${overview.teams.length} 组 · 总容量 ${overview.capacity} 组 · 剩余 ${overview.remaining} 组`;
  $('batch-count').max = overview.remaining;
}

function renderOverview() {
  renderTeams();
  const rows = overview.runs.map((run) => tableRow(
    run.day, runStatus[run.status],
    run.status === 'empty' || run.status === 'expired' ? '—' : `${run.finished} / ${run.seed_count}`,
    run.published ? (run.status === 'ready' ? '榜单已发布' : '状态已发布') : '待发布',
  ));
  const today = overview.runs.find((run) => run.day === overview.today);
  $('today-run').textContent = `北京时间 ${overview.today} · ${today ? runStatus[today.status] : '等待冻结'}`;
  $('runs-body').replaceChildren(...(rows.length ? rows : [emptyRow('暂无评测记录。', 4)]));
  $('next-freeze').textContent = `下次冻结为北京时间 ${overview.next_day} 00:00`;
  $('rules-body').replaceChildren(...fields.map(([label, format]) => (
    tableRow(label, format(overview.rules), format(overview.next_rules))
  )));
  const audit = overview.audit.map((entry) => (
    tableRow(beijingTime.format(entry.at / 1000), entry.actor, entry.team, entry.action === 'issue' ? '签发' : '重新签发')
  ));
  $('audit-body').replaceChildren(...(audit.length ? audit : [emptyRow('暂无签发记录。', 4)]));
  $('admin-content').hidden = false;
}

async function refresh() {
  overview = await api('overview');
  renderOverview();
  $('admin-status').textContent = `更新于北京时间 ${beijingTime.format(new Date())}`;
}

async function run(action) {
  if (busy) return;
  busy = true;
  $('refresh-admin').disabled = $('issue-invite').disabled = $('issue-batch').disabled = true;
  $('admin-error').hidden = true;
  try {
    await action();
  } catch (error) {
    $('admin-error').textContent = error.message;
    $('admin-error').hidden = false;
    if (!overview) $('admin-status').textContent = '数据加载失败';
  } finally {
    busy = false;
    $('refresh-admin').disabled = false;
    $('issue-invite').disabled = $('issue-batch').disabled = overview?.remaining === 0;
  }
}

function invitation({ group, invite }) {
  const consoleUrl = new URL('/submit', window.location.origin);
  return `Strategy Arena 第 ${group} 组\n控制台 ${consoleUrl}\n一次性邀请码 ${invite}`;
}

async function copyInvitations(button, list) {
  try {
    await navigator.clipboard.writeText(list.map(invitation).join('\n\n'));
    button.textContent = '已复制';
  } catch {
    button.textContent = '复制失败';
  }
}

function showInvites(list) {
  issued = list;
  const multiple = issued.length > 1;
  $('issued-heading').textContent = multiple
    ? `已签发 ${issued.length} 个一次性邀请码`
    : `第 ${issued[0].group} 组的一次性邀请码`;
  const rows = issued.map((entry) => {
    const row = document.createElement('li');
    const team = document.createElement('span');
    team.textContent = `第 ${entry.group} 组`;
    const code = document.createElement('code');
    code.className = 'mono';
    code.textContent = entry.invite;
    const button = document.createElement('button');
    button.className = 'btn btn-secondary btn-sm';
    button.type = 'button';
    button.textContent = multiple ? '复制本组' : '复制发给小组的信息';
    button.setAttribute('aria-label', `复制第 ${entry.group} 组邀请`);
    button.addEventListener('click', () => copyInvitations(button, [entry]));
    row.append(team, code, button);
    return row;
  });
  $('issued-codes').replaceChildren(...rows);
  $('issued-invite').hidden = false;
  $('copy-invite').hidden = !multiple;
  $('copy-invite').textContent = '复制全部邀请';
  $('issued-invite').scrollIntoView({ block: 'nearest' });
}

function issue(group, reissue) {
  run(async () => {
    showInvites([await api('invite', { group, reissue })]);
    if (!reissue) $('invite-form').reset();
    await refresh();
  });
}

$('invite-form').addEventListener('submit', (event) => {
  event.preventDefault();
  issue($('issue-group').valueAsNumber, false);
});
$('invite-batch-form').addEventListener('submit', (event) => {
  event.preventDefault();
  const first = $('batch-first').valueAsNumber;
  const count = $('batch-count').valueAsNumber;
  run(async () => {
    const result = await api('invite-batch', { first, count });
    showInvites(result.invites);
    $('invite-batch-form').reset();
    await refresh();
  });
});
$('team-query').addEventListener('input', renderTeams);
$('refresh-admin').addEventListener('click', () => run(refresh));
$('hide-invite').addEventListener('click', () => {
  issued = [];
  $('issued-codes').replaceChildren();
  $('issued-invite').hidden = true;
});
$('copy-invite').addEventListener('click', () => copyInvitations($('copy-invite'), issued));
run(refresh);
