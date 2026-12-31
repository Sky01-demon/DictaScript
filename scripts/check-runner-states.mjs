// 真实 FlowRunner + Tauri bridge 的终态回归：成功 / 普通失败 / 用户停止。
// 使用 Vite 与无头 Edge，仅 mock Tauri 的 native invoke；不启动后端、真实浏览器或网络请求。
// 运行：node scripts/check-runner-states.mjs
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { createServer } from 'vite';

const root = fileURLToPath(new URL('../', import.meta.url));
process.chdir(root);

const node = (id, activityType, config = {}) => ({
  id, type: 'base', position: { x: 400, y: 0 },
  data: { label: id, activityType, config },
});
const edge = (source, target) => ({ id: `${source}->${target}`, source, target });
const flow = (nodes, edges) => ({
  nodes: [node('start', 'start'), ...nodes, node('end', 'flow.end')],
  edges: [edge('start', nodes[0].id), ...edges, edge(nodes[nodes.length - 1].id, 'end')],
  variables: [],
  elements: [],
});

const successFlow = flow([node('log', 'system.log', { message: 'RUNNER_OK' })], []);
const failureFlow = flow([node('boom', 'test.boom', { failOnError: true })], []);
const cancelFlow = flow([
  node('wait', 'flow.wait', { duration: 15000 }),
  node('done', 'system.log', { message: 'MARK_DONE' }),
], [edge('wait', 'done')]);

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
  const pageUrl = new URL('?autorun=1', localUrl).href;
  const executablePath = [
    process.env.EDGE_PATH,
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
    'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
    chromium.executablePath(),
  ].find((p) => p && existsSync(p));
  if (!executablePath) throw new Error('未找到 Chromium/Edge；可设置 EDGE_PATH 后重试');
  browser = await chromium.launch({ executablePath, headless: true });

  async function openRunner(runFlow) {
    const page = await browser.newPage({ viewport: { width: 1100, height: 720 } });
    page.setDefaultTimeout(30000);
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    await page.addInitScript((runnerInfo) => {
      const bucket = window.__runnerTest = { finished: [], logs: [], calls: [] };
      window.__TAURI__ = {
        core: {
          invoke: async (cmd, args) => {
            bucket.calls.push(cmd);
            if (cmd === 'runner_mode') return true;
            if (cmd === 'runner_info') return runnerInfo;
            if (cmd === 'robot_log') {
              bucket.logs.push(String(args?.opts?.line ?? ''));
              return null;
            }
            if (cmd === 'robot_finished') {
              bucket.finished.push(args?.opts || {});
              return null;
            }
            return null;
          },
        },
      };
    }, {
      mode: 'robot',
      file: 'mock.robot.json',
      title: 'RunnerTest',
      workflowJson: JSON.stringify(runFlow),
      autoClose: false,
      exeDir: 'C:/mock',
      appVersion: '0.9.0-test',
    });
    try {
      await page.goto(pageUrl, { waitUntil: 'domcontentloaded', timeout: 60000 });
    } catch (err) {
      await page.close();
      throw err;
    }
    return { page, errors };
  }

  async function waitForFinished(page) {
    await page.waitForFunction(() => (window.__runnerTest?.finished?.length || 0) > 0);
    // 给可能的重复收尾留出时间，再确认终态只上报了一次。
    await page.waitForTimeout(200);
    return page.evaluate(() => ({
      finished: window.__runnerTest.finished,
      logs: window.__runnerTest.logs,
      text: document.body.innerText,
    }));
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

  await test('正常完成：只上报一次成功，状态与日志一致', async () => {
    const { page, errors } = await openRunner(successFlow);
    try {
      const state = await waitForFinished(page);
      assert.equal(state.finished.length, 1, JSON.stringify(state.finished));
      assert.equal(state.finished[0].success, true);
      assert.ok(!state.finished[0].cancelled, '正常完成不应标记为取消');
      assert.match(state.text, /运行成功/);
      assert.ok(state.logs.some((line) => line.includes('RUNNER_OK')), state.logs.join('\n'));
      assert.deepEqual(errors, []);
    } finally { await page.close(); }
  });

  await test('普通失败：只上报一次失败，不标记为取消', async () => {
    const { page, errors } = await openRunner(failureFlow);
    try {
      const state = await waitForFinished(page);
      assert.equal(state.finished.length, 1, JSON.stringify(state.finished));
      assert.equal(state.finished[0].success, false);
      assert.ok(!state.finished[0].cancelled, '普通失败不应标记为取消');
      assert.match(String(state.finished[0].message || ''), /失败/);
      assert.match(state.text, /运行失败/);
      assert.deepEqual(errors, []);
    } finally { await page.close(); }
  });

  await test('用户停止：只上报一次取消，不执行后续节点且不报告成功', async () => {
    const { page, errors } = await openRunner(cancelFlow);
    try {
      await page.waitForFunction(() => (window.__runnerTest?.logs || []).some((line) => line.includes('等待 15000ms')));
      await page.locator('button', { hasText: '停止' }).click();
      const state = await waitForFinished(page);
      assert.equal(state.finished.length, 1, JSON.stringify(state.finished));
      assert.equal(state.finished[0].success, false);
      assert.equal(state.finished[0].cancelled, true);
      assert.match(String(state.finished[0].message || ''), /停止/);
      assert.match(state.text, /运行已停止/);
      assert.ok(!state.text.includes('运行成功'), '停止后窗口不能显示运行成功');
      assert.ok(!state.logs.some((line) => line.includes('MARK_DONE')), '停止后仍执行了后续日志节点');
      assert.ok(state.logs.some((line) => line.includes('流程已停止') || line.includes('运行已停止')), state.logs.join('\n'));
      assert.deepEqual(errors, []);
    } finally { await page.close(); }
  });

  console.log(`\n结果: ${passed} 通过, ${failed} 失败`);
  process.exitCode = failed ? 1 : 0;
} finally {
  try { await browser?.close(); } catch { /* ignore */ }
  await server.close();
}
