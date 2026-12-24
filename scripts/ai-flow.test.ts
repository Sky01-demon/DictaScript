/**
 * normalizeAiFlow 回归测试（纯逻辑，不启动应用）。
 * 运行：node node_modules/esbuild/bin/esbuild scripts/ai-flow.test.ts --bundle ...; node 输出.cjs
 */
import assert from 'node:assert';
import { normalizeAiFlow } from '../src/utils/ai-flow';

let passed = 0;
function test(name: string, fn: () => void) {
  try {
    fn();
    passed++;
    console.log('  ✓ ' + name);
  } catch (e: any) {
    console.error('  ✗ ' + name + ': ' + (e?.stack || e));
    process.exitCode = 1;
  }
}

const startNode = { id: 'start', type: 'startEnd', position: { x: 400, y: 40 }, data: { label: '开始', activityType: 'start', config: {}, outputs: {} } };
const endNode = { id: 'end', type: 'startEnd', position: { x: 400, y: 400 }, data: { label: '结束', activityType: 'flow.end', config: {}, outputs: {} } };
const edge = (s: string, t: string, h = 'default', id = '') => ({ id: id || `${s}-${t}`, source: s, target: t, sourceHandle: h });

console.log('normalizeAiFlow tests:');

test('defaults, kind→browserKind alias, 秒/毫秒 unit fixes', () => {
  const raw = {
    name: '单位测试',
    nodes: [
      startNode,
      { id: 'n1', data: { label: '打开', activityType: 'browser.open', config: { url: 'https://example.com', timeout: 30000, kind: 'internal' } } },
      { id: 'n2', data: { label: '等加载', activityType: 'browser.waitLoad', config: { timeout: 30 } } },
      { id: 'n3', data: { label: '等元素', activityType: 'browser.waitElement', config: { selector: 'h1', timeout: 15000 } } },
      { id: 'n4', data: { label: '日志', activityType: 'system.log', config: { message: 'ok' } } },
      endNode,
    ],
    edges: [edge('start', 'n1'), edge('n1', 'n2'), edge('n2', 'n3'), edge('n3', 'n4'), edge('n4', 'end')],
  };
  const { workflow, warnings } = normalizeAiFlow(raw);
  const byId = new Map(workflow.nodes.map((n) => [n.id, n]));
  const n1: any = byId.get('n1');
  const n2: any = byId.get('n2');
  const n3: any = byId.get('n3');
  assert.equal(n1.data.config.browserKind, 'internal');
  assert.equal(n1.data.config.timeout, 30, 'browser.open.timeout is seconds');
  assert.equal(n1.data.config.headless, false);
  assert.equal(n2.data.config.timeout, 30000, 'browser.waitLoad.timeout is milliseconds');
  assert.equal(n3.data.config.timeout, 15, 'browser.waitElement.timeout is seconds');
  assert.ok(warnings.some((w) => w.includes('kind') && w.includes('browserKind')));
  assert.ok(warnings.some((w) => w.includes('毫秒') && w.includes('30000')));
  assert.ok(warnings.some((w) => w.includes('单位是秒') && w.includes('15')));
  assert.equal(warnings.some((w) => w.includes('引用了未定义')), false);
});

test('missing end node connects from the real tail (not a head)', () => {
  const raw = {
    name: '缺结束',
    nodes: [
      startNode,
      { id: 'n1', data: { label: '步骤1', activityType: 'system.log', config: { message: 'a' } } },
      { id: 'n2', data: { label: '步骤2', activityType: 'system.log', config: { message: 'b' } } },
    ],
    edges: [edge('start', 'n1'), edge('n1', 'n2')],
  };
  const { workflow, warnings } = normalizeAiFlow(raw);
  const end = workflow.nodes.find((n) => n.data.activityType === 'flow.end');
  assert.ok(end, 'end added');
  const toEnd = workflow.edges.filter((e) => e.target === end!.id);
  assert.equal(toEnd.length, 1);
  assert.equal(toEnd[0].source, 'n2', 'end must connect from n2 (the actual tail)');
  assert.ok(warnings.some((w) => w.includes('结束节点')));
});

test('missing start node is added and connected to first step', () => {
  const raw = {
    name: '缺开始',
    nodes: [
      { id: 'n1', data: { label: '步骤1', activityType: 'system.log', config: { message: 'a' } } },
      endNode,
    ],
    edges: [edge('n1', 'end')],
  };
  const { workflow, warnings } = normalizeAiFlow(raw);
  assert.ok(workflow.nodes.some((n) => n.data.activityType === 'start'));
  assert.ok(workflow.edges.some((e) => e.source === 'start' && e.target === 'n1'));
  assert.ok(warnings.some((w) => w.includes('开始节点')));
});

test('required / enum / unknown key / undefined variable warnings', () => {
  const raw = {
    name: '预检',
    nodes: [
      startNode,
      { id: 'n1', data: { label: '打开', activityType: 'browser.open', config: { url: '' } } },
      { id: 'n2', data: { label: '点击', activityType: 'browser.click', config: { selector: '#x', bogus: 1, clickType: 'triple' } } },
      { id: 'n3', data: { label: '日志', activityType: 'system.log', config: { message: '{{missingVar}} {{inputText}}', level: 'info' } } },
      endNode,
    ],
    edges: [edge('start', 'n1'), edge('n1', 'n2'), edge('n2', 'n3'), edge('n3', 'end')],
  };
  const { workflow, warnings } = normalizeAiFlow(raw);
  const n2: any = workflow.nodes.find((n) => n.id === 'n2');
  assert.equal(n2.data.config.bogus, undefined, 'unknown key dropped');
  assert.equal(n2.data.config.clickType, 'click', 'invalid enum reset to default');
  assert.ok(warnings.some((w) => w.includes('缺少必填项') && w.includes('网页地址')));
  assert.ok(warnings.some((w) => w.includes('bogus')));
  assert.ok(warnings.some((w) => w.includes('triple')));
  assert.ok(warnings.some((w) => w.includes('missingVar')));
  assert.ok(warnings.some((w) => w.includes('inputText')));
});

test('defined variables (resultVariable / data.setVariable / auto outputs) are not flagged', () => {
  const raw = {
    name: '变量',
    nodes: [
      startNode,
      { id: 'n1', data: { label: '读标题', activityType: 'browser.getAttribute', config: { selector: 'h1', resultVariable: 'title' } } },
      { id: 'n2', data: { label: '运行py', activityType: 'python.run', config: { source: 'code', code: 'print(123)', resultVariable: 'pyOut' } } },
      { id: 'n3', data: { label: '设变量', activityType: 'data.setVariable', config: { name: 'total', value: '{{pyOut.result}}' } } },
      { id: 'n4', data: { label: '日志', activityType: 'system.log', config: { message: '{{title}} / {{total}} / {{pyOut.stdout}}' } } },
      endNode,
    ],
    edges: [edge('start', 'n1'), edge('n1', 'n2'), edge('n2', 'n3'), edge('n3', 'n4'), edge('n4', 'end')],
  };
  const { warnings } = normalizeAiFlow(raw);
  const undef = warnings.filter((w) => w.includes('未定义的变量'));
  assert.deepEqual(undef, []);
});

test('condition branch handles are normalized (yes/no → true/false)', () => {
  const raw = {
    name: '分支',
    nodes: [
      startNode,
      { id: 'n1', data: { label: '条件', activityType: 'flow.condition', config: { condition: 'true' } } },
      { id: 'n2', data: { label: '真', activityType: 'system.log', config: { message: 'yes' } } },
      { id: 'n3', data: { label: '假', activityType: 'system.log', config: { message: 'no' } } },
      endNode,
    ],
    edges: [edge('start', 'n1'), edge('n1', 'n2', 'yes'), edge('n1', 'n3', 'no'), edge('n2', 'end'), edge('n3', 'end')],
  };
  const { workflow } = normalizeAiFlow(raw);
  const hs = workflow.edges.filter((e) => e.source === 'n1').map((e) => e.sourceHandle).sort();
  assert.deepEqual(hs, ['false', 'true']);
});

test('unknown activity type throws; input object is not mutated; repeatable', () => {
  const raw: any = {
    name: '未知',
    nodes: [startNode, { id: 'n1', data: { activityType: 'browser.noSuchThing', config: {} } }, endNode],
    edges: [edge('start', 'n1'), edge('n1', 'end')],
  };
  assert.throws(() => normalizeAiFlow(raw), /不存在的组件类型/);

  const raw2: any = {
    name: '重复',
    nodes: [startNode, { id: 'n1', data: { activityType: 'system.log', config: { message: 'x', bogus: 1 } } }],
    edges: [edge('start', 'n1')],
  };
  const before = JSON.stringify(raw2);
  const a = normalizeAiFlow(raw2);
  const b = normalizeAiFlow(raw2);
  assert.equal(JSON.stringify(raw2), before, 'raw input must not be mutated');
  assert.deepEqual(a.warnings, b.warnings);
  assert.equal(a.workflow.nodes.filter((n) => n.data.activityType === 'flow.end').length, 1);
});

console.log(`\n${passed} tests passed${process.exitCode ? ' (with failures)' : ''}`);
