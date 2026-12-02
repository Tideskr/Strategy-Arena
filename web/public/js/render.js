/**
 * Pure DOM rendering helpers for Strategy Arena public leaderboard.
 * Uses clean programmatic DOM construction without innerHTML.
 */

const SVG_NS = 'http://www.w3.org/2000/svg';

export const STATUS_META = {
  running: {
    label: '待评测 / 评测中',
    badgeClass: 'status-running',
    title: '今日联赛正在评测中',
    desc: '策略已于北京时间 00:00 冻结，正在独立隔离沙箱中逐种子运行。北京时间 08:00 前不提前披露任何成绩或种子。',
  },
  waiting: {
    label: '等待 08:00 公布',
    badgeClass: 'status-waiting',
    title: '评测已完成，等待 08:00 统一解禁',
    desc: '所有随机种子已核算完毕，按照公开协议将在北京时间 08:00 整自动解禁并展示签名总榜。',
  },
  published: {
    label: '已公布',
    badgeClass: 'status-published',
    title: '总榜已公布',
    desc: '',
  },
  delayed: {
    label: '已延迟',
    badgeClass: 'status-delayed',
    title: '本日总榜公布已延迟',
    desc: '超过北京时间 08:00 仍未收到完整的全部种子签名结果。系统会在后台自动恢复或重试，绝不公布残缺榜单。',
  },
  empty: {
    label: '参赛组不足',
    badgeClass: 'status-empty',
    title: '本日参赛小组不足，未产生对局',
    desc: '当日冻结时有效参赛方少于两方，因此未运行循环赛。请各组于下次 00:00 冻结前完成激活并提交有效策略。',
  },
  expired: {
    label: '本日未完成',
    badgeClass: 'status-expired',
    title: '本日评测已超过重试窗口',
    desc: '该日期的评测在最长重试窗口内未能全部完成，已停止重试且不会发布缺种子的排行榜。',
  },
};

const BASELINE_NAMES = {
  allc: '始终合作 (AllC)',
  alld: '始终背叛 (AllD)',
  tft: '以牙还牙 (TFT)',
  grim: '冷酷触发 (Grim)',
  random: '随机策略 (Random)',
};

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function svgEl(tag, attrs = {}) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    node.setAttribute(k, String(v));
  }
  return node;
}

function formatSignedInt(n) {
  if (n > 0) return '+' + n.toLocaleString('zh-CN');
  if (n < 0) return n.toLocaleString('zh-CN');
  return '0';
}

function formatSignedFloat(n) {
  const fixed = n.toFixed(2);
  return n > 0 ? '+' + fixed : fixed;
}

function scoreToneClass(n) {
  return n < 0 ? 'num-neg' : '';
}

function createDeltaNode(delta) {
  if (delta === null || delta === undefined) {
    return el('span', 'delta-indicator delta-new', 'NEW');
  }
  if (delta > 0) {
    const span = el('span', 'delta-indicator delta-up');
    const svg = svgEl('svg', { viewBox: '0 0 10 10', width: 9, height: 9, 'aria-hidden': 'true' });
    svg.append(svgEl('path', { d: 'M5 1.8L8.8 7.8H1.2L5 1.8Z', fill: 'currentColor' }));
    span.append(svg, el('span', 'num', String(delta)));
    return span;
  }
  if (delta < 0) {
    const span = el('span', 'delta-indicator delta-down');
    const svg = svgEl('svg', { viewBox: '0 0 10 10', width: 9, height: 9, 'aria-hidden': 'true' });
    svg.append(svgEl('path', { d: 'M5 8.2L1.2 2.2H8.8L5 8.2Z', fill: 'currentColor' }));
    span.append(svg, el('span', 'num', String(Math.abs(delta))));
    return span;
  }
  return el('span', 'delta-indicator delta-flat', '—');
}

/**
 * Diverging zero-axis distribution bar:
 * Positive values extend right from zero; negative values extend left from zero.
 */
function createScoreBarSvg(score, minScore, maxScore, rank) {
  const width = 132;
  const height = 14;
  const svg = svgEl('svg', {
    class: 'score-bar-svg',
    viewBox: `0 0 ${width} ${height}`,
    'aria-hidden': 'true',
  });

  const negBound = Math.min(0, minScore);
  const posBound = Math.max(0, maxScore);
  const span = posBound - negBound || 1;
  const zeroX = Math.round(((0 - negBound) / span) * width);

  // Subtle baseline track
  svg.append(svgEl('rect', {
    class: 'score-bar-track',
    x: 0,
    y: 5,
    width,
    height: 4,
    rx: 2,
  }));

  if (score > 0) {
    const barW = Math.max(3, Math.round((score / span) * width));
    svg.append(svgEl('rect', {
      class: rank === 1 ? 'score-bar-fill-lead' : 'score-bar-fill-pos',
      x: zeroX,
      y: 4,
      width: Math.min(barW, width - zeroX),
      height: 6,
      rx: 2,
    }));
  } else if (score < 0) {
    const barW = Math.max(3, Math.round((Math.abs(score) / span) * width));
    const startX = Math.max(0, zeroX - barW);
    svg.append(svgEl('rect', {
      class: 'score-bar-fill-neg',
      x: startX,
      y: 4,
      width: Math.max(3, zeroX - startX),
      height: 6,
      rx: 2,
    }));
  }

  // Draw crisp vertical zero axis when dataset crosses zero
  if (negBound < 0 && posBound > 0) {
    svg.append(svgEl('rect', {
      class: 'score-bar-axis',
      x: Math.max(0, Math.min(width - 1, zeroX)),
      y: 1,
      width: 1,
      height: 12,
    }));
  }

  return svg;
}

export function renderSummaryStats(rows, manifest) {
  const medianAvgEl = document.getElementById('stat-median-avg');
  const gamesEl = document.getElementById('stat-games');
  const matchesEl = document.getElementById('stat-matches');

  if (!rows?.length) return;

  const scores = rows.map((r) => r.score).sort((a, b) => a - b);
  const mid = Math.floor(scores.length / 2);
  const medianScore = scores.length % 2 === 1 ? scores[mid] : (scores[mid - 1] + scores[mid]) / 2;
  const games = manifest?.games_per_group || null;

  if (games) {
    const medAvg = medianScore / games;
    medianAvgEl.textContent = formatSignedFloat(medAvg);
    medianAvgEl.className = `num ${scoreToneClass(medAvg)}`.trim();
    gamesEl.textContent = `${games.toLocaleString('zh-CN')} 场`;
    matchesEl.textContent = `${manifest.total_matches.toLocaleString('zh-CN')} 场`;
  } else {
    medianAvgEl.textContent = '—';
    medianAvgEl.className = 'num';
    gamesEl.textContent = '—';
    matchesEl.textContent = '—';
  }
}

export function renderPodium({ rows, gamesPerGroup, pinnedGroup, onTogglePin }) {
  const section = document.getElementById('podium-section');
  const grid = document.getElementById('podium-grid');

  if (!rows || rows.length < 3) {
    section.hidden = true;
    grid.replaceChildren();
    return;
  }

  const ordered = rows.slice().sort((a, b) => a.rank - b.rank || a.group - b.group);
  const top3 = ordered.slice(0, 3);
  const leader = top3[0];
  const runnerUp = top3[1];

  const frag = document.createDocumentFragment();
  top3.forEach((row, idx) => {
    const slotTier = Math.min(3, Math.max(1, row.rank));
    const card = document.createElement('button');
    card.type = 'button';
    card.className = `podium-card podium-tier-${slotTier}${idx === 0 ? ' is-leader' : ''}${pinnedGroup === row.group ? ' is-pinned' : ''}`;
    card.addEventListener('click', () => onTogglePin(row.group));

    const head = el('div', 'podium-head');
    const rankLabel = el('span', `podium-rank num`, `NO. ${String(row.rank).padStart(2, '0')}`);
    head.append(rankLabel, createDeltaNode(row.delta));
    card.append(head);

    const groupRow = el('div', 'podium-group-row');
    groupRow.append(el('span', 'podium-group', `第 ${row.group} 组`));
    if (pinnedGroup === row.group) {
      groupRow.append(el('span', 'pin-tag', '已关注'));
    }
    card.append(groupRow);

    const scoreEl = el('div', `podium-score num ${scoreToneClass(row.score)}`.trim(), formatSignedInt(row.score));
    card.append(scoreEl);

    const foot = el('div', 'podium-foot');
    const avgText = gamesPerGroup ? `场均 ${formatSignedFloat(row.score / gamesPerGroup)}` : '场均 —';
    foot.append(el('span', 'podium-avg num', avgText));

    let gapText = '';
    if (idx === 0) {
      const lead = leader.score - runnerUp.score;
      gapText = lead === 0 ? `与第 ${runnerUp.group} 组并列` : `领先 +${lead.toLocaleString('zh-CN')}`;
    } else {
      const diff = leader.score - row.score;
      gapText = diff === 0 ? '并列榜首' : `距榜首 -${diff.toLocaleString('zh-CN')}`;
    }
    foot.append(el('span', 'podium-gap num', gapText));
    card.append(foot);

    frag.append(card);
  });

  grid.replaceChildren(frag);
  section.hidden = false;
}

export function renderStandingsTable({
  rows,
  gamesPerGroup,
  sortKey,
  sortDir,
  searchQuery,
  pinnedGroup,
  onTogglePin,
}) {
  const tbody = document.getElementById('standings-body');
  const tableWrap = document.getElementById('table-wrap');
  const tableFootnote = document.getElementById('table-footnote');
  const emptyFilterMsg = document.getElementById('empty-filter-msg');
  const filterCount = document.getElementById('filter-count');

  const query = searchQuery.trim();
  const filtered = query
    ? rows.filter((r) => String(r.group).includes(query))
    : rows.slice();

  const dir = sortDir === 'asc' ? 1 : -1;
  filtered.sort((a, b) => {
    let cmp = 0;
    if (sortKey === 'rank') {
      cmp = a.rank - b.rank || a.group - b.group;
    } else if (sortKey === 'group') {
      cmp = a.group - b.group;
    } else if (sortKey === 'score' || sortKey === 'avg') {
      cmp = a.score - b.score || a.group - b.group;
    } else if (sortKey === 'delta') {
      const da = a.delta ?? -99999;
      const db = b.delta ?? -99999;
      cmp = da - db || a.rank - b.rank;
    }
    return cmp * dir;
  });

  filterCount.textContent = query
    ? `匹配 ${filtered.length} / ${rows.length} 组`
    : `共 ${rows.length} 组`;

  if (filtered.length === 0) {
    tbody.replaceChildren();
    tableWrap.hidden = true;
    tableFootnote.hidden = true;
    emptyFilterMsg.hidden = false;
    return;
  }

  tableWrap.hidden = false;
  tableFootnote.hidden = false;
  emptyFilterMsg.hidden = true;

  const allScores = rows.map((r) => r.score);
  const minScore = Math.min(...allScores);
  const maxScore = Math.max(...allScores);

  const frag = document.createDocumentFragment();
  for (const row of filtered) {
    const tr = document.createElement('tr');
    const isPinned = pinnedGroup === row.group;
    if (isPinned) tr.classList.add('row-pinned');
    if (row.rank <= 3) tr.classList.add(`row-top-${row.rank}`);
    tr.addEventListener('click', () => onTogglePin(row.group));

    // Rank cell
    const tdRank = el('td', 'col-rank');
    if (row.rank <= 3) {
      tdRank.append(el('span', `rank-medal rank-${row.rank} num`, String(row.rank)));
    } else {
      tdRank.append(el('span', 'rank-plain num', String(row.rank)));
    }
    tr.append(tdRank);

    // Group cell (includes mobile-only average subtitle)
    const tdGroup = el('td', 'col-group');
    const groupStack = el('div', 'group-stack');
    const groupWrap = el('div', 'group-cell');
    groupWrap.append(el('span', 'group-name', `第 ${row.group} 组`));
    if (isPinned) {
      groupWrap.append(el('span', 'pin-tag', '已关注'));
    }
    groupStack.append(groupWrap);
    if (gamesPerGroup) {
      const avg = row.score / gamesPerGroup;
      groupStack.append(el('span', `group-mobile-avg num ${scoreToneClass(avg)}`.trim(), `场均 ${formatSignedFloat(avg)}`));
    }
    tdGroup.append(groupStack);
    tr.append(tdGroup);

    // Total score cell (primary data focal point, right-aligned)
    const tdScore = el('td', `col-score is-num num score-primary ${scoreToneClass(row.score)}`.trim(), formatSignedInt(row.score));
    tr.append(tdScore);

    // Average per-game score cell (subordinate to total score, right-aligned)
    const tdAvg = el('td', 'col-avg is-num num score-secondary hide-sm');
    if (gamesPerGroup) {
      const avg = row.score / gamesPerGroup;
      if (avg < 0) tdAvg.classList.add('num-neg');
      tdAvg.textContent = formatSignedFloat(avg);
    } else {
      tdAvg.textContent = '—';
    }
    tr.append(tdAvg);

    // Zero-axis diverging bar cell
    const tdBar = el('td', 'col-bar hide-md');
    tdBar.append(createScoreBarSvg(row.score, minScore, maxScore, row.rank));
    tr.append(tdBar);

    // Delta cell (right-aligned, crisp icon + number)
    const tdDelta = el('td', 'col-delta is-num');
    tdDelta.append(createDeltaNode(row.delta));
    tr.append(tdDelta);

    frag.append(tr);
  }

  tbody.replaceChildren(frag);
}

export function renderManifest(snapshot, onCopyText) {
  const list = document.getElementById('manifest-list');
  const modeBadge = document.getElementById('mode-badge');
  const seedsCountEl = document.getElementById('audit-seeds-count');
  const seedsSection = document.getElementById('seeds-section');
  const seedsList = document.getElementById('seeds-list');
  const digestsSection = document.getElementById('digests-section');
  const digestsList = document.getElementById('digests-list');

  const m = snapshot.manifest;
  list.replaceChildren();

  if (m) {
    modeBadge.hidden = false;
    modeBadge.textContent = m.execution_mode === 'runsc' ? 'runsc 隔离评测' : '演示模式 (demo)';
    modeBadge.className = m.execution_mode === 'runsc' ? 'inline-tag tag-accent' : 'inline-tag tag-warn';

    const baselineEntries = Object.entries(m.baselines || {}).map(
      ([name, weight]) => `${BASELINE_NAMES[name] || name} ×${weight}`,
    );

    const items = [
      ['评测规则版本', m.rules_version],
      ['成绩汇总方式', snapshot.aggregation === 'sum' ? '五种子总分相加' : '取单种子最高分'],
      ['单组计分场数', `${m.games_per_group} 场${snapshot.aggregation === 'best' ? '（单种子）' : ''}`],
      ['全联赛总对局', `${m.total_matches} 场`],
      ['赛程配对方式', m.schedule === 'shuffle' ? '每轮独立洗牌' : '固定顺序'],
      ['历史更新时机', m.history === 'immediate' ? '对局结束立即写入' : '冻结至轮首'],
      ['历史遮蔽设置', `${(Number(m.mask_probability) * 100).toFixed(1).replace(/\.0$/, '')}% · ${m.sampling === 'match' ? '场内固定采样' : '逐调用重采'}`],
      ['超时与容错', `单步 ${m.timeout_ms} ms · 上限 ${m.error_limit} 次`],
      ['合成基准策略', baselineEntries.length ? baselineEntries.join('、') : '未加入基准策略'],
      ['轮次与种子', `${snapshot.rounds} 轮 · ${snapshot.seed_count} 个独立种子`],
    ];

    const frag = document.createDocumentFragment();
    for (const [label, value] of items) {
      const row = el('div', 'manifest-row');
      row.append(el('dt', null, label));
      row.append(el('dd', 'num', value));
      frag.append(row);
    }
    list.append(frag);

    // Code & sandbox digests
    digestsSection.hidden = false;
    digestsList.replaceChildren();
    const digestItems = [
      ['评测器 SHA-256', m.evaluator_sha256],
      ['沙箱镜像 SHA-256', m.sandbox_sha256 || '未固定（demo 模式）'],
    ];
    for (const [label, value] of digestItems) {
      const row = el('div', 'digest-row');
      row.append(el('span', 'digest-label', label));
      const wrap = el('div', 'copyable-code');
      const code = el('code', 'mono truncate-hash', value);
      code.title = value;
      wrap.append(code);
      if (value && /^[a-f0-9]{64}$/.test(value)) {
        const btn = el('button', 'btn btn-ghost btn-xs', '复制');
        btn.type = 'button';
        btn.addEventListener('click', () => onCopyText(value, `已复制${label}`));
        wrap.append(btn);
      }
      row.append(wrap);
      digestsList.append(row);
    }
  } else {
    modeBadge.hidden = true;
    digestsSection.hidden = true;
    const legacyRow = el('div', 'manifest-row');
    legacyRow.append(el('dt', null, '历史记录说明'));
    legacyRow.append(el('dd', null, '旧版 v1 历史榜单未附带完整清单元数据。'));
    list.append(legacyRow);
  }

  // Seeds
  if (snapshot.seeds?.length) {
    seedsSection.hidden = false;
    if (seedsCountEl) seedsCountEl.textContent = `${snapshot.seeds.length} 个公开种子`;
    seedsList.replaceChildren(
      ...snapshot.seeds.map((s) => el('span', 'seed-token', String(s))),
    );
  } else {
    seedsSection.hidden = true;
    if (seedsCountEl) seedsCountEl.textContent = '';
    seedsList.replaceChildren();
  }
}
