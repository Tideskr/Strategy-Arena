/**
 * Beijing Time (Asia/Shanghai, fixed UTC+8) formatting and schedule countdown helpers.
 * Uses pure UTC+8 arithmetic so output is identical across every OS, browser locale, and timezone.
 */

const OFFSET_MS = 8 * 3600_000;
const RELEASE_OFFSET_MS = 8 * 3600_000; // Beijing 08:00:00
const DAY_MS = 86_400_000;
const pad2 = (n) => String(n).padStart(2, '0');

function bjParts(ms) {
  const d = new Date(ms + OFFSET_MS);
  return {
    y: d.getUTCFullYear(),
    m: pad2(d.getUTCMonth() + 1),
    d: pad2(d.getUTCDate()),
    H: pad2(d.getUTCHours()),
    M: pad2(d.getUTCMinutes()),
    S: pad2(d.getUTCSeconds()),
  };
}

export function formatBeijingNow(ms = Date.now()) {
  const p = bjParts(ms);
  return `${p.y}/${p.m}/${p.d} ${p.H}:${p.M}:${p.S}`;
}

export function formatBeijingTime(ms = Date.now()) {
  const p = bjParts(ms);
  return `${p.H}:${p.M}:${p.S}`;
}

function formatBeijingShort(ms) {
  const p = bjParts(ms);
  return `${p.m}/${p.d} ${p.H}:${p.M}`;
}

/** Fraction (0–1) of the current Beijing calendar day that has elapsed. */
export function beijingDayFraction(ms = Date.now()) {
  return (((ms + OFFSET_MS) % DAY_MS) + DAY_MS) % DAY_MS / DAY_MS;
}

export function formatDuration(ms) {
  const totalSec = Math.max(0, Math.ceil(ms / 1000));
  const hours = Math.floor(totalSec / 3600);
  const minutes = Math.floor((totalSec % 3600) / 60);
  const seconds = totalSec % 60;
  return [hours, minutes, seconds].map((n) => String(n).padStart(2, '0')).join(':');
}

export function getScheduleTiming(nowMs = Date.now(), snapshot = null) {
  const bjMidnightMs = Math.floor((nowMs + OFFSET_MS) / DAY_MS) * DAY_MS - OFFSET_MS;
  const nextFreezeMs = bjMidnightMs + DAY_MS;
  const todayReleaseMs = bjMidnightMs + RELEASE_OFFSET_MS;
  const nextReleaseMs = nowMs < todayReleaseMs ? todayReleaseMs : nextFreezeMs + RELEASE_OFFSET_MS;

  const isViewingToday = !snapshot || snapshot.day === snapshot.today;
  let releaseLabel = '下次结果公布';
  let releaseCountdown = formatDuration(nextReleaseMs - nowMs);
  let releaseTarget = `${formatBeijingShort(nextReleaseMs)}（北京时间）`;

  if (isViewingToday && snapshot) {
    if (snapshot.status === 'published') {
      const snapReleaseMs = snapshot.today ? Date.parse(`${snapshot.today}T08:00:00+08:00`) : NaN;
      const target = Number.isFinite(snapReleaseMs) && nextReleaseMs <= snapReleaseMs
        ? snapReleaseMs + DAY_MS
        : nextReleaseMs;
      releaseLabel = '今日榜单已公布';
      releaseCountdown = formatDuration(target - nowMs);
      releaseTarget = `下期公布：${formatBeijingShort(target)}`;
    } else if (nowMs < todayReleaseMs) {
      releaseLabel = '距今日 08:00 公布';
      releaseCountdown = formatDuration(todayReleaseMs - nowMs);
      releaseTarget = `今日 08:00 解禁（当前静默期）`;
    } else if (['waiting', 'running', 'delayed'].includes(snapshot.status)) {
      releaseLabel = '今日公布已延迟';
      releaseCountdown = '等待中';
      releaseTarget = '评测仍在恢复或同步，就绪后自动公布';
    } else if (snapshot.status === 'empty') {
      releaseLabel = '今日未成赛';
      releaseCountdown = formatDuration(nextReleaseMs - nowMs);
      releaseTarget = `下期公布：${formatBeijingShort(nextReleaseMs)}`;
    } else if (snapshot.status === 'expired') {
      releaseLabel = '今日未完成';
      releaseCountdown = formatDuration(nextReleaseMs - nowMs);
      releaseTarget = `下期公布：${formatBeijingShort(nextReleaseMs)}`;
    }
  } else if (snapshot && snapshot.day !== snapshot.today) {
    releaseLabel = '历史归档场次';
    releaseCountdown = snapshot.day;
    releaseTarget = `下期公布：${formatBeijingShort(nextReleaseMs)}`;
  }

  return {
    todayReleaseMs,
    scheduleWindow: nowMs < todayReleaseMs ? bjMidnightMs : todayReleaseMs,
    clockText: formatBeijingNow(nowMs),
    timeText: formatBeijingTime(nowMs),
    freezeCountdown: formatDuration(nextFreezeMs - nowMs),
    freezeTarget: `${formatBeijingShort(nextFreezeMs)} 冻结`,
    releaseLabel,
    releaseCountdown,
    releaseTarget,
  };
}
