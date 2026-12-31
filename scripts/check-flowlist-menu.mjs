// node scripts/check-flowlist-menu.mjs — 只在本机加载编辑器，用日志节点验证菜单到引擎的执行范围。
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { createServer } from 'vite';

const root = fileURLToPath(new URL('../', import.meta.url));
// Tailwind 按当前目录查找项目配置。
process.chdir(root);
const server = await createServer({ root, server: { host: '127.0.0.1', port: 0, hmr: false }, logLevel: 'error' });
let browser;
try {
  await server.listen();
  const url = server.resolvedUrls.local[0];
  const launch = process.env.EDGE_PATH ? { executablePath: process.env.EDGE_PATH }
    : process.platform === 'win32' ? { channel: 'msedge' } : {};
  browser = await chromium.launch({ ...launch, headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', route => route.request().url().startsWith(url) ? route.continue() : route.abort());
  await page.addInitScript(() => localStorage.setItem('free-rpa.editMode', 'list'));
  await page.goto(url);
  await page.locator('.fl-scroll').waitFor();
  await page.evaluate(async () => {
    const { useWorkflowStore } = await import('/src/store/workflow-store.ts');
    const { useUIStore } = await import('/src/store/ui-store.ts');
    window.ui = useUIStore.getState;
    window.loadSteps = (mode) => {
      const loop = mode !== 'linear';
      const ids = loop ? ['start', 'loop', 'body', ...(mode === 'done' ? ['after'] : [])] : ['start', 'a', 'b', 'c'];
      const nodes = ids.map((id, i) => ({
        id, type: i === 0 ? 'startEnd' : 'base', position: { x: 100, y: i * 110 },
        data: { label: id, disabled: id === 'loop', outputs: {},
          activityType: i === 0 ? 'start' : id === 'loop' ? 'flow.for' : 'system.log',
          config: id === 'loop' ? { count: '2' } : { message: 'MARK_' + id } },
      }));
      const edges = ids.slice(1).map((target, i) => ({
        id: 'edge-' + i, source: loop && i > 0 ? 'loop' : ids[i], target,
        sourceHandle: target === 'body' ? 'loop' : target === 'after' ? 'done' : 'default',
      }));
      if (!useWorkflowStore.getState().loadWorkflow(JSON.stringify({ nodes, edges, name: '菜单回归' }))) throw Error('无法加载合成流程');
    };
    window.loadSteps('linear');
  });

  const row = page.locator('.fl-step-wrap[data-step="b"]');
  const menu = page.locator('.ant-dropdown:not(.ant-dropdown-hidden)');
  async function choose(label) {
    await row.hover();
    await row.locator('.fl-step__actions button').last().click();
    await menu.locator('.ant-dropdown-menu-item').filter({ hasText: label }).click();
    await menu.waitFor({ state: 'hidden' });
  }
  const runAll = () => page.locator('.app-toolbar button.tb-run').click();
  async function check(label, action, expected, skipped = false) {
    await page.evaluate(() => { ui().clearLogs(); ui().resetRunResults(); ui().setRunStatus('idle'); });
    await action();
    await page.waitForFunction(() => ['completed', 'error', 'stopped'].includes(ui().runStatus), null, { timeout: 10000 });
    const result = await page.evaluate(() => ({
      status: ui().runStatus,
      logs: ui().logs.map(l => l.message),
      steps: ui().runResults.map(r => r.nodeId).filter(id => id !== 'start').sort(),
    }));
    assert.equal(result.status, 'completed', result.logs.join('\n'));
    assert.deepEqual(result.logs.filter(m => m.startsWith('MARK_')), expected.map(id => 'MARK_' + id), label);
    assert.deepEqual(result.steps, [...expected].sort(), label);
    if (skipped) assert.ok(result.logs.some(m => m.includes('已跳过')), label);
    console.log('PASS', label, result.steps);
  }
  await row.waitFor();
  await check('整条执行', runAll, ['a', 'b', 'c']);
  await check('仅运行这一步', () => choose('仅运行这一步'), ['b']);
  await check('从此处运行', () => choose('从此处运行'), ['b', 'c']);
  await choose('禁用（运行时跳过）');
  await row.locator('.is-disabled').first().waitFor();
  await check('已禁用的单步', () => choose('仅运行这一步'), [], true);
  await check('整条执行跳过禁用步骤', runAll, ['a', 'c'], true);
  await page.evaluate(() => window.loadSteps('linear'));
  await page.getByRole('tab', { name: '画布' }).click();
  await check('画布右键仅运行此节点', async () => {
    await page.locator('.react-flow__node[data-id="b"] .node-card').click({ button: 'right' });
    await menu.locator('.ant-dropdown-menu-item').filter({ hasText: '仅运行此节点' }).click();
  }, ['b']);
  assert.deepEqual(errors, []);
} finally {
  await browser?.close();
  await server.close();
}
