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

  await test('清单 Ctrl+单击多选、普通单击回到单选，Delete 批量删除并一次撤销恢复', async () => {
    const { page, errors } = await openApp();
    try {
      await page.evaluate(async () => {
        const wf = await import('/src/store/workflow-store.ts');
        const ui = await import('/src/store/ui-store.ts');
        const n = (id, label, y) => ({
          id, type: 'base', position: { x: 300, y },
          data: { label, activityType: 'system.log', config: { message: label } },
        });
        const start = {
          id: 'start', type: 'startEnd', position: { x: 300, y: 0 },
          data: { label: '开始', activityType: 'start', config: {} },
        };
        const st = wf.useWorkflowStore.getState();
        st.setNodes([start, n('a', '步骤 A', 120), n('b', '步骤 B', 240), n('c', '步骤 C', 360), n('d', '步骤 D', 480)]);
        st.setEdges([
          { id: 'e1', source: 'start', target: 'a' },
          { id: 'e2', source: 'a', target: 'b' },
          { id: 'e3', source: 'b', target: 'c' },
          { id: 'e4', source: 'c', target: 'd' },
        ]);
        wf.useWorkflowStore.setState({ selectedNodeId: null, history: [], historyIndex: -1, redoStack: [] });
        ui.useUIStore.getState().setEditMode('list');
      });
      await page.waitForSelector('.fl-scroll');
      await page.waitForTimeout(300);

      const step = (id) => page.locator(`[data-step="${id}"] .fl-step`);
      const read = () => page.evaluate(async () => {
        const wf = await import('/src/store/workflow-store.ts');
        const s = wf.useWorkflowStore.getState();
        return {
          ids: s.nodes.map((n) => n.id),
          flags: s.nodes.filter((n) => n.selected).map((n) => n.id).sort(),
          primary: s.selectedNodeId,
          edges: s.edges.map((e) => `${e.source}->${e.target}@${e.sourceHandle || 'default'}`).sort(),
          domSelected: [...document.querySelectorAll('.fl-step.is-selected')]
            .map((el) => el.closest('[data-step]')?.getAttribute('data-step')).sort(),
          banner: (document.querySelector('.fl-selection-bar')?.textContent || '').replace(/\s+/g, ' ').trim(),
        };
      });

      // 无选中状态下，Ctrl+单击第一项：只选中它，并同步主选中。
      await step('a').click({ modifiers: ['Control'] });
      await page.waitForTimeout(120);
      let s = await read();
      assert.deepEqual(s.flags, ['a']);
      assert.equal(s.primary, 'a');
      assert.deepEqual(s.domSelected, ['a']);
      assert.equal(s.banner, '', '只有一步选中时不应显示多选提示');

      // Ctrl+单击第二项：多选，主选中清空，页面显示多选提示。
      await step('c').click({ modifiers: ['Control'] });
      await page.waitForTimeout(120);
      s = await read();
      assert.deepEqual(s.flags, ['a', 'c']);
      assert.equal(s.primary, null);
      assert.deepEqual(s.domSelected, ['a', 'c']);
      assert.ok(s.banner.includes('已选中 2 个步骤'), `多选提示缺失：${s.banner}`);
      const listShot = path.join(process.env.TEMP || '.', 'check-editor-list-multi.png');
      await page.screenshot({ path: listShot });
      console.log(`    screenshot=${listShot}`);

      // 再 Ctrl+单击已选中的 C：取消它，只剩 A 并恢复主选中。
      await step('c').click({ modifiers: ['Control'] });
      await page.waitForTimeout(120);
      s = await read();
      assert.deepEqual(s.flags, ['a']);
      assert.equal(s.primary, 'a');
      assert.deepEqual(s.domSelected, ['a']);
      assert.equal(s.banner, '');

      // 普通单击 B：回到单选，多选全部收起。
      await step('b').click();
      await page.waitForTimeout(120);
      s = await read();
      assert.deepEqual(s.flags, ['b']);
      assert.equal(s.primary, 'b');
      assert.deepEqual(s.domSelected, ['b']);

      // 单选 B 后 Ctrl+单击 A：变成 A+B 多选；再 Ctrl+单击 B 取消 B，只剩 A。
      await step('a').click({ modifiers: ['Control'] });
      await page.waitForTimeout(120);
      s = await read();
      assert.deepEqual(s.flags, ['a', 'b']);
      assert.equal(s.primary, null);
      assert.deepEqual(s.domSelected, ['a', 'b']);
      await step('b').click({ modifiers: ['Control'] });
      await page.waitForTimeout(120);
      s = await read();
      assert.deepEqual(s.flags, ['a']);
      assert.equal(s.primary, 'a');

      // 重新多选 A+C 后按 Delete：批量删除 A、C，剩余的 start→B→D 自动接好。
      await step('c').click({ modifiers: ['Control'] });
      await page.waitForTimeout(120);
      s = await read();
      assert.deepEqual(s.flags, ['a', 'c']);
      assert.equal(s.primary, null);
      assert.ok(s.banner.includes('已选中 2 个步骤'));

      await page.keyboard.press('Delete');
      await page.waitForTimeout(250);
      s = await read();
      assert.deepEqual(s.ids, ['start', 'b', 'd']);
      assert.deepEqual(s.edges, ['b->d@default', 'start->b@default']);
      assert.deepEqual(s.flags, []);
      assert.equal(s.primary, null);
      assert.deepEqual(s.domSelected, []);
      assert.equal(s.banner, '');

      // 一次 Ctrl+Z 应把整批删除恢复，并恢复删除前的多选状态。
      await page.keyboard.press('Control+z');
      await page.waitForTimeout(300);
      s = await read();
      assert.deepEqual(s.ids, ['start', 'a', 'b', 'c', 'd']);
      assert.deepEqual(s.edges, ['a->b@default', 'b->c@default', 'c->d@default', 'start->a@default']);
      assert.deepEqual(s.flags, ['a', 'c']);
      assert.equal(s.primary, null);
      assert.deepEqual(s.domSelected, ['a', 'c']);
      assert.ok(s.banner.includes('已选中 2 个步骤'));
      assert.deepEqual(errors, []);
    } finally { await page.close(); }
  });

  await test('清单批量删除包含块时先确认，确认后连同块内步骤一起删并可撤销', async () => {
    const { page, errors } = await openApp();
    try {
      await page.evaluate(async () => {
        const wf = await import('/src/store/workflow-store.ts');
        const ui = await import('/src/store/ui-store.ts');
        const n = (id, label, activityType = 'system.log', config = { message: label }) => ({
          id, type: 'base', position: { x: 300, y: 100 },
          data: { label, activityType, config },
        });
        const start = {
          id: 'start', type: 'startEnd', position: { x: 300, y: 0 },
          data: { label: '开始', activityType: 'start', config: {} },
        };
        const st = wf.useWorkflowStore.getState();
        st.setNodes([
          start,
          n('cond', '条件判断', 'flow.condition', {}),
          n('t', '满足分支', 'system.log'),
          n('f', '不满足分支', 'system.log'),
          n('b', '后续步骤', 'system.log'),
        ]);
        st.setEdges([
          { id: 'e1', source: 'start', target: 'cond' },
          { id: 'e2', source: 'cond', target: 't', sourceHandle: 'true' },
          { id: 'e3', source: 'cond', target: 'f', sourceHandle: 'false' },
          { id: 'e4', source: 'cond', target: 'b', sourceHandle: 'done' },
        ]);
        wf.useWorkflowStore.setState({ selectedNodeId: null, history: [], historyIndex: -1, redoStack: [] });
        ui.useUIStore.getState().setEditMode('list');
      });
      await page.waitForSelector('.fl-scroll');
      await page.waitForTimeout(300);

      await page.locator('[data-step="cond"] > .fl-step').click({ modifiers: ['Control'] });
      await page.locator('[data-step="b"] > .fl-step').click({ modifiers: ['Control'] });
      await page.waitForTimeout(150);
      const before = await page.evaluate(async () => {
        const wf = await import('/src/store/workflow-store.ts');
        const s = wf.useWorkflowStore.getState();
        return {
          flags: s.nodes.filter((n) => n.selected).map((n) => n.id).sort(),
          banner: (document.querySelector('.fl-selection-bar')?.textContent || '').replace(/\s+/g, ' ').trim(),
        };
      });
      assert.deepEqual(before.flags, ['b', 'cond']);
      assert.ok(before.banner.includes('已选中 2 个步骤'), `多选提示缺失：${before.banner}`);

      await page.keyboard.press('Delete');
      await page.waitForSelector('.ant-modal-confirm');
      const confirmText = (await page.locator('.ant-modal-confirm').textContent()) || '';
      assert.ok(confirmText.includes('删除选中的步骤？'), `未出现批量删除确认：${confirmText}`);
      assert.ok(confirmText.includes('共 4 个步骤'), `确认信息未说明块内子步骤数量：${confirmText}`);
      await page.locator('.ant-modal-confirm-btns .ant-btn-dangerous').click();
      await page.waitForTimeout(350);

      const after = await page.evaluate(async () => {
        const wf = await import('/src/store/workflow-store.ts');
        const s = wf.useWorkflowStore.getState();
        return { ids: s.nodes.map((n) => n.id), edges: s.edges.length, primary: s.selectedNodeId };
      });
      assert.deepEqual(after, { ids: ['start'], edges: 0, primary: null });

      await page.keyboard.press('Control+z');
      await page.waitForTimeout(300);
      const undone = await page.evaluate(async () => {
        const wf = await import('/src/store/workflow-store.ts');
        const s = wf.useWorkflowStore.getState();
        return {
          ids: s.nodes.map((n) => n.id),
          edges: s.edges.length,
          flags: s.nodes.filter((n) => n.selected).map((n) => n.id).sort(),
        };
      });
      assert.deepEqual(undone, { ids: ['start', 'cond', 't', 'f', 'b'], edges: 4, flags: ['b', 'cond'] });
      assert.deepEqual(errors, []);
    } finally { await page.close(); }
  });
} finally {
  try { await browser?.close(); } catch { /* ignore */ }
  await server.close();
}

console.log(`\n结果: ${passed} 通过, ${failed} 失败`);
process.exitCode = failed ? 1 : 0;
