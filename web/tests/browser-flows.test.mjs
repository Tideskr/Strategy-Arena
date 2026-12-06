import { strict as assert } from 'node:assert';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { runInNewContext } from 'node:vm';
import { beijingDayFraction, getScheduleTiming } from '../public/js/time.js';

const consoleSource = readFileSync(new URL('../../arena/static/console.js', import.meta.url), 'utf8');
const publicSource = readFileSync(new URL('../public/app.js', import.meta.url), 'utf8');

class Element {
  children = [];
  listeners = new Map();
  classList = { add() {}, remove() {}, toggle() {} };
  style = { setProperty() {} };
  value = '';
  disabled = false;
  hidden = true;

  addEventListener(event, callback) { this.listeners.set(event, callback); }
  removeEventListener(event) { this.listeners.delete(event); }
  emit(event, properties = {}) { return this.listeners.get(event)({ preventDefault() {}, ...properties }); }
  setAttribute() {}
  removeAttribute() {}
  focus() {}
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  get textContent() { return this.text ?? this.children.map((node) => node instanceof Element ? node.textContent : String(node)).join(''); }
  set textContent(value) { this.text = value; }
  showModal() { this.open = true; }
  close() { this.open = false; }
}

function page(fetch) {
  const nodes = new Map();
  const intervals = new Map();
  const $ = (id) => {
    if (!nodes.has(id)) nodes.set(id, new Element());
    return nodes.get(id);
  };
  const document = {
    getElementById: $, querySelectorAll: () => [],
    createElement: () => new Element(), createElementNS: () => new Element(),
    addEventListener() {},
  };
  const window = {
    location: { href: 'https://arena.example/', search: '' },
    history: { replaceState() {} },
    addEventListener() {}, setTimeout() {}, clearTimeout() {},
    setInterval(callback, delay) { intervals.set(delay, callback); return delay; },
    clearInterval(delay) { intervals.delete(delay); },
  };
  return { $, intervals, globals: { fetch, document, window, URL, URLSearchParams, TextEncoder, TextDecoder } };
}

function consolePage(fetch) {
  const result = page(fetch);
  runInNewContext(consoleSource, result.globals);
  return result;
}

function boardPage(fetch, verifyProofInBrowser) {
  const result = page(fetch);
  runInNewContext(publicSource.slice(publicSource.indexOf('const $ =')), {
    ...result.globals, verifyProofInBrowser, beijingDayFraction, getScheduleTiming, Option: class {},
    renderSummaryStats() {}, renderPodium() {}, renderStandings() {}, renderManifest() {},
    buildCliVerifyCommand() {}, stateIcon() {}, copyText() {}, toast() {}, STATUS_META: {},
  });
  return result;
}

const response = (data, status = 200) => ({ json: async () => data, headers: { get: () => null }, status, ok: status < 400 });
const profile = (group, extra = {}) => ({ group, active: true, current: null, versions: [], events: [], ...extra });
const tick = () => new Promise((resolve) => setImmediate(resolve));

async function login($, token) {
  $('token-input').value = token;
  await $('panel-login').emit('submit');
}

test('activation preserves its one-time token and retries a failed profile request', async () => {
  let attempts = 0;
  const { $ } = consolePage(async (url) => {
    if (url === './api/enroll') return response({ group: 6, token: 'new-test-token' }, 201);
    if (attempts++ === 0) throw new Error('network interrupted');
    return response(profile(6));
  });
  $('invite-input').value = 'test-invite';
  await $('panel-enroll').emit('submit');
  assert.equal($('new-token-banner').hidden, false);
  assert.equal($('issued-token-value').textContent, 'new-test-token');
  assert.equal($('workspace-view').hidden, true);
  assert.equal($('issued-profile').hidden, false);
  assert.equal($('retry-issued-profile').disabled, false);
  await $('retry-issued-profile').emit('click');
  assert.equal($('team-heading').textContent, '第 6 组');
  assert.equal($('issued-profile').hidden, true);
  assert.equal($('new-token-banner').hidden, false);
});

test('upload keeps the accepted result and a newer draft after a failed refresh', async () => {
  let completeUpload;
  let uploads = 0;
  let initial = true;
  const { $ } = consolePage(async (url) => {
    if (url === './api/strategy') {
      uploads += 1;
      return new Promise((resolve) => { completeUpload = resolve; });
    }
    if (initial) { initial = false; return response(profile(6)); }
    throw new Error('refresh interrupted');
  });
  await login($, 'team-test-token');
  $('tab-upload-paste').emit('click');
  const input = $('code-paste-input');
  input.value = 'first draft';
  input.emit('input', { target: input });
  const upload = $('submit-strategy-btn').emit('click');
  input.value = 'new draft';
  input.emit('input', { target: input });
  assert.equal($('submit-strategy-btn').disabled, true);
  await $('submit-strategy-btn').emit('click');
  assert.equal(uploads, 1);
  completeUpload(response({ id: 12, seq: 2, sha256: 'a'.repeat(64) }, 201));
  await upload;
  assert.equal(input.value, 'new draft');
  assert.match($('submit-feedback').textContent, /验证通过，已入库为 v2/);
  assert.equal($('submit-strategy-btn').disabled, false);
});

test('an unreadable upload clears the pending preview and allows a new selection', async () => {
  const { $ } = consolePage(async () => response(profile(6)));
  await login($,'team-test-token');
  const file = { name: 'unreadable.py', size: 100, async arrayBuffer() { throw new Error('unreadable'); } };
  $('file-input').emit('change', { target: { files: [file] } });
  await tick();
  assert.match($('check-utf8').textContent,/无法读取/);
  assert.equal($('check-sha256').textContent,'—');
  assert.equal($('submit-strategy-btn').disabled,true);
  const valid = new TextEncoder().encode('def strategy(*args): return "c"');
  $('file-input').emit('change', { target: { files: [{ name: 'valid.py', size: valid.length, async arrayBuffer() { return valid.buffer; } }] } });
  await tick();
  assert.match($('check-utf8').textContent,/合法/);
  assert.equal($('submit-strategy-btn').disabled,false);
});

test('a previous account’s delayed profile cannot replace the new account', async () => {
  let completeOld;
  let oldRequests = 0;
  const { $ } = consolePage(async (_url, options) => {
    if (options.headers.Authorization === 'Bearer team-a') {
      if (oldRequests++ === 0) return response(profile(6));
      return new Promise((resolve) => { completeOld = resolve; });
    }
    return response(profile(7));
  });
  await login($, 'team-a');
  const refresh = $('refresh-me-btn').emit('click');
  await $('signout-btn').emit('click');
  await login($, 'team-b');
  completeOld(response(profile(6)));
  await refresh;
  assert.equal($('team-heading').textContent, '第 7 组');
});

test('estimate sends the confirmed version and keeps the queue result if refresh fails', async () => {
  let estimateVersion;
  let initial = true;
  const { $ } = consolePage(async (url, options) => {
    if (url === './api/estimate') {
      estimateVersion = JSON.parse(options.body).version;
      return response({ available: false, record: { status: 'queued', version: 12, version_seq: 3, queue_position: 0 } }, 202);
    }
    if (initial) { initial = false; return response(profile(6, { current: 12, current_seq: 3, estimate: { available: true } })); }
    throw new Error('refresh interrupted');
  });
  await login($, 'team-test-token');
  const request = $('run-estimate-btn').emit('click');
  $('confirm-ok').emit('click');
  await request;
  assert.equal(estimateVersion, 12);
  assert.equal($('estimate-badge').textContent, '排队中');
  assert.equal($('run-estimate-btn').disabled, true);
});

test('team console refreshes while publication is delayed and stops when published', async () => {
  let time = Date.parse('2026-11-29T07:58:00+08:00');
  let published = false;
  let requests = 0;
  class ControlledDate extends Date { static now() { return time; } }
  const { $, intervals, globals } = page(async () => {
    requests += 1;
    return response(profile(1, { current: 1, current_seq: 1,
      estimate: { available: published, publication_pending: !published } }));
  });
  runInNewContext(consoleSource, { ...globals, Date: ControlledDate });
  await login($, 'team-test-token');

  const at = async (clock) => {
    time = Date.parse(`2026-11-29T${clock}+08:00`);
    intervals.get(1000)();
    await tick();
  };
  await at('08:00:00');
  await at('08:01:00');
  assert.equal($('run-estimate-btn').disabled, true);
  published = true;
  await at('08:12:00');
  assert.equal($('run-estimate-btn').disabled, false);
  const afterRelease = requests;
  await at('08:13:00');
  assert.equal(requests, afterRelease);
});

test('renaming refreshes the full profile after superseding a pending request', async () => {
  let completeName, completeRefresh;
  let requests = 0;
  const { $ } = consolePage(async (url) => {
    if (url === './api/name') return new Promise((resolve) => { completeName = resolve; });
    if (requests++ === 0) return response(profile(1, { current: 1, current_seq: 1 }));
    if (requests === 2) return new Promise((resolve) => { completeRefresh = resolve; });
    return response(profile(1, { name: 'Renamed', current: 2, current_seq: 2 }));
  });
  await login($, 'team-test-token');
  $('team-name-input').value = 'Renamed';
  const save = $('team-name-form').emit('submit');
  const refresh = $('refresh-me-btn').emit('click');
  completeName(response({ name: 'Renamed' }));
  await save;
  completeRefresh(response(profile(1, { name: 'Old', current: 1, current_seq: 1 })));
  await refresh;
  assert.equal($('team-heading').textContent, 'Renamed');
  assert.equal($('kpi-current').textContent, 'v2');
});

const today = '2026-12-05';
const archive = '2026-12-04';
const snapshot = (day, proof) => ({
  day, today, days: [archive], groups: 1, rounds: 1, seed_count: 1, aggregation: 'sum',
  status: proof ? 'published' : 'running',
  ...(proof ? { rows: [{ group: 6, score: 0, rank: 1 }], verification: 'signed', proof } : {}),
});

test('late archives are polled until their result is published', async () => {
  let published = false;
  const calls = [];
  const { $, intervals } = boardPage(async (url) => {
    calls.push(url);
    const day = url.includes(archive) ? archive : today;
    if (published && day === archive) return response(snapshot(day, { key_id: 'test' }));
    return response({ ...snapshot(day), status: 'delayed' });
  });
  await tick();
  await $('day-select').emit('change', { target: { value: archive } });
  published = true;
  intervals.get(60_000)();
  await tick();
  assert.deepEqual(calls, ['/api/league', `/api/league?day=${archive}`, `/api/league?day=${archive}`]);
  intervals.get(60_000)();
  await tick();
  assert.equal(calls.length, 3);
});

test('a pending archive request is kept and its failed target is retried', async () => {
  const calls = [];
  let failArchive;
  const { $, intervals } = boardPage(async (url) => {
    calls.push(url);
    if (!url.includes(archive)) return response(snapshot(today));
    if (!failArchive) return new Promise((resolve) => { failArchive = resolve; });
    return response(snapshot(archive));
  });
  await tick();
  const choosing = $('day-select').emit('change', { target: { value: archive } });
  intervals.get(60_000)();
  failArchive(response({ error: 'temporary' }, 503));
  await choosing;
  assert.equal($('day-select').value, archive);
  assert.equal($('board-subtitle').textContent, archive);
  assert.equal($('next-day').disabled, false);
  await $('state-retry').emit('click');
  assert.deepEqual(calls, ['/api/league', '/api/league?day=' + archive, '/api/league?day=' + archive]);
  assert.equal($('day-select').value, archive);
});

test('verification completion belongs only to the snapshot that was verified', async () => {
  let completeProof;
  const proof = { key_id: 'a'.repeat(64) };
  const { $ } = boardPage(
    async (url) => response(snapshot(url.includes(archive) ? archive : today, proof)),
    () => new Promise((resolve) => { completeProof = resolve; }),
  );
  await tick();
  const pending = $('run-verify-btn').emit('click');
  assert.equal(await $('day-select').emit('change', { target: { value: archive } }), true);
  completeProof({ day: today, keyId: proof.key_id, groups: 1 });
  await pending;
  assert.equal($('day-select').value, archive);
  assert.equal($('verify-result').textContent, '');
});
