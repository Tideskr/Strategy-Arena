import { spawnSync } from 'node:child_process';
import { readFileSync, unlinkSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';

const require = createRequire(resolve('package.json'));
const ts = require('typescript');
const databaseId = process.env.ARENA_D1_ID;
if (!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(databaseId ?? '')) {
  throw new Error('Set ARENA_D1_ID to the existing Arena D1 database ID.');
}
if (!process.env.CLOUDFLARE_API_TOKEN || !process.env.CLOUDFLARE_ACCOUNT_ID) {
  throw new Error('Set CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID.');
}

const { config, error } = ts.parseConfigFileTextToJson(
  'wrangler.jsonc',
  readFileSync('wrangler.jsonc', 'utf8'),
);
if (error) throw new Error(ts.flattenDiagnosticMessageText(error.messageText, '\n'));
const binding = config.d1_databases.find((entry) => entry.binding === 'DB');
if (!binding) throw new Error('The project Wrangler configuration has no DB binding.');
binding.database_id = databaseId;
config.keep_vars = true;
config.workers_dev = false;
config.preview_urls = false;
config.routes = [{ pattern: 'arena.skr.moe', custom_domain: true }];
if (process.env.ARENA_SIGNING_PUBLIC_KEYS) {
  config.vars = { ...config.vars, ARENA_SIGNING_PUBLIC_KEYS: process.env.ARENA_SIGNING_PUBLIC_KEYS };
}

const htmlPath = 'public/index.html';
const html = readFileSync(htmlPath, 'utf8');
const trial = '<p>合成策略试运行。榜单只展示示例数据，暂不开放参赛。</p>';
if (!html.includes('</header>')) throw new Error('The public page is missing its header.');
const deployConfig = `.arena-deploy-${process.pid}.json`;

function wrangler(...args) {
  const result = spawnSync(process.execPath, [resolve('node_modules/wrangler/bin/wrangler.js'),
    ...args, '--config', deployConfig], { stdio: 'inherit' });
  if (result.error) throw result.error;
  if (result.status !== 0) throw new Error(`Wrangler ${args.join(' ')} failed.`);
}

writeFileSync(deployConfig, JSON.stringify(config), { flag: 'wx' });
try {
  writeFileSync(htmlPath, html.replace('</header>', `${trial}</header>`));
  wrangler('d1', 'migrations', 'apply', 'DB', '--remote');
  wrangler('deploy');
} finally {
  writeFileSync(htmlPath, html);
  unlinkSync(deployConfig);
}
