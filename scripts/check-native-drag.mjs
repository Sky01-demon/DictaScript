// Offline, no desktop input. Optional trusted runtime.exe receives only a malformed path.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { withDragRuntime } from './native-drag-runtime.mjs';

const dir = path.dirname(fileURLToPath(import.meta.url));
const example = JSON.parse(fs.readFileSync(path.join(dir, 'native-drag-preview.json'), 'utf8'));
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'drag-'));
const file = path.join(tmp, 'workflow.json');
process.env.RPA_PYTHON = path.join(tmp, 'no-python.exe');
function preview(change, expected = 1, flags = ['--dry-run']) {
  const wf = structuredClone(example);
  change(wf);
  fs.writeFileSync(file, JSON.stringify(wf));
  const r = spawnSync(process.execPath, [path.join(dir, 'run-native-workflow.mjs'), file, ...flags],
    { encoding: 'utf8', windowsHide: true, timeout: 20000 });
  assert.equal(r.status, expected, r.stderr);
  const result = JSON.parse(r.stdout);
  assert.equal(result.ok, expected === 0);
  return result;
}
const result = preview(() => {}, 0);
assert.equal(result.dryRun, true);
assert.deepEqual(result.requests, [{ cmd: 'desktop.drag', args: { x1: 420, y1: 320, x2: 600, y2: 320,
  button: 'left', durationMs: 1200, holdMs: 0, points: [[510, 360], [600, 320]] }, receipt: { success: true, simulated: true } }]);
assert.equal(result.runtimeVars.desktop_mouseDrag_success, true);
const rejected = [
  ...['desktop.keyboard', 'desktop.mouseClick', 'desktop.window', 'system.startProcess'].map(activityType =>
    preview(w => w.nodes.push({ id: 'extra', data: { activityType } })).error),
  preview(w => { w.nodes[0].data.config = { x: '{{1+1}}' }; }).error,
  preview(w => { w.nodes[1].data.config.points = [[0]]; }).error,
  preview(w => { w.nodes[1].data.config.y = null; }).error,
  preview(w => { w.edges[1].target = 's'; }).error,
  preview(() => {}, 1, ['--dry-rnu']).error,
  preview(() => {}, 1, []).error,
];
let probe;
if (process.argv[2]) {
  probe = await withDragRuntime(process.argv[2], async (drag, hello) => {
    // No usable coordinate pair; desktop_ops.drag rejects before mouse_move_to.
    const args = { x1: 0, y1: 0, points: [[0]] };
    const receipt = await drag(args);
    assert.equal(receipt.success, false);
    assert.equal(receipt.down_sent, false);
    assert.equal(receipt.moved_steps, 0);
    assert.match(receipt.error, /point|路径/i);
    return { hello, args, receipt };
  });
}
console.log(JSON.stringify({ ok: true, result, rejected, probe }, null, 2));
