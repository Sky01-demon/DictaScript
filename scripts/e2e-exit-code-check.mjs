// 离线沙箱测试 scripts/e2e-python.cjs 的失败退出码契约（不启动真实子进程、不联网）。
// 运行：node scripts/e2e-exit-code-check.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import { EventEmitter } from 'node:events';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const targetPath = fileURLToPath(new URL('./e2e-python.cjs', import.meta.url));
const realRequire = createRequire(targetPath);
const code = fs.readFileSync(targetPath, 'utf-8');

function runScenario({ injectUnhandled = false }) {
  return new Promise(async (resolve, reject) => {
    const handlers = {};
    let exitCode;
    let vnow = 1_700_000_000_000;
    const fakeDateNow = () => { vnow += 500; return vnow; };

    class FakeReq extends EventEmitter {
      destroy(err) { if (err) queueMicrotask(() => this.emit('error', err)); }
      setTimeout() { return this; }
    }
    const httpStub = {
      get: () => {
        const r = new FakeReq();
        queueMicrotask(() => r.emit('error', new Error('ECONNREFUSED sandbox')));
        return r;
      },
    };
    const netStub = {
      connect: () => {
        const s = new FakeReq();
        s.destroy = () => {};
        queueMicrotask(() => s.emit('error', new Error('ECONNREFUSED sandbox')));
        return s;
      },
    };
    const childStub = {
      spawn: () => {
        const c = new EventEmitter();
        c.stdout = new EventEmitter();
        c.stderr = new EventEmitter();
        c.unref = () => {};
        c.kill = () => true;
        c.pid = 99999;
        return c;
      },
      execFileSync: () => Buffer.from(''),
      spawnSync: () => ({ status: 0, stdout: '' }),
    };
    const fsStub = Object.create(fs);
    fsStub.rmSync = () => {};
    fsStub.mkdirSync = () => {};
    fsStub.existsSync = () => false;
    fsStub.writeFileSync = () => {};
    fsStub.appendFileSync = () => {};
    fsStub.writeSync = () => 0;

    const procShim = {
      env: { FREE_RPA_EXE: 'C:/fake/Free-RPA.exe', FREE_RPA_PY_PORT: '19427' },
      argv: ['node', 'e2e-python.cjs'],
      platform: 'win32',
      pid: 12345,
      on: (ev, cb) => { (handlers[ev] = handlers[ev] || []).push(cb); },
      off: () => {},
      exit: (code) => { exitCode = code; },
    };

    const customRequire = (id) => {
      if (id === 'http' || id === 'node:http') return httpStub;
      if (id === 'net' || id === 'node:net') return netStub;
      if (id === 'child_process' || id === 'node:child_process') return childStub;
      if (id === 'fs' || id === 'node:fs') return fsStub;
      if (id === './e2e-common.cjs') return { resolveExe: () => 'C:/fake/Free-RPA.exe' };
      return realRequire(id);
    };

    const sandbox = {
      require: customRequire,
      process: procShim,
      console: { log: () => {}, error: () => {}, warn: () => {} },
      setTimeout: (fn, _ms, ...args) => setTimeout(fn, 0, ...args),
      clearTimeout,
      setInterval: () => 1,
      clearInterval: () => {},
      queueMicrotask,
      Buffer,
      Date: class extends Date { static now() { return fakeDateNow(); } },
      WebSocket: class { constructor() { setTimeout(() => this.onerror && this.onerror(new Error('no ws')), 0); } close() {} },
    };
    vm.createContext(sandbox);
    try {
      vm.runInContext(code, sandbox, { filename: 'e2e-python.cjs' });
    } catch (e) {
      return reject(e);
    }
    if (injectUnhandled) {
      setTimeout(() => {
        try {
          for (const cb of handlers['uncaughtException'] || []) cb(new Error('simulated uncaught child error'));
          for (const cb of handlers['unhandledRejection'] || []) cb(new Error('simulated unhandled rejection'));
        } catch { /* handlers may exit/rethrow */ }
      }, 20);
    }
    const t0 = Date.now();
    while (exitCode === undefined && Date.now() - t0 < 8000) {
      await new Promise(r => setTimeout(r, 25));
    }
    resolve(exitCode);
  });
}

let passed = 0, failed = 0;
function check(name, cond, detail = '') {
  if (cond) { passed++; console.log(`  ✓ ${name}`); }
  else { failed++; console.log(`  ✗ ${name}${detail ? ' -> ' + detail : ''}`); }
}

const c1 = await runScenario({ injectUnhandled: false });
check('打包版渲染进程未就绪提前返回时以非零码退出（不假绿）', typeof c1 === 'number' && c1 !== 0, `exitCode=${c1}`);

const c2 = await runScenario({ injectUnhandled: true });
check('运行中 uncaughtException / unhandledRejection 后最终退出码非零', typeof c2 === 'number' && c2 !== 0, `exitCode=${c2}`);

console.log(`\n结果: ${passed} 通过, ${failed} 失败`);
process.exit(failed === 0 ? 0 : 1);
