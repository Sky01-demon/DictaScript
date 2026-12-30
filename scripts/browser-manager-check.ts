// Offline regression checks for BrowserManager — no real browser, window, network or profile dir.
const Module = require('node:module');
const assert = require('node:assert/strict');

import { browserManager } from '../electron/browser-manager';

const sleep = (ms: number) => new Promise(r => setTimeout(r, ms));

class FakePage {
  handlers: Record<string, Function[]> = {};
  urlValue: string;
  constructor(public ctx: any, url = 'about:blank') { this.urlValue = url; }
  on(ev: string, cb: Function) { (this.handlers[ev] = this.handlers[ev] || []).push(cb); }
  emit(ev: string) { for (const cb of this.handlers[ev] || []) cb(); }
  url() { return this.urlValue; }
  async goto(u: string) { this.urlValue = u; }
  async title() { return 'FakeTitle'; }
  mainFrame() { return null; }
  locator() { return { nth: () => ({ click: async () => {}, fill: async () => {} }) }; }
}

class FakeContext {
  handlers: Record<string, Function[]> = {};
  pagesList: FakePage[] = [];
  closed = false;
  closeDelayMs = 0;
  constructor(public dir: string) {}
  browser() { return null; }
  on(ev: string, cb: Function) { (this.handlers[ev] = this.handlers[ev] || []).push(cb); }
  serviceWorkers() {
    return [{ url: () => 'chrome-extension://app-test/sw.js', evaluate: async (fn: any) => fn() }];
  }
  async newPage() {
    const p = new FakePage(this);
    this.pagesList.push(p);
    return p;
  }
  async close() {
    if (this.closed) return;
    this.closed = true;
    const notify = () => { for (const p of this.pagesList) p.emit('close'); };
    if (this.closeDelayMs > 0) setTimeout(notify, this.closeDelayMs);
    else notify();
    for (const cb of this.handlers['close'] || []) cb();
  }
}

class FakeBrowser {
  handlers: Record<string, Function[]> = {};
  ctx: FakeContext;
  closed = false;
  constructor(public dir: string) { this.ctx = new FakeContext(dir); }
  isConnected() { return !this.closed; }
  contexts() { return [this.ctx]; }
  async newContext() { return this.ctx; }
  on(ev: string, cb: Function) { (this.handlers[ev] = this.handlers[ev] || []).push(cb); }
  async close() {
    if (this.closed) return;
    this.closed = true;
    await this.ctx.close();
    for (const cb of this.handlers['disconnected'] || []) cb();
  }
}

(globalThis as any).chrome = {
  storage: { local: { set: async () => {}, get: async () => ({ rpaManaged: true }) } },
};

const state = { persistentContexts: [] as FakeContext[], browsers: [] as FakeBrowser[] };
const mockPw = {
  chromium: {
    launchPersistentContext: async (dir: string) => {
      const c = new FakeContext(dir);
      state.persistentContexts.push(c);
      return c;
    },
    launch: async () => {
      const b = new FakeBrowser('');
      state.browsers.push(b);
      return b;
    },
    connectOverCDP: async () => {
      const b = new FakeBrowser('cdp');
      state.browsers.push(b);
      return b;
    },
  },
};

const origLoad = (Module as any)._load;
(Module as any)._load = function (req: string, ...rest: any[]) {
  if (req === 'playwright') return mockPw;
  return origLoad.call(this, req, ...rest);
};

function resetManager() {
  const bm: any = browserManager;
  bm.pages.clear();
  bm.extBrowsers.clear();
  bm.extProfile.clear();
  bm.activeId = null;
  bm.nextId = 1;
  state.persistentContexts.length = 0;
  state.browsers.length = 0;
}

const tests: Array<[string, () => Promise<void>]> = [];
function test(name: string, fn: () => Promise<void>) { tests.push([name, fn]); }

test('非独立目录 launch 对照：同类型复用 Browser 且不受持久化改动影响', async () => {
  resetManager();
  const r1 = await browserManager.openPage('https://a.example', 'chrome');
  assert.ok(r1.pageId);
  const r2 = await browserManager.openPage('https://b.example', 'chrome');
  assert.ok(r2.pageId && r2.pageId !== r1.pageId);
  assert.equal(state.browsers.length, 1);
  assert.equal(browserManager.getActivePage()?.pageId, r2.pageId);
});

test('独立用户目录首次/复用打开成功，markManagedPicker 也能读取持久化上下文', async () => {
  resetManager();
  const r1 = await browserManager.openPage('https://a.example', 'chrome', { userDataDir: '/fake/profile-a' });
  assert.ok(r1.pageId);
  assert.equal(state.persistentContexts.length, 1);
  assert.equal(state.persistentContexts[0].closed, false);

  const r2 = await browserManager.openPage('https://b.example', 'chrome', { userDataDir: '/fake/profile-a' });
  assert.ok(r2.pageId && r2.pageId !== r1.pageId);
  assert.equal(state.persistentContexts.length, 1, '同用户目录应复用同一持久化上下文');

  const marked = await browserManager.markManagedPicker('chrome', 'app-test');
  assert.equal(marked, true, '持久化 BrowserContext 下 markManagedPicker 应直接取该 Context');
});

test('换目录后旧标签页迟到的 close 不得关闭新实例或删新映射', async () => {
  resetManager();
  await browserManager.openPage('https://a.example', 'chrome', { userDataDir: '/fake/profile-a' });
  state.persistentContexts[0].closeDelayMs = 30;
  const r2 = await browserManager.openPage('https://b.example', 'chrome', { userDataDir: '/fake/profile-b' });
  assert.ok(r2.pageId);
  assert.equal(state.persistentContexts.length, 2);
  await sleep(80);
  assert.equal(state.persistentContexts[1].closed, false, '旧页迟到的 close 关掉了新浏览器');
  assert.equal(browserManager.getActivePage()?.pageId, r2.pageId, '新网页对象不应被旧页 close 回调清掉');
});

test('关闭自己最后一个标签页仍会正常回收对应浏览器句柄', async () => {
  resetManager();
  await browserManager.openPage('https://a.example', 'chrome');
  assert.equal(state.browsers.length, 1);
  state.browsers[0].ctx.pagesList[0].emit('close');
  await sleep(20);
  assert.equal(state.browsers[0].closed, true, '最后一个受管标签页关闭后应关闭对应浏览器');
  assert.equal(browserManager.getActivePage(), null);
});

test('持久化上下文外部关闭后，再次打开会启动新上下文而非复用已死句柄', async () => {
  resetManager();
  await browserManager.openPage('https://a.example', 'chrome', { userDataDir: '/fake/profile-a' });
  await state.persistentContexts[0].close();
  const r2 = await browserManager.openPage('https://b.example', 'chrome', { userDataDir: '/fake/profile-a' });
  assert.ok(r2.pageId);
  assert.equal(state.persistentContexts.length, 2, '已关闭的持久化上下文不应被当作仍连接而复用');
  assert.equal(state.persistentContexts[1].closed, false);
});

test('内置窗口 waitForLoad 等待目标 readyState 并在超时返回 success:false', async () => {
  resetManager();
  const bm: any = browserManager;
  let ready = 'loading';
  bm.pages.set('int1', {
    id: 'int1', kind: 'internal', url: 'https://example.test', title: '',
    window: { webContents: { executeJavaScript: async (code: string) => String(code).startsWith('({') ? { readyState: ready, resCount: 0 } : ready } },
  });
  const t0 = Date.now();
  const p = bm.waitForLoad('int1', 'load', 1000);
  setTimeout(() => { ready = 'complete'; }, 150);
  const r1 = await p;
  assert.equal(r1.success, true);
  assert.ok(Date.now() - t0 >= 120, `应等待 readyState 变为 complete（实际仅 ${Date.now() - t0}ms）`);

  ready = 'interactive';
  const rInter = await bm.waitForLoad('int1', 'domcontentloaded', 300);
  assert.equal(rInter.success, true, 'domcontentloaded 在 interactive 阶段即满足');

  ready = 'loading';
  const r2 = await bm.waitForLoad('int1', 'domcontentloaded', 250);
  assert.equal(r2.success, false, '超时仍未达到 readyState 不应返回成功');
  assert.ok(r2.error && r2.error.includes('超时'), '超时结果应带有明确原因');
});

test('downloadFile 触发阶段抛错时不产生未处理 Promise 拒绝并返回 success:false', async () => {
  resetManager();
  const bm: any = browserManager;
  const unhandled: any[] = [];
  const onUnh = (reason: any) => { unhandled.push(reason); };
  process.on('unhandledRejection', onUnh);
  try {
    bm.pages.set('ext1', {
      id: 'ext1', kind: 'chrome', url: 'https://example.test', title: '',
      page: {
        on: () => {},
        waitForEvent: () => new Promise((_, rej) => setTimeout(() => rej(new Error('Timeout waiting for download')), 120)),
      },
      browser: null,
    });
    bm.resolveScope = async () => { throw new Error('未找到 iframe #missing'); };
    const res = await bm.downloadFile('ext1', { triggerSelector: '#dl', savePath: '/tmp/dl-test/out.bin', timeoutSec: 1 });
    await sleep(250);
    assert.equal(unhandled.length, 0, `出现未处理 Promise 拒绝: ${String(unhandled[0])}`);
    assert.equal(res.success, false);
    assert.ok(String(res.error || '').includes('iframe'), `错误信息应透传触发阶段原因：${res.error}`);
  } finally {
    process.off('unhandledRejection', onUnh);
  }
});

async function main() {
  let passed = 0;
  let failed = 0;
  for (const [name, fn] of tests) {
    try {
      await fn();
      console.log(`  ✓ ${name}`);
      passed++;
    } catch (e: any) {
      console.log(`  ✗ ${name} -> ${e?.message || e}`);
      failed++;
    }
  }
  console.log(`\n结果: ${passed} 通过, ${failed} 失败`);
  if (failed > 0) process.exit(1);
}

main().catch((e) => { console.error('browser-manager-check 执行异常:', e); process.exit(2); });
