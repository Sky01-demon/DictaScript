// 主编辑器 UI 回归：窄窗口/宽侧栏下标题栏与页签布局、画布框选与批量删除。
// 使用 Vite 开发服务器 + 无头 Edge；只 mock Tauri native invoke，不操作真实桌面或工作流文件。
// 运行：node scripts/check-editor-ui.mjs
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { createServer } from 'vite';

const root = fileURLToPath(new URL('../', import.meta.url));
process.chdir(root);

const edge = [
  process.env.EDGE_PATH,
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
  chromium.executablePath(),
].find((p) => p && existsSync(p));

const server = await createServer({
  root,
  server: { host: '127.0.0.1', port: 0, hmr: false },
  logLevel: 'error',
});
let browser;
let passed = 0;
let failed = 0;

try {
  await server.listen();
  const localUrl = server.resolvedUrls?.local?.[0];
  if (!localUrl) throw new Error('Vite 未返回本地地址');
  const pageUrl = new URL('/', localUrl).href;
  if (!edge) throw new Error('未找到 Chromium/Edge；可设置 EDGE_PATH 后重试');
  browser = await chromium.launch({ executablePath: edge, headless: true });

  async function openApp() {
    const page = await browser.newPage({ viewport: { width: 1500, height: 940 } });
    page.setDefaultTimeout(20000);
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    await page.addInitScript(() => {
      window.__TAURI__ = {
        core: {
          invoke: async (cmd, args, opts) => {
            if (cmd === 'runner_mode') return false;
            if (cmd === 'plugin:py-runtime|invoke') {
              const pyCmd = opts?.headers?.['x-py-cmd'];
              if (pyCmd === 'scheduler.pollEvents' || pyCmd === 'browser.pollEvents') {
                return { events: [], nextSince: 0 };
              }
              return {};
            }
            return null;
          },
        },
      };
    });
    await page.goto(pageUrl, { waitUntil: 'domcontentloaded', timeout: 60000 });
    await page.waitForSelector('.app-toolbar', { timeout: 30000 });
    await page.waitForTimeout(700);
    return { page, errors };
  }

  const test = async (name, fn) => {
    try {
      await fn();
      passed++;
      console.log(`  ✓ ${name}`);
    } catch (err) {
      failed++;
      console.log(`  ✗ ${name} -> ${err?.message || err}`);
    }
  };

  await test('长流程名下 1100–1500px：窗口按钮始终在视口内且主工具区不被裁切', async () => {
    const { page, errors } = await openApp();
    try {
      await page.evaluate(async () => {
        const wf = await import('/src/store/workflow-store.ts');
        wf.useWorkflowStore.getState().updateWorkflowName('微信自动回复助手机器人');
      });
      for (const width of [1500, 1481, 1480, 1401, 1400, 1366, 1300, 1280, 1200, 1100]) {
        await page.setViewportSize({ width, height: 900 });
        await page.waitForTimeout(180);
        const m = await page.evaluate(() => {
          const tb = document.querySelector('.app-toolbar');
          const main = document.querySelector('.app-toolbar__main');
          const controls = document.querySelector('.tb-window-controls');
          const r = controls?.getBoundingClientRect();
          return {
            controls: r ? { left: r.left, right: r.right } : null,
            mainOverflow: !!main && main.scrollWidth > main.clientWidth + 1,
            toolbarOverflow: tb.scrollWidth > tb.clientWidth + 1,
            labelsVisible: [...document.querySelectorAll('.tb-label-optional')].filter((el) => getComputedStyle(el).display !== 'none').length,
          };
        });
        assert.ok(m.controls, `宽度 ${width}：窗口按钮未渲染`);
        assert.ok(m.controls.left >= 0 && m.controls.right <= width + 1,
          `宽度 ${width}：窗口按钮被挤出视口 ${JSON.stringify(m.controls)}`);
        assert.equal(m.mainOverflow, false, `宽度 ${width}：工具栏主区域发生裁切`);
        assert.equal(m.toolbarOverflow, false, `宽度 ${width}：工具栏溢出`);
      }
      assert.deepEqual(errors, []);
    } finally { await page.close(); }
  });

  await test('宽侧栏挤窄编辑区：页签不竖排/不叠字，状态栏保持单行，窗口按钮仍可见', async () => {
    const { page, errors } = await openApp();
    try {
      await page.setViewportSize({ width: 1274, height: 1523 });
      await page.evaluate(async () => {
        const wf = await import('/src/store/workflow-store.ts');
        const ui = await import('/src/store/ui-store.ts');
        wf.useWorkflowStore.getState().updateWorkflowName('微信自动回复助手机器人');
        wf.useWorkflowStore.getState().selectNode('start');
        ui.useUIStore.setState({ rightPanelWidth: 463 });
      });
      await page.waitForTimeout(350);
      const splitter = page.locator('.side-panel .cursor-col-resize').first();
      const box = await splitter.boundingBox();
      assert.ok(box, '左面板拖拽分隔条不可见');
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
      await page.mouse.down();
      await page.mouse.move(box.x + box.width / 2 + 122, box.y + box.height / 2, { steps: 8 });
      await page.mouse.up();
      await page.waitForTimeout(350);

      const m = await page.evaluate(() => {
        const tabs = [...document.querySelectorAll('.rpa-tab, .rpa-seg__btn')]
          .filter((el) => el.getBoundingClientRect().width > 0)
          .map((el) => ({
            text: (el.textContent || '').trim().replace(/\s+/g, ' '),
            whiteSpace: getComputedStyle(el).whiteSpace,
            clientHeight: el.clientHeight,
            scrollHeight: el.scrollHeight,
          }));
        const controls = document.querySelector('.tb-window-controls')?.getBoundingClientRect();
        const status = document.querySelector('.app-statusbar');
        const center = document.querySelector('.app-center')?.getBoundingClientRect();
        const editor = document.querySelector('.editor-head');
        return {
          centerWidth: center?.width || 0,
          tabs,
          controls: controls ? { left: controls.left, right: controls.right } : null,
          status: status ? { whiteSpace: getComputedStyle(status).whiteSpace, clientHeight: status.clientHeight, scrollHeight: status.scrollHeight } : null,
          editorOverflowX: editor ? getComputedStyle(editor).overflowX : '',
          pageWidth: window.innerWidth,
        };
      });
      assert.ok(m.centerWidth > 0 && m.centerWidth < 520, `左右侧栏应挤窄编辑区，实际中心宽度 ${m.centerWidth}`);
      for (const tab of m.tabs) {
        assert.equal(tab.whiteSpace, 'nowrap', `页签「${tab.text}」仍允许换行`);
        assert.ok(tab.scrollHeight <= tab.clientHeight + 1, `页签「${tab.text}」发生竖排/溢出：${tab.scrollHeight} > ${tab.clientHeight}`);
      }
      assert.ok(m.controls && m.controls.left >= 0 && m.controls.right <= m.pageWidth + 1,
        `窄窗口宽侧栏时窗口按钮不可见：${JSON.stringify(m.controls)}`);
      assert.ok(m.status && m.status.whiteSpace === 'nowrap' && m.status.scrollHeight <= m.status.clientHeight + 1,
        `状态栏被压成多行：${JSON.stringify(m.status)}`);
      assert.equal(m.editorOverflowX, 'auto');
      assert.deepEqual(errors, []);
      const shot = path.join(process.env.TEMP || '.', 'check-editor-ui-narrow.png');
      await page.screenshot({ path: shot });
      console.log(`    screenshot=${shot}`);
    } finally { await page.close(); }
  });

  await test('空白处中键拖拽仍可平移画布（左键已让给框选）', async () => {
    const { page, errors } = await openApp();
    try {
      await page.evaluate(async () => {
        const wf = await import('/src/store/workflow-store.ts');
        const ui = await import('/src/store/ui-store.ts');
        const n = (id, x, y) => ({
          id, type: 'base', position: { x, y },
          data: { label: id, activityType: 'system.log', config: { message: id } },
        });
        const start = {
          id: 'start', type: 'startEnd', position: { x: 300, y: 0 },
          data: { label: '开始', activityType: 'start', config: {} },
        };
        const st = wf.useWorkflowStore.getState();
        st.setNodes([start, n('a', 200, 150), n('b', 420, 150)]);
        st.setEdges([{ id: 'e1', source: 'start', target: 'a' }, { id: 'e2', source: 'a', target: 'b' }]);
        wf.useWorkflowStore.setState({ selectedNodeId: null });
        ui.useUIStore.getState().requestCanvas('fit');
      });
      await page.waitForTimeout(600);
      const pane = await page.locator('.react-flow__pane').boundingBox();
      assert.ok(pane, '画布 pane 不存在');
      const boxes = await page.locator('.react-flow__node').evaluateAll((els) => els.map((el) => {
        const r = el.getBoundingClientRect();
        return { left: r.left, top: r.top, right: r.right, bottom: r.bottom };
      }));
      const sx = Math.max(pane.x + 4, Math.min(...boxes.map((b) => b.left)) - 24);
      const sy = Math.max(pane.y + 4, Math.min(...boxes.map((b) => b.top)) - 24);
      const before = await page.evaluate(() => document.querySelector('.react-flow__viewport')?.style.transform || '');
      await page.mouse.move(sx, sy);
      await page.mouse.down({ button: 'middle' });
      await page.mouse.move(sx + 70, sy + 45, { steps: 8 });
      await page.mouse.up({ button: 'middle' });
      await page.waitForTimeout(250);
      const after = await page.evaluate(() => document.querySelector('.react-flow__viewport')?.style.transform || '');
      assert.notEqual(after, before, `中键平移没有改变视口：${before}`);
      assert.deepEqual(errors, []);
    } finally { await page.close(); }
  });

  await test('画布空白处拖拽框选多个节点，Delete 批量删除且可一次撤销恢复', async () => {
    const { page, errors } = await openApp();
    try {
      await page.evaluate(async () => {
        const wf = await import('/src/store/workflow-store.ts');
        const ui = await import('/src/store/ui-store.ts');
        const n = (id, x, y) => ({
          id, type: 'base', position: { x, y },
          data: { label: id, activityType: 'system.log', config: { message: id } },
        });
        const start = {
          id: 'start', type: 'startEnd', position: { x: 300, y: 0 },
          data: { label: '开始', activityType: 'start', config: {} },
        };
        const st = wf.useWorkflowStore.getState();
        st.setNodes([start, n('a', 200, 150), n('b', 420, 150), n('c', 300, 310)]);
        st.setEdges([
          { id: 'e1', source: 'start', target: 'a' },
          { id: 'e2', source: 'a', target: 'b' },
          { id: 'e3', source: 'b', target: 'c' },
        ]);
        wf.useWorkflowStore.setState({ selectedNodeId: null });
        ui.useUIStore.getState().requestCanvas('fit');
      });
      await page.waitForTimeout(600);
      const pane = await page.locator('.react-flow__pane').boundingBox();
      assert.ok(pane, '画布 pane 不存在');
      const boxes = await page.locator('.react-flow__node').evaluateAll((els) => els.map((el) => {
        const r = el.getBoundingClientRect();
        return { left: r.left, top: r.top, right: r.right, bottom: r.bottom };
      }));
      assert.equal(boxes.length, 4, `初始节点数异常：${boxes.length}`);
      const minLeft = Math.min(...boxes.map((b) => b.left));
      const minTop = Math.min(...boxes.map((b) => b.top));
      const maxRight = Math.max(...boxes.map((b) => b.right));
      const maxBottom = Math.max(...boxes.map((b) => b.bottom));
      const sx = Math.max(pane.x + 4, minLeft - 24);
      const sy = Math.max(pane.y + 4, minTop - 24);
      const ex = Math.min(pane.x + pane.width - 4, maxRight + 24);
      const ey = Math.min(pane.y + pane.height - 4, maxBottom + 24);
      const startsOnNode = boxes.some((b) => sx >= b.left && sx <= b.right && sy >= b.top && sy <= b.bottom);
      assert.equal(startsOnNode, false, '框选起点落在节点上，无法验证空白处框选');
      await page.mouse.move(sx, sy);
      await page.mouse.down();
      await page.mouse.move(ex, ey, { steps: 12 });
      await page.mouse.up();
      await page.waitForTimeout(300);

      const before = await page.evaluate(async () => {
        const wf = await import('/src/store/workflow-store.ts');
        const s = wf.useWorkflowStore.getState();
        return { selected: s.nodes.filter((n) => n.selected).map((n) => n.id), count: s.nodes.length, selectedNodeId: s.selectedNodeId };
      });
      assert.ok(before.selected.length >= 3, `框选没有选中多个节点：${JSON.stringify(before)}`);
      assert.equal(before.selectedNodeId, null, `多选后 selectedNodeId 应为空：${JSON.stringify(before)}`);

      await page.keyboard.press('Delete');
      await page.waitForTimeout(250);
      const after = await page.evaluate(async () => {
        const wf = await import('/src/store/workflow-store.ts');
        const s = wf.useWorkflowStore.getState();
        return { ids: s.nodes.map((n) => n.id), edges: s.edges.length, selectedNodeId: s.selectedNodeId };
      });
      assert.deepEqual(after.ids, ['start'], `批量删除结果异常：${JSON.stringify(after)}`);
      assert.equal(after.edges, 0);
      assert.equal(after.selectedNodeId, null);

      await page.keyboard.press('Control+z');
      await page.waitForTimeout(300);
      const undone = await page.evaluate(async () => {
        const wf = await import('/src/store/workflow-store.ts');
        const s = wf.useWorkflowStore.getState();
        return { count: s.nodes.length, edges: s.edges.length };
      });
      assert.deepEqual(undone, { count: 4, edges: 3 });
      assert.deepEqual(errors, []);
    } finally { await page.close(); }
  });
} finally {
  try { await browser?.close(); } catch { /* ignore */ }
  await server.close();
}

console.log(`\n结果: ${passed} 通过, ${failed} 失败`);
process.exitCode = failed ? 1 : 0;
