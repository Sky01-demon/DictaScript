// Offline Node regression check: browser.open executor -> Tauri bridge -> py-runtime IPC payload userDataDir.
// No real browser, window, Tauri runtime or network. Temp build artifacts live in os.tmpdir() and are always cleaned.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';

const scriptsDir = path.dirname(fileURLToPath(import.meta.url));
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ds-browser-udir-'));
const stubPath = path.join(tmpDir, 'antd-stub.cjs');
const outBundle = path.join(tmpDir, 'bundle.cjs');

fs.writeFileSync(stubPath, [
  'module.exports = {',
  '  message: { error() {}, success() {}, info() {}, warning() {} },',
  '  theme: { useToken: () => ({ token: {} }), getDesignToken: () => ({}), defaultAlgorithm: null, darkAlgorithm: null, compactAlgorithm: null },',
  '};',
].join('\n'), 'utf-8');

const tsEntry = `
import { installTauriBridge } from './src/tauri/bridge';
import { executeActivity } from './src/engines/executors/activity-router';

async function main() {
  const calls: any[] = [];
  const fakeWin: any = {
    __TAURI__: {
      core: {
        invoke: async (channel: string, args: any, opts: any) => {
          const cmd = opts?.headers?.['x-py-cmd'] || '';
          calls.push({ channel, cmd, args });
          if (cmd === 'browser.open') {
            return { success: true, pageId: 'p_test_1', title: 'MockPage', url: args?.url || '', kind: args?.kind };
          }
          if (cmd === 'browser.pollEvents') return { events: [], nextSince: 0 };
          return { ok: true };
        },
      },
    },
    setInterval: () => 1,
    clearInterval: () => {},
    setTimeout: () => 1,
    clearTimeout: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
  };
  (globalThis as any).window = fakeWin;

  installTauriBridge();

  let pass = 0, fail = 0;
  function check(name: string, cond: boolean, detail = '') {
    if (cond) { pass++; console.log('  ✓ ' + name); }
    else { fail++; console.log('  ✗ ' + name + (detail ? ' -> ' + detail : '')); }
  }

  // 1) 完整执行器 -> 桥接 -> IPC 载荷透传 userDataDir
  const logs: string[] = [];
  const ctx: any = {
    nodeId: 'n-open', activityType: 'browser.open',
    config: { url: 'https://example.test', browserKind: 'chrome', userDataDir: '/custom/udir-a', timeout: 30, newTab: true },
    variables: {},
    setVariable: (k: string, v: any) => { ctx.variables[k] = v; },
    getVariable: (k: string) => ctx.variables[k],
    setPageObject: () => {}, getPageObject: () => null,
    log: (l: string, m: string) => logs.push(l + ':' + m),
    abortSignal: new AbortController().signal,
  };
  const r1 = await executeActivity(ctx);
  const openCalls1 = calls.filter(c => c.cmd === 'browser.open');
  const args1 = openCalls1[0]?.args || {};
  check('browser.open 执行器到 IPC 载荷透传 userDataDir', r1?.success === true && args1.userDataDir === '/custom/udir-a', JSON.stringify(args1));

  // 2) 直接调用桥接 open（Edge）透传 userDataDir 并保持 kind 参数
  calls.length = 0;
  await (fakeWin.electronAPI.browser as any).open('https://example.test/edge', 'edge', { userDataDir: '/custom/edge-prof', timeout: 45 });
  const args2 = (calls.find(c => c.cmd === 'browser.open') || {}).args || {};
  check('桥接 open 直接调用透传 userDataDir 与浏览器 kind', args2.userDataDir === '/custom/edge-prof' && args2.kind === 'edge', JSON.stringify(args2));

  // 3) 未填 userDataDir 时显式传空字符串（后端使用默认配置目录），不影响原有字段
  calls.length = 0;
  await (fakeWin.electronAPI.browser as any).open('https://example.test/default', 'chrome', { timeout: 20, newTab: false });
  const args3 = (calls.find(c => c.cmd === 'browser.open') || {}).args || {};
  check('未填 userDataDir 时兼容传空串且不改变原 kind/timeout/newTab 语义',
    args3.userDataDir === '' && args3.kind === 'chrome' && args3.timeout === 20 && args3.newTab === false, JSON.stringify(args3));

  console.log('结果: ' + pass + ' 通过, ' + fail + ' 失败');
  if (fail > 0) process.exitCode = 1;
}

main().catch(e => { console.error(e); process.exitCode = 1; });
`;

try {
  await build({
    stdin: { contents: tsEntry, resolveDir: path.resolve(scriptsDir, '..'), loader: 'ts' },
    bundle: true,
    platform: 'node',
    format: 'cjs',
    outfile: outBundle,
    external: ['node-cron', 'playwright', 'playwright-core'],
    alias: { antd: stubPath },
    logLevel: 'silent',
  });
  await import(pathToFileURL(outBundle).href);
} finally {
  try { fs.rmSync(tmpDir, { recursive: true, force: true }); } catch { /* ignore */ }
}
