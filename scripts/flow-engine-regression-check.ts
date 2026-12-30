// Offline regression checks for flow engine / runner / data & subprocess executors.
const assert = require('node:assert/strict');

import { executeActivity, registerExecutor } from '../src/engines/executors/activity-router';
import { WorkflowEngine } from '../src/engines/execution-engine';
import { runFlow, stopRunningFlow, runningEngine } from '../src/components/Runner/run-flow';
import { useWorkflowStore } from '../src/store/workflow-store';
import { useUIStore } from '../src/store/ui-store';

const sleep = (ms: number) => new Promise(r => setTimeout(r, ms));

function makeCtx(activityType: string, config: Record<string, any>, vars: Record<string, any> = {}, signal?: AbortSignal) {
  const logs: string[] = [];
  const ctx: any = {
    nodeId: 'n1', activityType, config,
    variables: vars,
    setVariable: (n: string, v: any) => { vars[n] = v; },
    getVariable: (n: string) => vars[n],
    elements: [],
    getPageObject: () => null,
    setPageObject: () => {},
    log: (level: string, m: string) => { logs.push(`[${level}] ${m}`); },
    abortSignal: signal || new AbortController().signal,
  };
  return { ctx, vars, logs };
}

const node = (id: string, activityType: string, config: Record<string, any> = {}) =>
  ({ id, type: 'base', position: { x: 0, y: 0 }, data: { label: id, activityType, config } } as any);
const edge = (s: string, t: string) =>
  ({ id: `${s}->${t}:`, source: s, target: t } as any);

const tests: Array<[string, () => Promise<void>]> = [];
const test = (name: string, fn: () => Promise<void>) => tests.push([name, fn]);

test('listOp 增删改：默认带 resultVariable 时也写回源列表', async () => {
  const { ctx, vars } = makeCtx('data.listOp', {
    listVar: 'L', operation: 'append', value: 3, index: 0, resultVariable: 'listResult',
  }, { L: [1, 2] });
  await executeActivity(ctx);
  assert.deepEqual(vars.L, [1, 2, 3]);
  assert.deepEqual(vars.listResult, [1, 2, 3]);
});

test('listOp 取元素 get 返回嵌套数组且不填 resultVar 时不覆盖源列表', async () => {
  const { ctx, vars } = makeCtx('data.listOp', {
    listVar: 'L', operation: 'get', value: '', index: 0, resultVariable: '',
  }, { L: [[1, 2], [3, 4]] });
  await executeActivity(ctx);
  assert.deepEqual(vars.L, [[1, 2], [3, 4]]);
});

test('dictOp set 写回源字典，dictOp get 不覆盖源字典', async () => {
  const s1 = makeCtx('data.dictOp', { dictVar: 'D', operation: 'set', key: 'b', value: 2, resultVariable: 'dictResult' }, { D: { a: 1 } });
  await executeActivity(s1.ctx);
  assert.deepEqual(s1.vars.D, { a: 1, b: 2 });

  const s2 = makeCtx('data.dictOp', { dictVar: 'D', operation: 'get', key: 'sub', value: '', resultVariable: '' }, { D: { sub: { x: 9 }, keep: 1 } });
  await executeActivity(s2.ctx);
  assert.deepEqual(s2.vars.D, { sub: { x: 9 }, keep: 1 });
});

test('WorkflowEngine 断点命中后调用 resume() 能解除等待继续跑完', async () => {
  const engine = new WorkflowEngine();
  registerExecutor('test.noopEngineReg', async () => ({ ok: true }));
  engine.load([node('start', 'start'), node('n1', 'test.noopEngineReg', {}), node('end', 'flow.end')],
    [edge('start', 'n1'), edge('n1', 'end')], [], []);
  let hit = false;
  const runP = engine.run({
    breakpoints: new Set(['n1']),
    onBreakpointHit: () => { hit = true; },
  });
  await sleep(50);
  assert.equal(hit, true);
  engine.resume();
  const outcome = await Promise.race([runP.then(() => 'DONE'), sleep(300).then(() => 'TIMEOUT')]);
  engine.stop();
  assert.equal(outcome, 'DONE');
});

test('flow.subprocess 初始化子流程声明的 variables 默认值，且 inputVars 覆盖同名默认', async () => {
  const prevWin = (globalThis as any).window;
  const subFlow = {
    variables: [
      { name: 'total', type: 'number', defaultValue: 10 },
      { name: 'step', type: 'number', defaultValue: 5 },
    ],
    nodes: [
      node('start', 'start'),
      node('add', 'data.setVariable', { name: 'sum', value: 'total + step', varType: 'auto' }),
      node('end', 'flow.end'),
    ],
    edges: [edge('start', 'add'), edge('add', 'end')],
  };
  (globalThis as any).window = { electronAPI: { readFile: async () => JSON.stringify(subFlow) } };
  try {
    const a = makeCtx('flow.subprocess', { file: 'sub.rpa.json', inputVars: '', outputVars: 'sum' }, { total: 99, step: 99 });
    await executeActivity(a.ctx);
    assert.equal(a.vars.sum, 15, `子流程默认 total=10, step=5 未生效（sum=${String(a.vars.sum)}）`);

    const b = makeCtx('flow.subprocess', { file: 'sub.rpa.json', inputVars: 'total', outputVars: 'sum' }, { total: 20 });
    await executeActivity(b.ctx);
    assert.equal(b.vars.sum, 25, `inputVars 传入的 total=20 应覆盖默认值（sum=${String(b.vars.sum)}）`);
  } finally {
    (globalThis as any).window = prevWin;
  }
});

test('flow.subprocess 响应父流程 abortSignal 停止，不跑完后续子节点', async () => {
  const prevWin = (globalThis as any).window;
  registerExecutor('test.slowSubNodeReg', async (ctx: any) => {
    await new Promise<void>((resolve) => {
      const t = setTimeout(resolve, 1200);
      ctx.abortSignal?.addEventListener('abort', () => { clearTimeout(t); resolve(); }, { once: true });
    });
    return { ok: true };
  });
  const subFlow = {
    nodes: [
      node('start', 'start'),
      node('slow', 'test.slowSubNodeReg'),
      node('after', 'data.setVariable', { name: 'afterRan', value: true, varType: 'boolean' }),
      node('end', 'flow.end'),
    ],
    edges: [edge('start', 'slow'), edge('slow', 'after'), edge('after', 'end')],
  };
  (globalThis as any).window = { electronAPI: { readFile: async () => JSON.stringify(subFlow) } };
  try {
    const ac = new AbortController();
    const { ctx, vars } = makeCtx('flow.subprocess', { file: 'sub.rpa.json', inputVars: '', outputVars: '' }, {}, ac.signal);
    setTimeout(() => ac.abort(), 80);
    const t0 = Date.now();
    await executeActivity(ctx);
    const elapsed = Date.now() - t0;
    assert.ok(elapsed < 1000, `父流程停止后子流程仍阻塞到自然结束（耗时 ${elapsed}ms）`);
    assert.notEqual(vars.afterRan, true);
  } finally {
    (globalThis as any).window = prevWin;
  }
});

test('未知 activityType 返回 success:false 且 failOnError:true 在引擎层中止后续节点', async () => {
  const { ctx } = makeCtx('test.definitely.missing.executor.reg', {}, {});
  const r = await executeActivity(ctx);
  assert.ok(r && typeof r === 'object' && r.success === false && r.error);

  const engine = new WorkflowEngine();
  engine.load([
    node('start', 'start'),
    node('bad', 'test.definitely.missing.executor.reg', { failOnError: true }),
    node('after', 'test.shouldNotRunReg'),
    node('end', 'flow.end'),
  ], [edge('start', 'bad'), edge('bad', 'after'), edge('after', 'end')], [], []);
  let afterRan = false;
  registerExecutor('test.shouldNotRunReg', async () => { afterRan = true; return {}; });
  const errIds: string[] = [];
  await assert.rejects(
    engine.run({ onNodeError: (id: string) => errIds.push(id) }),
    /failOnError/,
    'failOnError:true 下未知组件失败必须向上抛错中止',
  );
  assert.equal(afterRan, false, 'failOnError:true 下未知组件失败后仍继续执行了下游节点');
  assert.ok(errIds.length > 0, 'failOnError:true 下未知组件失败未触发 onNodeError');
});

test('runFlow inferType 正确识别 page / element 对象', async () => {
  registerExecutor('test.emitPageElReg', async (ctx: any) => {
    ctx.setVariable('myPg', { pageId: 'p1', url: 'https://example.test' });
    ctx.setVariable('myEl', { selector: '#btn' });
    return { ok: true };
  });
  useUIStore.getState().setRunStatus('idle');
  useWorkflowStore.setState({
    nodes: [node('start', 'start'), node('emit', 'test.emitPageElReg'), node('end', 'flow.end')],
    edges: [edge('start', 'emit'), edge('emit', 'end')],
    variables: [],
  } as any);
  await runFlow({});
  const vars = useWorkflowStore.getState().variables as any[];
  assert.equal(vars.find(v => v.name === 'myPg')?.type, 'page');
  assert.equal(vars.find(v => v.name === 'myEl')?.type, 'element');
  stopRunningFlow();
  useUIStore.getState().setRunStatus('idle');
});

test('runFlow 旧运行收尾不得覆盖新运行的引擎引用和 runStatus', async () => {
  registerExecutor('test.legacySlowIgnoreAbortReg', async () => { await sleep(140); return { ok: true }; });
  registerExecutor('test.newSlowReg', async () => { await sleep(300); return { ok: true }; });
  useUIStore.getState().setRunStatus('idle');

  useWorkflowStore.setState({
    nodes: [node('start', 'start'), node('a', 'test.legacySlowIgnoreAbortReg'), node('end', 'flow.end')],
    edges: [edge('start', 'a'), edge('a', 'end')],
    variables: [],
  } as any);
  const pA = runFlow({});
  await sleep(25);
  stopRunningFlow();

  useWorkflowStore.setState({
    nodes: [node('start', 'start'), node('b', 'test.newSlowReg'), node('end', 'flow.end')],
    edges: [edge('start', 'b'), edge('b', 'end')],
    variables: [],
  } as any);
  const pB = runFlow({});
  await sleep(200);
  const engineDuringB = runningEngine();
  const statusDuringB = useUIStore.getState().runStatus;
  await Promise.all([pA, pB]);
  stopRunningFlow();
  useUIStore.getState().setRunStatus('idle');
  assert.ok(engineDuringB !== null);
  assert.equal(statusDuringB, 'running');
});

async function main() {
  let pass = 0, fail = 0;
  for (const [name, fn] of tests) {
    try { await fn(); console.log(`  ✓ ${name}`); pass++; }
    catch (e: any) { console.log(`  ✗ ${name} -> ${e?.message || e}`); fail++; }
  }
  console.log(`\n结果: ${pass} 通过, ${fail} 失败`);
  if (fail > 0) process.exit(1);
}

main().catch((e) => { console.error('flow-engine-regression-check 执行异常:', e); process.exit(2); });
