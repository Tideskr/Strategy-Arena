/**
 * Beijing Time (Asia/Shanghai, UTC+8) formatting and schedule countdown helpers.
 */

const OFFSET_MS = 8 * 3600_000;
const DAY_MS = 86_400_000;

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

const shortDateTimeFormatter = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

export function formatBeijingNow(ms = Date.now()) {
  return clockFormatter.format(ms);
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
  const todayReleaseMs = bjMidnightMs + OFFSET_MS; // Beijing 08:00:00
  const nextReleaseMs = nowMs < todayReleaseMs ? todayReleaseMs : nextFreezeMs + OFFSET_MS;

  const isViewingToday = !snapshot || snapshot.day === snapshot.today;
  let releaseLabel = '下次结果公布';
  let releaseCountdown = formatDuration(nextReleaseMs - nowMs);
  let releaseTarget = `${shortDateTimeFormatter.format(nextReleaseMs)}（北京时间）`;

  if (isViewingToday && snapshot) {
    if (nowMs < todayReleaseMs) {
      releaseLabel = '距今日 08:00 公布';
      releaseCountdown = formatDuration(todayReleaseMs - nowMs);
      releaseTarget = `今日 08:00 解禁（当前静默期）`;
    } else if (snapshot.status === 'published') {
      releaseLabel = '今日榜单已公布';
      releaseCountdown = formatDuration(nextReleaseMs - nowMs);
      releaseTarget = `下期公布：${shortDateTimeFormatter.format(nextReleaseMs)}`;
    } else if (snapshot.status === 'delayed') {
      releaseLabel = '今日公布已延迟';
      releaseCountdown = '等待中';
      releaseTarget = '评测仍在恢复或同步，就绪后自动公布';
    } else if (snapshot.status === 'empty') {
      releaseLabel = '今日未成赛';
      releaseCountdown = formatDuration(nextReleaseMs - nowMs);
      releaseTarget = `下期公布：${shortDateTimeFormatter.format(nextReleaseMs)}`;
    } else if (snapshot.status === 'expired') {
      releaseLabel = '今日未完成';
      releaseCountdown = formatDuration(nextReleaseMs - nowMs);
      releaseTarget = `下期公布：${shortDateTimeFormatter.format(nextReleaseMs)}`;
    }
  } else if (snapshot && snapshot.day !== snapshot.today) {
    releaseLabel = '历史归档场次';
    releaseCountdown = snapshot.day;
    releaseTarget = `下期公布：${shortDateTimeFormatter.format(nextReleaseMs)}`;
  }

  return {
    clockText: formatBeijingNow(nowMs),
    freezeCountdown: formatDuration(nextFreezeMs - nowMs),
    freezeTarget: `${shortDateTimeFormatter.format(nextFreezeMs)} 冻结`,
    releaseLabel,
    releaseCountdown,
    releaseTarget,
  };
}
