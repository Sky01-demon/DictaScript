// 真实 SchedulerModal + 模拟 electronAPI.scheduler 的持久化失败/正常重试回归。
// 仅在本机启动 Vite，用无头 Edge 与合成任务数据验证创建、更新、切换、删除的
// 失败提示、编辑值保留、列表/开关回滚与成功重试；不启动后端、桌面、网络。
// 运行：node scripts/check-scheduler-persistence.mjs
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { createServer } from 'vite';

const root = fileURLToPath(new URL('../', import.meta.url));
process.chdir(root);

const PERSIST_MESSAGE = '定时任务保存失败，请检查磁盘空间或数据目录权限后重试；原任务设置仍然有效。';

const task = (id, name, extra = {}) => ({
  id,
  name,
  workflowPath: `C:\\mock\\flows\\${id}.rpa.json`,
  type: 'daily',
  time: '09:00',
  weekday: 1,
  enabled: true,
  retryTimes: 0,
  retryIntervalSeconds: 30,
  disableAfterFailures: 0,
  createdAt: '2026-01-01T00:00:00.000Z',
  ...extra,
});

const initialTasks = () => [
  task('t1', '每日备份'),
  task('t2', '周期巡检', { type: 'interval', minutes: 15, enabled: false }),
  task('t3', '待删除任务'),
  task('t4', '失效删除任务'),
  task('t5', '失效切换任务', { enabled: false }),
];

const server = await createServer({
  root,
  server: { host: '127.0.0.1', port: 0, hmr: false },
  logLevel: 'error',
});
let browser;
try {
  await server.listen();
  const localUrl = server.resolvedUrls?.local?.[0];
  if (!localUrl) throw new Error('Vite 未返回本地地址');
  const origin = new URL(localUrl).origin;
  const executablePath = [
    process.env.EDGE_PATH,
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
    'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
    chromium.executablePath(),
  ].find((p) => p && existsSync(p));
  if (!executablePath) throw new Error('未找到 Chromium/Edge；可设置 EDGE_PATH 后重试');
  browser = await chromium.launch({ executablePath, headless: true });

  async function openScheduler(tasks = initialTasks()) {
    const page = await browser.newPage({ viewport: { width: 1280, height: 860 } });
    page.setDefaultTimeout(10000);
    const errors = [];
    const external = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    await page.route('**/*', (route) => {
      const u = route.request().url();
      if (u.startsWith(origin)) return route.continue();
      external.push(u);
      return route.abort();
    });
    await page.addInitScript(({ initial, persistMessage }) => {
      const clone = (v) => JSON.parse(JSON.stringify(v));
      const M = window.__schedMock = {
        tasks: clone(initial),
        calls: [],
        listCalls: 0,
        fail: { create: false, update: false, toggle: false, remove: false },
        listeners: [],
        unhandled: [],
        seq: 0,
      };
      window.addEventListener('unhandledrejection', (e) => {
        const r = e.reason;
        M.unhandled.push(String(r && r.message ? r.message : r));
      });
      const persistError = () => {
        const err = new Error(persistMessage);
        err.code = 'scheduler_persist_failed';
        return err;
      };
      const emitUpdated = () => {
        const snapshot = clone(M.tasks);
        for (const cb of [...M.listeners]) cb(clone(snapshot));
      };
      window.electronAPI = {
        onLog: () => () => {},
        openFile: async () => ({ filePaths: ['C:\\mock\\flows\\demo.rpa.json'] }),
        scheduler: {
          list: async () => {
            M.calls.push({ op: 'list' });
            M.listCalls += 1;
            return clone(M.tasks);
          },
          create: async (payload) => {
            M.calls.push({ op: 'create', payload: clone(payload) });
            if (M.fail.create) {
              M.fail.create = false;
              throw persistError();
            }
            const created = {
              ...clone(payload),
              id: `new-${++M.seq}`,
              createdAt: '2026-01-01T00:00:00.000Z',
            };
            M.tasks.push(created);
            emitUpdated();
            return clone(created);
          },
          update: async (id, patch) => {
            M.calls.push({ op: 'update', id, patch: clone(patch) });
            if (M.fail.update) {
              M.fail.update = false;
              throw persistError();
            }
            const target = M.tasks.find((t) => t.id === id);
            if (!target) return null;
            Object.assign(target, clone(patch), { id });
            emitUpdated();
            return clone(target);
          },
          toggle: async (id, enabled) => {
            M.calls.push({ op: 'toggle', id, enabled: !!enabled });
            if (M.fail.toggle) {
              M.fail.toggle = false;
              throw persistError();
            }
            const target = M.tasks.find((t) => t.id === id);
            if (!target) return null;
            target.enabled = !!enabled;
            emitUpdated();
            return clone(target);
          },
          remove: async (id) => {
            M.calls.push({ op: 'remove', id });
            if (M.fail.remove) {
              M.fail.remove = false;
              throw persistError();
            }
            const index = M.tasks.findIndex((t) => t.id === id);
            if (index < 0) return { success: false, error: '任务不存在' };
            M.tasks.splice(index, 1);
            emitUpdated();
            return { success: true };
          },
          runNow: async () => ({ success: true }),
          logs: async () => ({ runs: [], dir: '' }),
          clearLogs: async () => ({ ok: true, removed: 0 }),
          revealLogs: async () => null,
          readLog: async () => ({ ok: true, content: '' }),
          onUpdated: (cb) => {
            M.listeners.push(cb);
            return () => {
              const i = M.listeners.indexOf(cb);
              if (i >= 0) M.listeners.splice(i, 1);
            };
          },
        },
      };
    }, { initial: tasks, persistMessage: PERSIST_MESSAGE });
    await page.goto(localUrl, { waitUntil: 'domcontentloaded', timeout: 60000 });
    const modal = page.locator('.ant-modal-content').filter({ hasText: '定时任务' });
    await page.locator('.app-toolbar').getByRole('button', { name: '定时任务' }).click();
    await modal.waitFor({ state: 'visible' });
    if (tasks.length > 0) {
      await page.waitForFunction((name) => document.body.innerText.includes(name), tasks[0].name);
      await modal.locator('.ant-switch').first().waitFor();
    }
    return { page, modal, errors, external };
  }

  const snapshot = (page) => page.evaluate(() => {
    const M = window.__schedMock;
    return {
      tasks: JSON.parse(JSON.stringify(M.tasks)),
      calls: JSON.parse(JSON.stringify(M.calls)),
      listCalls: M.listCalls,
      unhandled: [...M.unhandled],
    };
  });
  const rowOf = (modal, name) => modal.locator('div.flex.items-center.gap-3.p-2').filter({ hasText: name }).first();
  const clearMessages = (page) => page.evaluate(() => {
    document.querySelectorAll('.ant-message-notice').forEach((el) => el.remove());
  });
  async function expectMessage(page, kind, pattern) {
    const selector = kind === 'error' ? '.ant-message-error' : '.ant-message-success';
    await page.waitForFunction(({ sel, source, flags }) => {
      const els = [...document.querySelectorAll(sel)];
      const last = els[els.length - 1];
      return !!last && new RegExp(source, flags).test(last.textContent || '');
    }, { sel: selector, source: pattern.source, flags: pattern.flags }, { timeout: 5000 });
    await page.waitForTimeout(100);
    return page.locator(selector).last().innerText();
  }
  async function expectNoSuccess(page) {
    assert.equal(await page.locator('.ant-message-success').count(), 0, '失败操作不得出现成功提示');
  }
  async function assertClean(pageState, label) {
    await pageState.page.waitForTimeout(150);
    const snap = await snapshot(pageState.page);
    assert.deepEqual(snap.unhandled, [], `${label}: 不得有未处理拒绝`);
    assert.deepEqual(pageState.errors, [], `${label}: 页面不得抛错`);
    assert.deepEqual(pageState.external, [], `${label}: 不得访问外部地址`);
  }
  async function removeTask(page, id) {
    await page.evaluate((taskId) => {
      window.__schedMock.tasks = window.__schedMock.tasks.filter((t) => t.id !== taskId);
    }, id);
  }

  let passed = 0;
  let failed = 0;
  async function test(name, fn) {
    try {
      await fn();
      passed++;
      console.log(`  ✓ ${name}`);
    } catch (err) {
      failed++;
      console.log(`  ✗ ${name} -> ${err?.message || err}`);
    }
  }

  await test('创建保存失败保留编辑值、提示错误并刷新，重试成功', async () => {
    const state = await openScheduler();
    const { page, modal } = state;
    try {
      await modal.getByRole('button', { name: '新建定时任务' }).click();
      await modal.getByRole('button', { name: '选择文件' }).click();
      await page.waitForFunction(() => {
        const input = [...document.querySelectorAll('.ant-modal-content input')].find((i) => i.readOnly);
        return !!input && input.value.includes('demo.rpa.json');
      });
      const nameInput = modal.locator('input').first();
      await nameInput.fill('新建任务A');
      const before = await snapshot(page);
      await clearMessages(page);
      await page.evaluate(() => { window.__schedMock.fail.create = true; });
      await modal.getByRole('button', { name: /保\s*存/ }).click();
      await expectMessage(page, 'error', /保存失败: 定时任务保存失败/);
      await expectNoSuccess(page);
      assert.equal(await nameInput.inputValue(), '新建任务A', '保存失败必须保留编辑的任务名称');
      assert.ok(await modal.getByRole('button', { name: /保\s*存/ }).isVisible(), '保存失败应留在编辑态');
      const afterFail = await snapshot(page);
      assert.equal(afterFail.tasks.length, before.tasks.length, '保存失败不得改动任务列表');
      assert.ok(afterFail.listCalls > before.listCalls, '保存失败后应刷新列表对齐原状态');

      await clearMessages(page);
      await modal.getByRole('button', { name: /保\s*存/ }).click();
      await expectMessage(page, 'success', /定时任务已创建/);
      await rowOf(modal, '新建任务A').waitFor();
      const afterOk = await snapshot(page);
      assert.equal(afterOk.tasks.length, before.tasks.length + 1);
      assert.ok(afterOk.tasks.some((t) => t.name === '新建任务A'));
      assert.equal(afterOk.calls.filter((c) => c.op === 'create').length, 2, '失败后重试应正好两次创建调用');
      await assertClean(state, '创建');
    } finally { await page.close(); }
  });

  await test('更新保存失败保留编辑值、提示错误并刷新，重试成功', async () => {
    const state = await openScheduler();
    const { page, modal } = state;
    try {
      await rowOf(modal, '每日备份').locator('button:has(.anticon-edit)').click();
      const nameInput = modal.locator('input').first();
      await nameInput.waitFor();
      await nameInput.fill('每日备份-新');
      const before = await snapshot(page);
      await clearMessages(page);
      await page.evaluate(() => { window.__schedMock.fail.update = true; });
      await modal.getByRole('button', { name: /保\s*存/ }).click();
      await expectMessage(page, 'error', /保存失败: 定时任务保存失败/);
      await expectNoSuccess(page);
      assert.equal(await nameInput.inputValue(), '每日备份-新', '保存失败必须保留编辑值');
      const afterFail = await snapshot(page);
      assert.equal(afterFail.tasks.find((t) => t.id === 't1').name, '每日备份', '保存失败不得改动原任务');
      assert.ok(afterFail.listCalls > before.listCalls, '保存失败后应刷新列表对齐原状态');

      await clearMessages(page);
      await modal.getByRole('button', { name: /保\s*存/ }).click();
      await expectMessage(page, 'success', /定时任务已更新/);
      await rowOf(modal, '每日备份-新').waitFor();
      const afterOk = await snapshot(page);
      assert.equal(afterOk.tasks.find((t) => t.id === 't1').name, '每日备份-新');
      assert.equal(afterOk.calls.filter((c) => c.op === 'update').length, 2);
      await assertClean(state, '更新');
    } finally { await page.close(); }
  });

  await test('更新找不到任务（null）：报错保留编辑，取消后列表对齐', async () => {
    const state = await openScheduler();
    const { page, modal } = state;
    try {
      await rowOf(modal, '每日备份').locator('button:has(.anticon-edit)').click();
      const nameInput = modal.locator('input').first();
      await nameInput.waitFor();
      await nameInput.fill('每日备份-改');
      await removeTask(page, 't1');
      const before = await snapshot(page);
      await clearMessages(page);
      await modal.getByRole('button', { name: /保\s*存/ }).click();
      await expectMessage(page, 'error', /保存失败: 任务不存在或已被删除/);
      await expectNoSuccess(page);
      assert.equal(await nameInput.inputValue(), '每日备份-改', '更新返回 null 时必须保留编辑值');
      assert.ok(await modal.getByRole('button', { name: /保\s*存/ }).isVisible());
      const afterFail = await snapshot(page);
      assert.ok(afterFail.listCalls > before.listCalls, '更新返回 null 后应刷新列表');
      await clearMessages(page);
      await modal.getByRole('button', { name: /取\s*消/ }).click();
      await modal.getByRole('button', { name: '新建定时任务' }).waitFor();
      await page.waitForFunction(() => ![...document.querySelectorAll('.ant-modal-content div.flex.items-center.gap-3.p-2')]
        .some((el) => el.textContent.includes('每日备份')));
      await assertClean(state, '更新 null');
    } finally { await page.close(); }
  });

  await test('切换失败回滚开关并刷新，重试成功', async () => {
    const state = await openScheduler();
    const { page, modal } = state;
    try {
      const row = rowOf(modal, '周期巡检');
      const sw = row.locator('.ant-switch');
      assert.equal(await sw.getAttribute('aria-checked'), 'false');
      const before = await snapshot(page);
      await clearMessages(page);
      await page.evaluate(() => { window.__schedMock.fail.toggle = true; });
      await sw.click();
      await expectMessage(page, 'error', /切换失败: 定时任务保存失败/);
      await expectNoSuccess(page);
      assert.equal(await sw.getAttribute('aria-checked'), 'false', '切换失败后开关必须回到原状态');
      const afterFail = await snapshot(page);
      assert.equal(afterFail.tasks.find((t) => t.id === 't2').enabled, false);
      assert.ok(afterFail.listCalls > before.listCalls, '切换失败后应刷新列表对齐原状态');

      await clearMessages(page);
      await sw.click();
      await page.waitForFunction(() => {
        const rows = [...document.querySelectorAll('.ant-modal-content div.flex.items-center.gap-3.p-2')];
        const target = rows.find((el) => el.textContent.includes('周期巡检'));
        return target?.querySelector('.ant-switch')?.getAttribute('aria-checked') === 'true';
      });
      const afterOk = await snapshot(page);
      assert.equal(afterOk.tasks.find((t) => t.id === 't2').enabled, true);
      assert.equal(afterOk.calls.filter((c) => c.op === 'toggle').length, 2);
      await assertClean(state, '切换');
    } finally { await page.close(); }
  });

  await test('切换找不到任务（null）：报错并刷新移除陈旧开关', async () => {
    const state = await openScheduler();
    const { page, modal } = state;
    try {
      const row = rowOf(modal, '周期巡检');
      const sw = row.locator('.ant-switch');
      await removeTask(page, 't2');
      const before = await snapshot(page);
      await clearMessages(page);
      await sw.click();
      await expectMessage(page, 'error', /切换失败: 任务不存在或已被删除/);
      await expectNoSuccess(page);
      const afterFail = await snapshot(page);
      assert.ok(afterFail.listCalls > before.listCalls, '切换返回 null 后应刷新列表');
      await page.waitForFunction(() => ![...document.querySelectorAll('.ant-modal-content div.flex.items-center.gap-3.p-2')]
        .some((el) => el.textContent.includes('周期巡检')));
      await assertClean(state, '切换 null');
    } finally { await page.close(); }
  });

  await test('删除异常保留任务并提示错误，重试成功', async () => {
    const state = await openScheduler();
    const { page, modal } = state;
    try {
      const row = rowOf(modal, '待删除任务');
      const before = await snapshot(page);
      await clearMessages(page);
      await page.evaluate(() => { window.__schedMock.fail.remove = true; });
      await row.locator('button:has(.anticon-delete)').click();
      await expectMessage(page, 'error', /删除失败: 定时任务保存失败/);
      await expectNoSuccess(page);
      assert.ok(await rowOf(modal, '待删除任务').isVisible(), '删除失败后任务应保留在列表');
      const afterFail = await snapshot(page);
      assert.ok(afterFail.tasks.some((t) => t.id === 't3'), '删除失败后不得从数据中移除任务');
      assert.ok(afterFail.listCalls > before.listCalls, '删除失败后应刷新列表对齐原状态');

      await clearMessages(page);
      await rowOf(modal, '待删除任务').locator('button:has(.anticon-delete)').click();
      await expectMessage(page, 'success', /已删除/);
      await page.waitForFunction(() => ![...document.querySelectorAll('.ant-modal-content div.flex.items-center.gap-3.p-2')]
        .some((el) => el.textContent.includes('待删除任务')));
      const afterOk = await snapshot(page);
      assert.ok(!afterOk.tasks.some((t) => t.id === 't3'));
      assert.equal(afterOk.calls.filter((c) => c.op === 'remove').length, 2);
      await assertClean(state, '删除');
    } finally { await page.close(); }
  });

  await test('删除返回 {success:false}：报错不假成功并刷新对齐', async () => {
    const state = await openScheduler();
    const { page, modal } = state;
    try {
      const row = rowOf(modal, '失效删除任务');
      await removeTask(page, 't4');
      const before = await snapshot(page);
      await clearMessages(page);
      await row.locator('button:has(.anticon-delete)').click();
      await expectMessage(page, 'error', /删除失败: 任务不存在/);
      await expectNoSuccess(page);
      const afterFail = await snapshot(page);
      assert.ok(afterFail.listCalls > before.listCalls, '删除返回失败后应刷新列表');
      await page.waitForFunction(() => ![...document.querySelectorAll('.ant-modal-content div.flex.items-center.gap-3.p-2')]
        .some((el) => el.textContent.includes('失效删除任务')));
      assert.ok(!afterFail.tasks.some((t) => t.id === 't4'));
      await assertClean(state, '删除 false');
    } finally { await page.close(); }
  });

  console.log(`\n结果: ${passed} 通过, ${failed} 失败`);
  process.exitCode = failed ? 1 : 0;
} finally {
  try { await browser?.close(); } catch { /* ignore */ }
  await server.close();
}
