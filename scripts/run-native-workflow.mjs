#!/usr/bin/env node
/**
 * Headless runner for a DictaScript native workflow JSON on Windows.
 *
 *   node scripts/run-native-workflow.mjs <workflow.json> [--var name=value ...] [--python <venv-python>]
 *   node scripts/run-native-workflow.mjs <workflow.json> --dry-run
 *   node scripts/run-native-workflow.mjs <workflow.json> --runtime <runtime.exe>
 *
 * It bundles the REAL src/engines WorkflowEngine (same code the app runs) and
 * uses the app's Tauri desktopDrag, with dry-run, v2 or legacy JSONL transport.
 * Only --dry-run is a preview. Other modes can send REAL desktop input.
 * A machine-readable result JSON is printed on stdout; logs go to stderr.
 */
import { build } from 'esbuild';
import { spawn } from 'node:child_process';
import readline from 'node:readline';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { withDragRuntime } from './native-drag-runtime.mjs';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
// installTauriBridge logs to console.log; keep stdout machine-readable.
console.log = console.error;
try {
  const result = await main();
  for (const l of result.logs || []) console.error(`[${l.level}] ${l.message}`);
  if (result.error) console.error('ERROR: ' + result.error);
  process.stdout.write(JSON.stringify(result) + '\n');
  process.exitCode = result.ok ? 0 : 1;
} catch (e) {
  const error = String(e?.message || e);
  console.error('ERROR: ' + error);
  process.stdout.write(JSON.stringify({ ok: false, error }) + '\n');
  process.exitCode = 1;
}

async function main() {
  const { values, positionals } = parseArgs({ allowPositionals: true, options: {
    'dry-run': { type: 'boolean' }, runtime: { type: 'string' }, python: { type: 'string' },
    var: { type: 'string', multiple: true },
  } });
  const dryRun = !!values['dry-run'];
  const dragOnly = dryRun || values.runtime !== undefined;
  if (positionals.length !== 1 || (dryRun && values.runtime !== undefined) ||
      (dragOnly && (values.var || values.python !== undefined))) {
    throw new Error('Use <workflow.json> [--dry-run | --runtime <runtime.exe> | --python <python> --var name=value ...]');
  }
  const wf = JSON.parse(fs.readFileSync(positionals[0], 'utf-8').replace(/^\uFEFF/, ''));
  if (wf.dryRunOnly && !dryRun) throw new Error('Preview-only example; use --dry-run');
  const python = values.python ?? (process.env.RPA_PYTHON || path.join(repo, 'src-python', '.venv', 'Scripts', 'python.exe'));
  const overrides = Object.create(null);
  for (const kv of values.var || []) {
    const eq = kv.indexOf('=');
    if (eq <= 0) throw new Error('bad --var (expected name=value)');
    overrides[kv.slice(0, eq)] = kv.slice(eq + 1);
  }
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
    const { runWorkflow, getDesktopDrag, validateDragWorkflow } = require(outfile);
    if (typeof runWorkflow !== 'function') throw new Error('bundle did not export runWorkflow');

    if (dragOnly) {
      const count = validateDragWorkflow(wf);
      const run = async (send, runtime) => {
        const requests = [];
        const desktopDrag = getDesktopDrag(async args => {
          const request = { cmd: 'desktop.drag', args };
          requests.push(request);
          request.receipt = await send(args);
          return request.receipt;
        });
        globalThis.window = { electronAPI: { desktopDrag } };
        const result = await runWorkflow(wf, overrides, true);
        if (result.ok && requests.length !== count) throw new Error('Missing desktop.drag request');
        if (dryRun) for (const log of result.logs) log.message = '[预演，未发送输入] ' + log.message;
        return { dryRun, runtime, requests, ...result };
      };
      if (dryRun) return run(async () => ({ success: true, simulated: true }));
      return withDragRuntime(values.runtime, run);
    }

    if (!fs.existsSync(python)) throw new Error('python not found: ' + python);
    bridge = spawn(python, [path.join(repo, 'desktop-agent', 'tests', 'native_workflow_bridge.py')], {
      cwd: repo, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'],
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
        desktopDrag: getDesktopDrag(args => call('desktop.drag', args)),
        desktopKeys: (text) => call('desktop.keys', { text }),
        desktopHotkey: (keys) => call('desktop.hotkey', { keys }),
        desktopClick: (opts) => call('desktop.click', opts || {}),
        desktopScroll: (opts) => call('desktop.scroll', opts || {}),
        process: { start: (opts) => call('process.start', opts || {}) },
      },
    };

    return await runWorkflow(wf, overrides);
  } finally {
    try { bridge?.stdin?.end(); } catch { /* ignore */ }
    try { bridge?.kill(); } catch { /* ignore */ }
    try { fs.unlinkSync(outfile); } catch { /* ignore */ }
  }
}
