#!/usr/bin/env node
/**
 * Headless runner for a Free-RPA native workflow JSON on Windows.
 *
 *   node scripts/run-native-workflow.mjs <workflow.json> [--var name=value ...] [--python <venv-python>]
 *
 * It bundles the REAL src/engines WorkflowEngine (same code the app runs) and
 * replaces only the Tauri IPC transport with a JSON-lines bridge to the real
 * rpa_backend.uia/desktop_ops (desktop-agent/tests/native_workflow_bridge.py).
 * No model / network call is made. Exit code 0 = all steps succeeded; 1 = failed.
 * A machine-readable result JSON is printed on stdout; logs go to stderr.
 */
import { build } from 'esbuild';
import { spawn } from 'node:child_process';
import readline from 'node:readline';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const argv = process.argv.slice(2);
let wfPath = '';
let python = process.env.RPA_PYTHON || path.join(repo, 'src-python', '.venv', 'Scripts', 'python.exe');
const overrides = {};
for (let i = 0; i < argv.length; i++) {
  const a = argv[i];
  if (a === '--var') {
    const kv = argv[++i] || '';
    const eq = kv.indexOf('=');
    if (eq <= 0) { console.error('bad --var (expected name=value): ' + kv); process.exit(1); }
    overrides[kv.slice(0, eq)] = kv.slice(eq + 1);
  } else if (a === '--python') {
    python = argv[++i] || '';
  } else if (!a.startsWith('--') && !wfPath) {
    wfPath = a;
  }
}
function finish(result, code) {
  try { process.stdout.write(JSON.stringify(result) + '\n'); } catch { /* ignore */ }
  process.exitCode = code;
  setTimeout(() => process.exit(code), 20).unref();
}
if (!wfPath || !fs.existsSync(wfPath)) {
  finish({ ok: false, error: 'workflow.json not found: ' + wfPath }, 1);
} else if (!fs.existsSync(python)) {
  finish({ ok: false, error: 'python not found: ' + python }, 1);
} else {
  await main();
}

async function main() {
  const entry = path.join(repo, 'scripts', 'native-workflow-entry.ts');
  const outfile = path.join(repo, 'scripts', `.native-workflow-bundle-${process.pid}.cjs`);
  let bridge = null;
  try {
    await build({
      entryPoints: [entry], bundle: true, platform: 'node', format: 'cjs', outfile,
      external: ['node-cron', 'playwright', 'playwright-core'],
      alias: { electron: path.join(repo, 'scripts', 'electron-stub.cjs') }, logLevel: 'silent',
    });
    const require = createRequire(import.meta.url);
    const { runWorkflow } = require(outfile);
    if (typeof runWorkflow !== 'function') throw new Error('bundle did not export runWorkflow');

    bridge = spawn(python, [path.join(repo, 'desktop-agent', 'tests', 'native_workflow_bridge.py')], {
      cwd: repo, stdio: ['pipe', 'pipe', 'pipe'],
      env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
    });
    const pending = new Map();
    let nextId = 1;
    bridge.stderr.on('data', (d) => process.stderr.write(d));
    bridge.on('exit', (code) => {
      for (const { reject } of pending.values()) reject(new Error('python bridge exited code ' + code));
      pending.clear();
    });
    readline.createInterface({ input: bridge.stdout }).on('line', (line) => {
      let msg;
      try { msg = JSON.parse(line); } catch { return; }
      const p = pending.get(msg.id);
      if (!p) return;
      pending.delete(msg.id);
      if (msg.ok) p.resolve(msg.result); else p.reject(new Error(msg.error || 'bridge error'));
    });
    const call = (method, params) => new Promise((resolve, reject) => {
      const id = nextId++;
      pending.set(id, { resolve, reject });
      bridge.stdin.write(JSON.stringify({ id, method, params: params || {} }) + '\n');
    });

    globalThis.window = {
      rpaNext: {
        uia: {
          wait: (p) => call('uia.wait', p), setValue: (p) => call('uia.setValue', p),
          click: (p) => call('uia.click', p), getText: (p) => call('uia.getText', p),
          exists: (p) => call('uia.exists', p), getAttribute: (p) => call('uia.getAttribute', p),
          pattern: (p) => call('uia.pattern', p), focus: (p) => call('uia.focus', p),
          tree: (p) => call('uia.tree', p),
        },
        window: {
          active: () => call('window.active'), list: (p) => call('window.list', p),
          info: (hwnd) => call('window.info', { hwnd }), activate: (hwnd) => call('window.activate', { hwnd }),
        },
      },
      electronAPI: {
        desktopKeys: (text) => call('desktop.keys', { text }),
        desktopHotkey: (keys) => call('desktop.hotkey', { keys }),
        desktopClick: (opts) => call('desktop.click', opts || {}),
        desktopScroll: (opts) => call('desktop.scroll', opts || {}),
        process: { start: (opts) => call('process.start', opts || {}) },
      },
    };

    const wf = JSON.parse(fs.readFileSync(wfPath, 'utf-8'));
    const result = await runWorkflow(wf, overrides);
    for (const l of result.logs || []) console.error(`[${l.level}] ${l.message}`);
    if (result.error) console.error('ERROR: ' + result.error);
    finish(result, result.ok ? 0 : 1);
  } catch (e) {
    console.error(e?.stack || String(e));
    finish({ ok: false, error: String(e?.message || e) }, 1);
  } finally {
    try { bridge?.stdin?.end(); } catch { /* ignore */ }
    try { bridge?.kill(); } catch { /* ignore */ }
    try { fs.unlinkSync(outfile); } catch { /* ignore */ }
  }
}
