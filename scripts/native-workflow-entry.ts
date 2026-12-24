// Entry bundled by scripts/run-native-workflow.mjs (esbuild, Node, electron stub).
// It runs a generated Free-RPA workflow with the REAL WorkflowEngine code; only the
// Tauri IPC transport is replaced by a Python bridge to the real rpa_backend.UIA.
import { WorkflowEngine } from '../src/engines/execution-engine';
import { buildFlowTree, orderedStepIds } from '../src/utils/flow-tree';

export async function runWorkflow(workflow: any, overrides: Record<string, string> = {}) {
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
    await engine.run({ onLog: (level: any, message: any) => { logs.push({ level: String(level), message: String(message) }); } });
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
