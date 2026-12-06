/**
 * Rendering for the public leaderboard. Pure DOM construction, no innerHTML.
 */
import { h, icon, triangle } from './dom.js';

export const STATUS_META = {
  running: {
    label: '评测中',
    badgeClass: 'status-running',
    icon: 'hourglass',
    tone: 'is-accent',
    title: '今日联赛正在评测',
    desc: '策略已于北京时间 00:00 冻结，正在隔离沙箱中逐种子运行。08:00 前不会披露任何成绩或种子。',
  },
  waiting: {
    label: '等待 08:00 公布',
    badgeClass: 'status-waiting',
    icon: 'clock',
    tone: 'is-warn',
    title: '评测已完成，等待 08:00 统一公布',
    desc: '全部随机种子已核算完毕，按公开协议将于北京时间 08:00 公布签名总榜。',
  },
  published: {
    label: '已公布',
    badgeClass: 'status-published',
    icon: 'clock',
    tone: 'is-accent',
    title: '总榜已公布',
    desc: '',
  },
  delayed: {
    label: '公布延迟',
    badgeClass: 'status-delayed',
    icon: 'alert',
    tone: 'is-warn',
    title: '今日总榜公布延迟',
    desc: '08:00 时尚未收到全部种子的签名结果。系统会在后台自动恢复与重试，绝不公布残缺榜单。',
  },
  empty: {
    label: '未成赛',
    badgeClass: 'status-empty',
    icon: 'users',
    tone: '',
    title: '参赛小组不足，今日未产生对局',
    desc: '冻结时有效参赛方少于两方，未运行循环赛。请在下次 00:00 冻结前完成激活并提交有效策略。',
  },
  expired: {
    label: '未完成',
    badgeClass: 'status-expired',
    icon: 'x',
    tone: 'is-bad',
    title: '场次已过期',
    desc: '本场次未能在重试窗口内完成，已停止处理。',
  },
};

const BASELINE_NAMES = {
  allc: '始终合作 AllC',
  alld: '始终背叛 AllD',
  tft: '以牙还牙 TFT',
  grim: '冷酷触发 Grim',
  random: '随机 Random',
  bayes_lite: '轻量贝叶斯 BayesLite',
};

const zh = (n) => n.toLocaleString('zh-CN');
const MINUS = '\u2212';

export function formatSignedInt(n) {
  if (n > 0) return `+${zh(n)}`;
  if (n < 0) return `${MINUS}${zh(-n)}`;
  return '0';
}

export function formatSignedFloat(n) {
  const fixed = Math.abs(n).toFixed(2);
  if (n > 0) return `+${fixed}`;
  if (n < 0) return `${MINUS}${fixed}`;
  return '0.00';
}

export function teamTitle(row) {
  return row.name || `第 ${row.group} 组`;
}

export function teamLabel(row) {
  return row.name ? `${row.name} · 第 ${row.group} 组` : `第 ${row.group} 组`;
}

export function renderSummaryStats(rows, manifest) {
  const median = document.getElementById('stat-median-avg');
  const games = document.getElementById('stat-games');
  const matches = document.getElementById('stat-matches');
  const refWrap = document.getElementById('stat-ref-wrap');
  const refAvgEl = document.getElementById('stat-ref-avg');
  const perGroup = manifest?.games_per_group || null;
  if (!rows?.length || !perGroup) {
    median.textContent = games.textContent = matches.textContent = '—';
    median.className = 'num';
    if (refWrap) refWrap.hidden = true;
    return;
  }
  const scores = rows.map((r) => r.score).sort((a, b) => a - b);
  const mid = Math.floor(scores.length / 2);
  const medianScore = scores.length % 2 ? scores[mid] : (scores[mid - 1] + scores[mid]) / 2;
  const avg = medianScore / perGroup;
  median.textContent = formatSignedFloat(avg);
  median.className = avg < 0 ? 'num tone-neg' : 'num';
  games.textContent = `${zh(perGroup)} 场`;
  matches.textContent = `${zh(manifest.total_matches)} 场`;

  const ref = manifest?.reference;
  if (refWrap && refAvgEl) {
    if (ref && typeof ref.total_score === 'number' && ref.games_per_group > 0) {
      const refTotalGames = rows.length * ref.games_per_group;
      const overallRefAvg = ref.total_score / refTotalGames;
      refAvgEl.textContent = formatSignedFloat(overallRefAvg);
      refAvgEl.className = overallRefAvg < 0 ? 'num tone-neg' : 'num';
      refAvgEl.title = `强基准 ${ref.name} 对全部 ${rows.length} 组共 ${zh(refTotalGames)} 场表演赛总分 ${formatSignedInt(ref.total_score)}（不参与排名）`;
      refWrap.hidden = false;
    } else {
      refWrap.hidden = true;
    }
  }
}

export function renderPodium({ rows, gamesPerGroup }) {
  const host = document.getElementById('podium');
  if (!rows?.length) {
    host.hidden = true;
    host.replaceChildren();
    return;
  }
  const ordered = rows.slice().sort((a, b) => a.rank - b.rank || a.group - b.group).slice(0, 3);
  const cards = ordered.map((row, i) => {
    const next = rows.slice().sort((a, b) => b.score - a.score).find((r) => r.score < row.score);
    const tiedCount = rows.filter((r) => r.score === row.score).length;
    let gap = '';
    if (tiedCount > 1) gap = `${tiedCount} 组并列`;
    else if (next) gap = `领先下一名 ${zh(row.score - next.score)} 分`;
    const tier = Math.min(3, Math.max(1, row.rank));
    return h('article', { className: `podium-card p${tier}`, 'aria-label': `第 ${row.rank} 名` },
      h('div', { className: 'podium-top' },
        h('span', { className: 'medal', text: row.rank }),
        h('div', { className: 'podium-name' },
          h('strong', { text: teamTitle(row), title: teamLabel(row) }),
          h('span', { className: 'num', text: row.name ? `第 ${row.group} 组` : '未设置组名' }),
        ),
      ),
      h('div', { className: `podium-score${row.score < 0 ? ' tone-neg' : ''}`, text: formatSignedInt(row.score) }),
      h('div', { className: 'podium-foot' },
        h('span', { text: gamesPerGroup ? `场均 ${formatSignedFloat(row.score / gamesPerGroup)}` : '场均 —' }),
        gap ? h('span', { text: gap }) : null,
      ),
    );
  });
  host.replaceChildren(...cards);
  host.hidden = false;
}

function deltaNode(delta) {
  if (delta === null || delta === undefined) return h('span', { className: 'delta new', title: '上期未上榜' }, '新');
  if (delta > 0) return h('span', { className: 'delta up', title: `上升 ${delta} 名` }, triangle('up'), String(delta));
  if (delta < 0) return h('span', { className: 'delta down', title: `下降 ${-delta} 名` }, triangle('down'), String(-delta));
  return h('span', { className: 'delta flat', title: '名次不变' }, '—');
}

function barNode(score, min, max, isLead) {
  const lo = Math.min(0, min);
  const hi = Math.max(0, max);
  const span = hi - lo || 1;
  const zero = (0 - lo) / span;
  const width = Math.min(score > 0 ? 1 - zero : zero, Math.max(0.012, Math.abs(score) / span));
  const fill = score === 0 ? null : h('span', {
    className: `bar-fill ${score > 0 ? 'is-pos' : 'is-neg'}${isLead ? ' is-lead' : ''}`,
    style: { '--w': width.toFixed(4) },
  });
  return h('div', { className: 'bar', style: { '--z': zero.toFixed(4) }, 'aria-hidden': 'true' },
    lo < 0 && hi > 0 ? h('span', { className: 'bar-axis' }) : null,
    fill,
  );
}

export function renderStandings({ rows, gamesPerGroup, refGames, sortKey, sortDir, searchQuery, pinnedGroup, onTogglePin }) {
  const tbody = document.getElementById('standings-body');
  const wrap = document.getElementById('table-wrap');
  const foot = document.getElementById('table-footnote');
  const emptyMsg = document.getElementById('empty-filter-msg');
  const count = document.getElementById('filter-count');
  const refHeader = document.getElementById('col-ref');
  const showRef = Boolean(refGames && rows.some((r) => typeof r.ref_score === 'number'));
  if (refHeader) refHeader.hidden = !showRef;
  tbody.closest('table')?.classList.toggle('has-ref', showRef);

  const query = searchQuery.trim().toLowerCase();
  const filtered = query
    ? rows.filter((r) => String(r.group).includes(query) || r.name?.toLowerCase().includes(query))
    : rows.slice();

  const dir = sortDir === 'asc' ? 1 : -1;
  filtered.sort((a, b) => {
    if (sortKey === 'ref' || sortKey === 'delta') {
      const av = sortKey === 'ref' ? a.ref_score : a.delta;
      const bv = sortKey === 'ref' ? b.ref_score : b.delta;
      const aMissing = av === null || av === undefined;
      const bMissing = bv === null || bv === undefined;
      if (aMissing !== bMissing) return aMissing ? 1 : -1;
      if (aMissing) return a.rank - b.rank || a.group - b.group;
      return (av - bv) * dir || a.rank - b.rank || a.group - b.group;
    }
    let cmp = 0;
    if (sortKey === 'rank') cmp = a.rank - b.rank || a.group - b.group;
    else if (sortKey === 'group') cmp = a.group - b.group;
    else if (sortKey === 'score' || sortKey === 'avg') return (a.score - b.score) * dir || a.group - b.group;
    return cmp * dir;
  });

  count.textContent = query ? `匹配 ${filtered.length} / ${rows.length} 组` : `共 ${rows.length} 组`;
  foot.hidden = false;

  if (!filtered.length) {
    tbody.replaceChildren();
    wrap.hidden = true;
    emptyMsg.hidden = false;
    return;
  }
  wrap.hidden = false;
  emptyMsg.hidden = true;

  const scores = rows.map((r) => r.score);
  const min = Math.min(...scores);
  const max = Math.max(...scores);

  const trs = filtered.map((row) => {
    const pinned = pinnedGroup === row.group;
    const avg = gamesPerGroup ? row.score / gamesPerGroup : null;
    const avgText = avg === null ? '—' : formatSignedFloat(avg);
    const refAvg = showRef && typeof row.ref_score === 'number' ? row.ref_score / refGames : null;
    const refOppAvg = showRef && typeof row.ref_opp_score === 'number' ? row.ref_opp_score / refGames : null;
    const refText = refAvg === null ? '—' : formatSignedFloat(refAvg);
    const refOppText = refOppAvg === null ? null : formatSignedFloat(refOppAvg);
    const refCell = showRef
      ? h('td', {
        className: 'r avg cell-ref',
        title: typeof row.ref_score === 'number'
          ? (typeof row.ref_opp_score === 'number'
            ? `本组 ${formatSignedInt(row.ref_score)} / 强基准 ${formatSignedInt(row.ref_opp_score)}（共 ${refGames} 场表演赛，不计入总榜）`
            : `表演赛总分 ${formatSignedInt(row.ref_score)}（共 ${refGames} 场，不计入总榜）`)
          : '',
      },
        h('span', { className: refAvg !== null && refAvg < 0 ? 'tone-neg' : null, text: refText }),
        refOppText !== null ? h('span', { className: 'muted', text: ' / ' }) : null,
        refOppText !== null ? h('span', { className: refOppAvg < 0 ? 'tone-neg' : 'muted', text: refOppText }) : null,
      )
      : null;
    const toggle = () => onTogglePin(row.group);
    return h('tr', {
      className: pinned ? 'is-pinned' : null,
      tabindex: '0',
      onclick: toggle,
      onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(); } },
    },
      h('td', null, h('span', { className: `rank${row.rank <= 3 ? ` m${row.rank}` : ''}`, text: row.rank })),
      h('td', null,
        h('div', { className: 'team' },
          h('div', { className: 'team-line' },
            h('span', { className: 'team-name', text: teamTitle(row), title: teamLabel(row) }),
            row.name ? h('span', { className: 'team-no', text: `第 ${row.group} 组` }) : null,
            pinned ? h('span', { className: 'pin', text: '已关注' }) : null,
          ),
        ),
      ),
      h('td', { className: `r score${row.score < 0 ? ' tone-neg' : ''}`, text: formatSignedInt(row.score) }),
      h('td', { className: `r avg cell-avg${avg !== null && avg < 0 ? ' tone-neg' : ''}`, text: avgText }),
      refCell,
      h('td', { className: 'cell-bar' }, barNode(row.score, min, max, row.rank === 1)),
      h('td', { className: 'r' }, deltaNode(row.delta)),
    );
  });
  tbody.replaceChildren(...trs);
}

export function renderManifest(snapshot, onCopy) {
  const list = document.getElementById('manifest-list');
  const modeBadge = document.getElementById('mode-badge');
  const seedsCount = document.getElementById('audit-seeds-count');
  const seedsSection = document.getElementById('seeds-section');
  const seedsList = document.getElementById('seeds-list');
  const digestsSection = document.getElementById('digests-section');
  const digestsList = document.getElementById('digests-list');
  const m = snapshot.manifest;

  const pairs = [];
  if (m) {
    modeBadge.hidden = false;
    modeBadge.textContent = m.execution_mode === 'runsc' ? 'runsc 隔离评测' : '演示模式';
    modeBadge.className = m.execution_mode === 'runsc' ? 'badge badge-accent' : 'badge badge-warn';
    const baselines = Object.entries(m.baselines || {}).map(([k, w]) => `${BASELINE_NAMES[k] || k} ×${w}`);
    pairs.push(
      ['规则版本', m.rules_version],
      ['轮次与种子', `${snapshot.rounds} 轮 · ${snapshot.seed_count} 个种子`],
      ['成绩汇总', snapshot.aggregation === 'sum' ? '各种子总分相加' : '取单种子最高分'],
      ['单组计分场数', `${zh(m.games_per_group)} 场${snapshot.aggregation === 'best' ? '（单种子）' : ''}`],
      ['全联赛对局', `${zh(m.total_matches)} 场`],
      ['赛程配对', m.schedule === 'shuffle' ? '每轮独立洗牌' : '固定顺序'],
      ['历史更新', m.history === 'immediate' ? '对局结束即写入' : '冻结至轮首'],
      ['历史遮蔽', m.rules_version === 'arena-rules-4' ? '课程规则 · 场内固定'
        : `${(Number(m.mask_probability) * 100).toFixed(1).replace(/\.0$/, '')}% · ${m.sampling === 'match' ? '场内固定' : '逐次重采'}`],
      ['超时与容错', `单步 ${m.timeout_ms} ms · ${m.error_limit} 次后默认合作`],
      ['基准策略', baselines.length ? baselines.join('、') : '无'],
      ...(m.reference ? [['强基准（不计分）', `${m.reference.name} · ${zh(m.reference.games_per_group)} 场表演赛`]] : []),
    );
    const digests = [
      ['评测器', m.evaluator_sha256],
      ['沙箱镜像', m.sandbox_sha256],
      ...(m.reference ? [['强基准源码', m.reference.sha256]] : []),
    ];
    digestsList.replaceChildren(...digests.map(([label, value]) => {
      const valid = typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
      return h('div', { className: 'digest-row' },
        h('span', { text: label }),
        h('code', { className: 'hash', text: value || '未固定（演示模式）', title: value || '' }),
        valid
          ? h('button', { className: 'btn btn-ghost btn-xs', type: 'button', text: '复制', onclick: () => onCopy(value, `已复制${label} SHA-256`) })
          : h('span'),
      );
    }));
    digestsSection.hidden = false;
  } else {
    modeBadge.hidden = true;
    digestsSection.hidden = true;
    pairs.push(['说明', '旧版历史榜单未附带完整清单。']);
  }
  list.replaceChildren(...pairs.flatMap(([k, v]) => [h('dt', { text: k }), h('dd', { text: v })]));

  if (snapshot.seeds?.length) {
    seedsSection.hidden = false;
    seedsCount.textContent = `${snapshot.seeds.length} 个公开种子`;
    seedsList.replaceChildren(...snapshot.seeds.map((s) => h('span', { text: s })));
  } else {
    seedsSection.hidden = true;
    seedsCount.textContent = '';
    seedsList.replaceChildren();
  }
}

export function stateIcon(name) {
  return icon(name);
}
