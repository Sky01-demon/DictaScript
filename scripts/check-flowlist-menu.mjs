// node scripts/check-flowlist-menu.mjs — 只在本机启动 Vite 编辑器，用合成的 system.log 节点
// 真实点击清单「更多」菜单与画布右键菜单，核对运行范围（不触发任何真实桌面/模型/网络操作）。
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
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
  const edgePath = process.env.EDGE_PATH || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
  const launch = existsSync(edgePath) ? { executablePath: edgePath } : { channel: 'msedge' };
  browser = await chromium.launch({ ...launch, headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const errors = [];
  const external = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', route => {
    const u = route.request().url();
    if (u.startsWith(url)) return route.continue();
    external.push(u);
    return route.abort();
  });
  await page.goto(url);
  await page.evaluate(() => localStorage.setItem('free-rpa.editMode', 'list'));
  await page.reload();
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
  async function chooseFromOpenMenu(label) {
    const item = menu.locator('.ant-dropdown-menu-item').filter({ hasText: label });
    await item.waitFor({ state: 'visible' });
    assert.ok((await item.innerText()).includes(label), `菜单文案应包含「${label}」`);
    await item.click();
    await menu.waitFor({ state: 'hidden' });
  }
  async function choose(label) {
    await row.hover();
    await row.locator('.fl-step__actions button').last().click();
    await chooseFromOpenMenu(label);
  }
  const runAll = () => page.locator('.app-toolbar button.tb-run').click();
  async function check(label, action, expected, skipped = false) {
    await page.evaluate(() => { window.ui().clearLogs(); window.ui().resetRunResults(); window.ui().setRunStatus('idle'); });
    await action();
    await page.waitForFunction(() => ['completed', 'error', 'stopped'].includes(window.ui().runStatus), null, { timeout: 10000 });
    const result = await page.evaluate(() => ({
      status: window.ui().runStatus,
      logs: window.ui().logs.map(l => l.message),
      steps: window.ui().runResults.map(r => r.nodeId).filter(id => id !== 'start').sort(),
    }));
    assert.equal(result.status, 'completed', `${label}: ${result.logs.join('\n')}`);
    assert.deepEqual(result.logs.filter(m => m.startsWith('MARK_')), expected.map(id => 'MARK_' + id), label);
    assert.deepEqual(result.steps, [...expected].sort(), label);
    if (skipped) assert.ok(result.logs.some(m => m.includes('已跳过')), `${label}: 应提示跳过禁用节点`);
    console.log('  ✓', label, JSON.stringify(result.steps));
  }

  await row.waitFor();
  await check('清单：整条执行', runAll, ['a', 'b', 'c']);
  await check('清单：从此处运行', () => choose('从此处运行'), ['b', 'c']);
  await check('清单：仅运行这一步', () => choose('仅运行这一步'), ['b']);
  await choose('禁用（运行时跳过）');
  await row.locator('.fl-step.is-disabled').waitFor();
  await check('清单：已禁用的单步仅跳过，不向下游扩散（onlyNodeId）', () => choose('仅运行这一步'), [], true);
  await check('清单：整条执行跳过禁用步骤', runAll, ['a', 'c'], true);

  await page.evaluate(() => window.loadSteps('linear'));
  await page.getByRole('tab', { name: '画布' }).click();
  await page.locator('.react-flow__node[data-id="b"] .node-card').waitFor();
  await check('画布：右键仅运行此节点', async () => {
    await page.locator('.react-flow__node[data-id="b"] .node-card').click({ button: 'right' });
    await chooseFromOpenMenu('仅运行此节点');
  }, ['b']);
  await check('画布：右键从此处运行', async () => {
    await page.locator('.react-flow__node[data-id="b"] .node-card').click({ button: 'right' });
    await chooseFromOpenMenu('从此处运行');
  }, ['b', 'c']);

  assert.deepEqual(external, [], `不得访问本地 Vite 以外的地址：${external.join(', ')}`);
  assert.deepEqual(errors, [], `页面异常：${errors.join(' | ')}`);
  console.log('FLOWLIST/CANVAS MENU CHECK PASS');
} finally {
  await browser?.close();
  await server.close();
}
