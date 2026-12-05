import { strict as a } from 'node:assert';
import { readFileSync, readdirSync } from 'node:fs';
import { test } from 'node:test';
import { beijingDayFraction } from '../public/js/time.js';

const root = new URL('../../', import.meta.url);
const read = (path) => readFileSync(new URL(path, root), 'utf8');
const sharedBlock = (css) => {
  const start = css.indexOf('@arena-shared:start');
  const end = css.indexOf('@arena-shared:end');
  a.ok(start >= 0 && end > start, 'shared design-system markers are present');
  return css.slice(start, end);
};

test('public and trusted-host stylesheets share an identical design-system block', () => {
  a.equal(sharedBlock(read('web/public/styles.css')), sharedBlock(read('arena/static/console.css')));
});

test('pages load no third-party assets and trusted pages carry no inline code', () => {
  const pages = [
    'web/public/index.html', 'web/public/help/index.html',
    'arena/static/console.html', 'arena/static/admin.html', 'arena/static/admin-login.html',
  ];
  for (const page of pages) {
    const html = read(page);
    a.doesNotMatch(html, /(?:src|href)="https?:\/\/(?!github\.com\/)/, `${page} must not load remote assets`);
    if (page.startsWith('arena/')) {
      a.doesNotMatch(html, /\sstyle="/, `${page} must not use inline styles (CSP)`);
      a.doesNotMatch(html, /<script(?![^>]*\ssrc=)[^>]*>/, `${page} must not use inline scripts (CSP)`);
      a.doesNotMatch(html, /src="\/js\//, `${page} must not execute scripts served by the public Worker`);
    }
  }
  for (const file of readdirSync(new URL('arena/static/', root)).filter((f) => f.endsWith('.js'))) {
    a.doesNotMatch(read(`arena/static/${file}`), /\.innerHTML\s*=|insertAdjacentHTML|localStorage\.setItem\('arena-token/, `${file} builds DOM safely`);
  }
});

test('console keeps the token in memory and talks to relative API paths only', () => {
  const js = read('arena/static/console.js');
  const html = read('arena/static/console.html');
  a.match(js, /credentials: 'omit'/);
  a.match(js, /redirect: 'error'/);
  a.match(js, /fetch\(`\.\/api\//);
  a.doesNotMatch(js, /localStorage|sessionStorage|document\.cookie/);
  a.match(html, /id="tab-upload-paste"/);
  a.match(html, /id="code-paste-input"/);
  a.match(html, /id="run-estimate-btn"/);
  a.match(html, /id="estimate-result-grid"/);
  a.match(js, /clearPastedCode\(\)/);
  a.match(js, /stopEstimatePolling\(\)/);
  a.match(js, /api\('estimate'/);
});

test('beijingDayFraction tracks the Beijing calendar day', () => {
  a.equal(beijingDayFraction(Date.parse('2026-08-19T00:00:00+08:00')), 0);
  a.equal(beijingDayFraction(Date.parse('2026-08-19T08:00:00+08:00')), 1 / 3);
  a.equal(beijingDayFraction(Date.parse('2026-08-19T18:00:00+08:00')), 0.75);
});
