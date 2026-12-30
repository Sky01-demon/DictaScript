// Entry bundled by scripts/run-native-workflow.mjs (esbuild, Node, electron stub).
// It runs a generated DictaScript workflow with the REAL WorkflowEngine code; only the
// Tauri IPC transport is replaced; the drag executor and TS bridge are unmodified.
import { WorkflowEngine } from '../src/engines/execution-engine';
import { installTauriBridge } from '../src/tauri/bridge';
import { prepareDesktopDrag } from '../src/utils/desktop-drag';
import { buildFlowTree, orderedStepIds } from '../src/utils/flow-tree';

// The CLI runs one workflow per process. Keep only desktopDrag, not the full Tauri API.
export function getDesktopDrag(send: (args: any) => Promise<any>) {
  const invoke = async (name: string, args: any, opts: any) => {
    if (name !== 'plugin:py-runtime|invoke' || opts?.headers?.['x-py-cmd'] !== 'desktop.drag') {
      throw new Error('Only desktop.drag is allowed on this transport');
    }
    return send(args);
  };
  const g = globalThis as any;
  const previous = g.window;
  try {
    g.window = { __TAURI__: { core: { invoke } } };
    installTauriBridge();
    return g.window.electronAPI.desktopDrag;
  } finally {
    g.window = previous;
  }
}

// Check the WHOLE graph before entering the engine. Even start/end configs can
// evaluate {{JS}}, and the engine normally just follows the first outgoing edge.
export function validateDragWorkflow({ nodes, edges, variables = [] }: any) {
  if (!Array.isArray(nodes) || !Array.isArray(edges) || !Array.isArray(variables) || variables.length) {
    throw new Error('Expected a literal drag workflow without variables');
  }
  const allowed = new Set(['x', 'y', 'x2', 'y2', 'points', 'button', 'duration', 'holdMs', 'hold_ms', 'failOnError']);
  const ids = new Set<string>();
  let start = '', count = 0;
  for (const node of nodes) {
    const { id, data } = node;
    const { activityType, config = {} } = data;
    if (typeof id !== 'string' || !id || ids.has(id)) throw new Error('Bad or duplicate node id');
    ids.add(id);
    if (!config || typeof config !== 'object' || Array.isArray(config) || JSON.stringify(config).includes('{{')) {
      throw new Error('Expected literal config, no expressions: ' + id);
    }
    if (activityType === 'desktop.mouseDrag') {
      if (Object.keys(config).some(k => !allowed.has(k) || config[k] === null) ||
          ('failOnError' in config && typeof config.failOnError !== 'boolean')) throw new Error('Bad drag config: ' + id);
      const drag = prepareDesktopDrag(config);
      if (!drag.success) throw new Error(drag.error);
      count++;
    } else {
      if (Object.keys(config).length || !['start', 'flow.end'].includes(activityType)) {
        throw new Error('Only start, desktop.mouseDrag and flow.end are allowed');
      }
      if (activityType === 'start') {
        if (start) throw new Error('Duplicate start');
        start = id;
      } else if (edges.some(e => e.source === id)) throw new Error('Unexpected edge after flow.end');
    }
  }
  const next = new Map<string, string>();
  for (const { source, target } of edges) {
    if (!ids.has(source) || !ids.has(target) || next.has(source)) throw new Error('Expected a linear workflow');
    next.set(source, target);
  }
  for (let id: string | undefined = start; id; id = next.get(id)) {
    if (!ids.delete(id)) throw new Error('Cycle in drag workflow');
  }
  if (!count || ids.size) throw new Error('Expected start and reachable drag(s)');
  return count;
}

export async function runWorkflow(workflow: any, overrides: Record<string, string> = {}, dragOnly = false) {
  const varsIn = Array.isArray(workflow?.variables) ? workflow.variables : [];
  const known = new Set(varsIn.map((v: any) => String(v?.name)));
  for (const k of Object.keys(overrides)) {
    if (!known.has(k)) throw new Error(`Unknown --var name: ${k}`);
  }
  const vars = varsIn.map((v: any) => ({
    ...v,
    defaultValue: Object.prototype.hasOwnProperty.call(overrides, v.name) ? overrides[v.name] : v.defaultValue,
  }));
  const logs: { level: string; message: string }[] = [];
  const engine = new WorkflowEngine();
  engine.load(workflow.nodes || [], workflow.edges || [], vars, workflow.elements || []);
  let error: string | null = null;
  try {
    await engine.run({
      onLog: (level, message) => { logs.push({ level, message }); },
      onNodeComplete: (_id, result) => {
        if (dragOnly && result?.success === false) throw new Error(result.error || 'Drag failed');
      },
    });
  } catch (e: any) {
    error = String(e?.message || e);
  }
  let runtimeVars: Record<string, any> = {};
  try { runtimeVars = engine.getRuntimeVars(); } catch { /* ignore */ }
  let flowTree: any = { ok: false };
  try {
    // 编辑器「清单模式」用的同一个函数：生成的 JSON 必须能画出顺序步骤。
    const tree = buildFlowTree(workflow.nodes || [], workflow.edges || []);
    flowTree = { ok: true, orderedSteps: orderedStepIds(tree), rootSteps: (tree.root.steps || []).length };
  } catch (e: any) {
    flowTree = { ok: false, error: String(e?.message || e) };
  }
  return { ok: !error, error, logs, runtimeVars, flowTree };
}
