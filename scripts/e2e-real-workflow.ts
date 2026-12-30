/**
 * Real workflow (not mocked): build a 12-node Free-RPA flow and run it with the real WorkflowEngine.
 *
 *   start → http.get OpenSky → http.get Freefall → flow.condition(status ok)
 *     → data.setVariable (report text) → file.writeFile → file.readFile
 *     → flow.condition(readback check) → system.log → end
 *
 * The HTTP calls hit the live GitHub API. File read/write uses the real Node fs via the
 * same `window.electronAPI` shape the desktop preload provides (as in e2e-flows.ts).
 * Evidence: <FREE_RPA_EVIDENCE_DIR or OS temp>/real-workflow-<timestamp>\{evidence.json,github-heat-report.md}
 */
import * as fsp from 'node:fs/promises';
import os from 'node:os';
import * as path from 'node:path';
import { WorkflowEngine } from '../src/engines/execution-engine';
import { validateFlow } from '../src/utils/flow-validator';
import type { Node, Edge } from '@xyflow/react';

function node(id: string, activityType: string, config: Record<string, any> = {}, label?: string): Node {
  return { id, type: 'base', position: { x: 0, y: 0 }, data: { label: label || id, activityType, config } } as Node;
}
function startNode(): Node {
  return { id: 'start', type: 'startEnd', position: { x: 0, y: 0 }, data: { label: '开始', activityType: 'start' } } as Node;
}
function endNode(): Node {
  return { id: 'end', type: 'startEnd', position: { x: 0, y: 0 }, data: { label: '结束', activityType: 'flow.end' } } as Node;
}
function edge(source: string, target: string, sourceHandle?: string): Edge {
  return { id: `${source}->${target}:${sourceHandle || ''}`, source, target, sourceHandle } as Edge;
}

async function main() {
  const stamp = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14);
  const out = path.join(os.tmpdir(), `real-workflow-${stamp}`);
  await fsp.mkdir(out, { recursive: true });
  const reportPath = path.join(out, 'github-heat-report.md');
  const evidencePath = path.join(out, 'evidence.json');

  const g: any = globalThis;
  const realFsBridge = {
    readFile: async (p: string, enc: string = 'utf-8') => fsp.readFile(p, enc === 'base64' ? undefined : (enc as BufferEncoding)),
    writeFile: async (p: string, c: string, opts: any = {}) => {
      await fsp.mkdir(path.dirname(p), { recursive: true });
      if (opts.mode === 'append') await fsp.appendFile(p, String(c ?? ''), 'utf-8');
      else await fsp.writeFile(p, String(c ?? ''), 'utf-8');
      return { success: true };
    },
  };
  g.window = { electronAPI: realFsBridge };

  const headers = { 'User-Agent': 'Free-RPA-real-workflow', Accept: 'application/vnd.github+json' };
  const reportExpr = [
    JSON.stringify('# Free-RPA 真实流程实测 — 参考项目热度快报\n\n'),
    '"- 抓取时间 (UTC)：" + new Date().toISOString() + "\\n"',
    '"- OpenSky (saadkamal/opensky)：" + opensky.body.stargazers_count + " stars / " + opensky.body.forks_count + " forks\\n"',
    '"- Freefall (walidboulanouar/freefall)：" + freefall.body.stargazers_count + " stars / " + freefall.body.forks_count + " forks\\n"',
    '"- 来源：" + opensky.body.html_url + " , " + freefall.body.html_url + "\\n"',
    '"- 说明：本报告由 Free-RPA WorkflowEngine 实际执行 HTTP→表达式→文件→回读校验 生成。\\n"',
  ].join(' + ');

  const nodes: Node[] = [
    startNode(),
    node('getOpenSky', 'http.get', { url: 'https://api.github.com/repos/saadkamal/opensky', headers, timeout: 30, resultVar: 'opensky' }, 'GET OpenSky'),
    node('getFreefall', 'http.get', { url: 'https://api.github.com/repos/walidboulanouar/freefall', headers, timeout: 30, resultVar: 'freefall' }, 'GET Freefall'),
    node('checkStatus', 'flow.condition', { condition: 'opensky.success && freefall.success && opensky.body.stargazers_count > 0 && freefall.body.stargazers_count > 0' }, '检查 HTTP 结果'),
    node('buildStats', 'data.setVariable', { name: 'report', value: reportExpr }, '生成 Markdown 报告文本'),
    node('writeReport', 'file.writeFile', { filePath: reportPath, content: '{{report}}', mode: 'overwrite', encoding: 'utf-8' }, '写入报告文件'),
    node('readReport', 'file.readFile', { filePath: reportPath, encoding: 'utf-8', resultVar: 'saved' }, '回读报告'),
    node('verify', 'flow.condition', { condition: 'saved.length > 100 && saved.includes("OpenSky") && saved.includes("Freefall") && saved.includes("stars")' }, '校验回读内容'),
    node('logOk', 'system.log', { level: 'success', message: '真实流程完成：{{report}}' }, '成功日志'),
    node('logBad', 'system.log', { level: 'error', message: '回读校验失败：报告缺少预期字段' }, '校验失败日志'),
    node('logFail', 'system.log', { level: 'error', message: 'HTTP 获取失败：GitHub API 未返回预期数据' }, '获取失败日志'),
    endNode(),
  ];
  const edges: Edge[] = [
    edge('start', 'getOpenSky'), edge('getOpenSky', 'getFreefall'), edge('getFreefall', 'checkStatus'),
    edge('checkStatus', 'buildStats', 'true'), edge('checkStatus', 'logFail', 'false'),
    edge('buildStats', 'writeReport'), edge('writeReport', 'readReport'), edge('readReport', 'verify'),
    edge('verify', 'logOk', 'true'), edge('verify', 'logBad', 'false'),
    edge('logOk', 'end'), edge('logBad', 'end'), edge('logFail', 'end'),
  ];
  const variables = [
    { name: 'opensky', type: 'object', defaultValue: null },
    { name: 'freefall', type: 'object', defaultValue: null },
    { name: 'report', type: 'string', defaultValue: '' },
    { name: 'saved', type: 'string', defaultValue: '' },
  ];
  const flowPath = path.join(out, 'flow.json');
  await fsp.writeFile(flowPath, JSON.stringify({
    name: '真实流程实测 — GitHub 热度快报',
    description: '实网 HTTP GET ×2 → 表达式 → 写文件 → 回读 → 条件校验 → 日志',
    nodes, edges, variables,
  }, null, 2), 'utf-8');

  const validation = validateFlow(nodes, edges);
  console.log('VALIDATION', JSON.stringify({ errors: validation.errors, warnings: validation.warnings }).slice(0, 1000));

  const engine = new WorkflowEngine();
  engine.load(nodes, edges, variables as any);
  const logs: any[] = [];
  const order: string[] = [];
  let error: any = null;
  try {
    await engine.run({
      onNodeStart: (id: string) => order.push(id),
      onLog: (level: string, message: string, nodeId?: string) => {
        logs.push({ level, message, nodeId });
        console.log(`[${level}]${nodeId ? ' ' + nodeId : ''}: ${message}`);
      },
    });
  } catch (e: any) { error = e; console.log('RUN_ERROR', e?.message || String(e)); }

  const vars: any = (engine as any).getRuntimeVars ? (engine as any).getRuntimeVars() : {};
  let reportText = '';
  try { reportText = await fsp.readFile(reportPath, 'utf-8'); } catch { /* missing */ }
  const evidence = {
    ok: !error && reportText.length > 100 && !!vars.opensky && !!vars.freefall,
    runAt: new Date().toISOString(),
    nodeOrder: order, error: error ? String(error?.message || error) : null,
    validation: { errors: validation.errors, warnings: validation.warnings },
    flowPath,
    opensky: vars.opensky ? { status: vars.opensky.status, stars: vars.opensky.body?.stargazers_count, forks: vars.opensky.body?.forks_count, url: vars.opensky.body?.html_url } : null,
    freefall: vars.freefall ? { status: vars.freefall.status, stars: vars.freefall.body?.stargazers_count, forks: vars.freefall.body?.forks_count, url: vars.freefall.body?.html_url } : null,
    reportPath, reportBytes: reportText.length, logs,
  };
  await fsp.writeFile(evidencePath, JSON.stringify(evidence, null, 2), 'utf-8');
  console.log('REAL_WORKFLOW', evidence.ok ? 'PASS' : 'FAIL', '->', evidencePath);
  console.log('REPORT_PATH', reportPath);
  if (!evidence.ok) process.exitCode = 1;
  delete g.window;
}

main().catch((e) => { console.error('REAL_WORKFLOW_CRASH', e); process.exitCode = 1; });
