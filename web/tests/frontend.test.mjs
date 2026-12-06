import { strict as a } from 'node:assert';
import { createHash, generateKeyPairSync, sign } from 'node:crypto';
import { test } from 'node:test';
import { buildCliVerifyCommand, verifyProofInBrowser } from '../public/js/verify.js';
import { formatDuration, getScheduleTiming } from '../public/js/time.js';

test('formatDuration pads HH:MM:SS cleanly and clamps negatives', () => {
  a.equal(formatDuration(0), '00:00:00');
  a.equal(formatDuration(-5000), '00:00:00');
  a.equal(formatDuration(3661_000), '01:01:01');
  a.equal(formatDuration(500), '00:00:01');
});

test('getScheduleTiming distinguishes pre-08:00 embargo and post-08:00 published states', () => {
  // 2026-08-19 06:30:00+08:00 -> 1h30m before 08:00 release
  const preRelease = Date.parse('2026-08-19T06:30:00+08:00');
  const pre = getScheduleTiming(preRelease, { day: '2026-08-19', today: '2026-08-19', status: 'waiting' });
  a.equal(pre.releaseLabel, '距今日 08:00 公布');
  a.equal(pre.releaseCountdown, '01:30:00');
  a.equal(pre.freezeCountdown, '17:30:00');

  // 2026-08-19 09:00:00+08:00 -> published
  const postRelease = Date.parse('2026-08-19T09:00:00+08:00');
  const post = getScheduleTiming(postRelease, { day: '2026-08-19', today: '2026-08-19', status: 'published' });
  a.equal(post.releaseLabel, '今日榜单已公布');
  a.equal(post.releaseCountdown, '23:00:00');

  // Delayed state after 08:00
  const delayed = getScheduleTiming(postRelease, { day: '2026-08-19', today: '2026-08-19', status: 'delayed' });
  a.equal(delayed.releaseLabel, '今日公布已延迟');
  a.equal(delayed.releaseCountdown, '等待中');
  for (const status of ['waiting', 'running']) {
    const overdue = getScheduleTiming(Date.parse('2026-08-19T08:00:00+08:00'), { day: '2026-08-19', today: '2026-08-19', status });
    a.equal(overdue.releaseLabel, delayed.releaseLabel);
    a.equal(overdue.releaseCountdown, delayed.releaseCountdown);
  }

  // Published snapshot with slow client clock (< 08:00) must not claim embargo
  const skewed = getScheduleTiming(preRelease, { day: '2026-08-19', today: '2026-08-19', status: 'published' });
  a.equal(skewed.releaseLabel, '今日榜单已公布');
  a.equal(skewed.releaseTarget, '下期公布：08/20 08:00');
  a.equal(skewed.timeText, '06:30:00');

  // Midnight rollover before next snapshot poll must count down to 08/20 08:00 (not 08/21)
  const afterMidnight = Date.parse('2026-08-20T00:01:00+08:00');
  const rollover = getScheduleTiming(afterMidnight, { day: '2026-08-19', today: '2026-08-19', status: 'published' });
  a.equal(rollover.releaseLabel, '今日榜单已公布');
  a.equal(rollover.releaseCountdown, '07:59:00');
  a.equal(rollover.releaseTarget, '下期公布：08/20 08:00');
});

test('buildCliVerifyCommand formats valid dates and falls back safely', () => {
  a.equal(
    buildCliVerifyCommand('2026-08-19'),
    'python -m arena.signing verify --key trusted-arena-key.json --day 2026-08-19 arena-2026-08-19.json',
  );
  a.equal(
    buildCliVerifyCommand('invalid; rm -rf /'),
    'python -m arena.signing verify --key trusted-arena-key.json --day YYYY-MM-DD arena-YYYY-MM-DD.json',
  );
});

test('verifyProofInBrowser verifies valid Ed25519 envelopes and rejects tampering', async () => {
  const { privateKey, publicKey } = generateKeyPairSync('ed25519');
  const der = publicKey.export({ format: 'der', type: 'spki' });
  const spki = der.toString('base64url');
  const keyId = createHash('sha256').update(der).digest('hex');

  const payloadObj = {
    protocol: 'strategy-arena/v2',
    day: '2026-08-19',
    status: 'published',
    groups: 2,
    rounds: 8,
    seed_count: 1,
    aggregation: 'sum',
    seeds: [42],
    rows: [
      { group: 1, score: 120, rank: 1 },
      { group: 2, score: -170, rank: 2 },
    ],
    manifest: { rules_version: 'arena-rules-2', games_per_group: 8 },
  };
  const payloadBytes = Buffer.from(JSON.stringify(payloadObj));
  const proof = {
    algorithm: 'Ed25519',
    key_id: keyId,
    payload: payloadBytes.toString('base64url'),
    signature: sign(null, payloadBytes, privateKey).toString('base64url'),
  };

  // Verify with full public key JSON document
  const pubJson = JSON.stringify({ algorithm: 'Ed25519', key_id: keyId, spki });
  const res1 = await verifyProofInBrowser(proof, pubJson, '2026-08-19');
  a.equal(res1.day, '2026-08-19');
  a.equal(res1.groups, 2);
  a.equal(res1.keyId, keyId);

  // Verify with raw base64url SPKI string
  const res2 = await verifyProofInBrowser(proof, spki, '2026-08-19');
  a.equal(res2.keyId, keyId);
  await a.rejects(() => verifyProofInBrowser(proof, 'abcde', '2026-08-19'), /base64url 编码格式无效/);

  // Reject wrong day
  await a.rejects(() => verifyProofInBrowser(proof, pubJson, '2026-08-20'), /日期不匹配/);

  // Reject tampered signature
  const badSig = { ...proof, signature: proof.signature.split('').reverse().join('') };
  await a.rejects(() => verifyProofInBrowser(badSig, pubJson, '2026-08-19'));

  const snapshot = {
    ...payloadObj,
    manifest: { games_per_group: 8, rules_version: 'arena-rules-2' },
    rows: payloadObj.rows.map((row) => ({ ...row, delta: 3 })),
  };
  const res3 = await verifyProofInBrowser(proof, pubJson, '2026-08-19', snapshot);
  a.equal(res3.groups, 2);
  await a.rejects(
    () => verifyProofInBrowser(proof, pubJson, '2026-08-19', { ...snapshot, rows: [{ group: 1, score: 999, rank: 1 }, snapshot.rows[1]] }),
    /与页面当前展示数据不一致/,
  );
  for (const changed of [{ seeds: [43] }, { rounds: 7 }, { manifest: { ...snapshot.manifest, games_per_group: 16 } }]) {
    await a.rejects(() => verifyProofInBrowser(proof, pubJson, '2026-08-19', { ...snapshot, ...changed }), /与页面当前展示数据不一致/);
  }
});
