/**
 * Intranet-only real workflow: no internet access at all.
 *
 * Starts a local HTTP data service bound to this machine's private LAN address
 * (a non-loopback private IPv4 address, NOT 127.0.0.1 only), then runs the same 12-node
 * WorkflowEngine flow shape: http.get ×2 → condition → expression → write file →
 * read back → condition → log.  Proves the flow layer can be built without any
 * public-internet dependency for a no-internet / intranet environment.
 *
 * Evidence: <FREE_RPA_EVIDENCE_DIR or OS temp>/intranet-workflow-<timestamp>\
 */
import http from 'node:http';
import os from 'node:os';
import * as fsp from 'node:fs/promises';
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
function privateIp(): string {
  for (const list of Object.values(os.networkInterfaces())) {
    for (const a of list || []) {
      if (a.family === 'IPv4' && !a.internal) return a.address;
    }
  }
  throw new Error('no non-loopback private IPv4 address available');
}

async function main() {
  const stamp = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14);
  const out = path.join(os.tmpdir(), `intranet-workflow-${stamp}`);
  await fsp.mkdir(out, { recursive: true });
  const reportPath = path.join(out, 'intranet-heat-report.md');
  const seen: string[] = [];
  const server = http.createServer((req, res) => {
    seen.push(req.url || '');
    let payload: any;
    if (req.url === '/api/opensky') payload = {
      full_name: 'saadkamal/opensky', stargazers_count: 4385, forks_count: 619,
      html_url: 'http://intranet.local/opensky (本地内网示例数据)',
    };
    else if (req.url === '/api/freefall') payload = {
      full_name: 'walidboulanouar/freefall', stargazers_count: 23993, forks_count: 4289,
      html_url: 'http://intranet.local/freefall (本地内网示例数据)',
    };
    if (!payload) { res.writeHead(404); res.end('{}'); return; }
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify(payload));
  });
  await new Promise<void>((r) => server.listen(0, '0.0.0.0', () => r()));
  const port = (server.address() as any).port as number;
  const ip = privateIp();
  const base = `http://${ip}:${port}`;

  const g: any = globalThis;
  g.window = { electronAPI: {
    readFile: async (p: string, enc: string = 'utf-8') => fsp.readFile(p, enc === 'base64' ? undefined : (enc as BufferEncoding)),
    writeFile: async (p: string, c: string) => {
      await fsp.mkdir(path.dirname(p), { recursive: true });
      await fsp.writeFile(p, String(c ?? ''), 'utf-8');
      return { success: true };
    },
  } };

  const reportExpr = [
    JSON.stringify('# Free-RPA 内网版真实流程实录\n\n'),
    '"- 执行时间 (UTC)：" + new Date().toISOString() + "\\n"',
    '"- 数据来源：内网私有地址 " + ' + JSON.stringify(base) + ' + "（无公网请求）\\n"',
    '"- OpenSky 示例数据：" + op.body.stargazers_count + " stars / " + op.body.forks_count + " forks\\n"',
    '"- Freefall 示例数据：" + ff.body.stargazers_count + " stars / " + ff.body.forks_count + " forks\\n"',
    '"- 说明：本报告由 WorkflowEngine 实际执行 http.get → 表达式 → 写文件 → 回读 → 条件校验 生成。\\n"',
  ].join(' + ');

  const nodes: Node[] = [
    startNode(),
    node('getOp', 'http.get', { url: `${base}/api/opensky`, timeout: 15, resultVar: 'op' }, 'GET 内网 OpenSky 示例'),
    node('getFf', 'http.get', { url: `${base}/api/freefall`, timeout: 15, resultVar: 'ff' }, 'GET 内网 Freefall 示例'),
    node('checkStatus', 'flow.condition', { condition: 'op.success && ff.success && op.body.stargazers_count > 0 && ff.body.stargazers_count > 0' }, '检查内网 HTTP 结果'),
    node('buildStats', 'data.setVariable', { name: 'report', value: reportExpr }, '生成报告文本'),
    node('writeReport', 'file.writeFile', { filePath: reportPath, content: '{{report}}', mode: 'overwrite', encoding: 'utf-8' }, '写报告'),
    node('readReport', 'file.readFile', { filePath: reportPath, encoding: 'utf-8', resultVar: 'saved' }, '回读报告'),
    node('verify', 'flow.condition', { condition: 'saved.length > 100 && saved.includes("内网") && saved.includes("OpenSky") && saved.includes("stars")' }, '校验回读内容'),
    node('logOk', 'system.log', { level: 'success', message: '内网流程完成：{{report}}' }, '成功日志'),
    node('logBad', 'system.log', { level: 'error', message: '回读校验失败' }, '校验失败日志'),
    node('logFail', 'system.log', { level: 'error', message: '内网 HTTP 获取失败' }, '获取失败日志'),
    endNode(),
  ];
  const edges: Edge[] = [
    edge('start', 'getOp'), edge('getOp', 'getFf'), edge('getFf', 'checkStatus'),
    edge('checkStatus', 'buildStats', 'true'), edge('checkStatus', 'logFail', 'false'),
    edge('buildStats', 'writeReport'), edge('writeReport', 'readReport'), edge('readReport', 'verify'),
    edge('verify', 'logOk', 'true'), edge('verify', 'logBad', 'false'),
    edge('logOk', 'end'), edge('logBad', 'end'), edge('logFail', 'end'),
  ];
  const variables = [
    { name: 'op', type: 'object', defaultValue: null },
    { name: 'ff', type: 'object', defaultValue: null },
    { name: 'report', type: 'string', defaultValue: '' },
    { name: 'saved', type: 'string', defaultValue: '' },
  ];
  await fsp.writeFile(path.join(out, 'flow.json'), JSON.stringify({
    name: '内网版真实流程 — 本地 HTTP 数据 → 报告', nodes, edges, variables,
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

  server.close();
  const vars: any = (engine as any).getRuntimeVars ? (engine as any).getRuntimeVars() : {};
  let reportText = '';
  try { reportText = await fsp.readFile(reportPath, 'utf-8'); } catch { /* missing */ }
  const intranetAddr = /^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(ip);
  const evidence = {
    ok: !error && reportText.length > 100 && seen.length === 2 && intranetAddr,
    runAt: new Date().toISOString(),
    baseUrl: base, privateIp: ip, isPrivateIp: intranetAddr,
    serverRequests: seen, nodeOrder: order, error: error ? String(error?.message || error) : null,
    validation: { errors: validation.errors, warnings: validation.warnings },
    reportPath, reportBytes: reportText.length, logs,
  };
  await fsp.writeFile(path.join(out, 'evidence.json'), JSON.stringify(evidence, null, 2), 'utf-8');
  console.log('INTRANET_WORKFLOW', evidence.ok ? 'PASS' : 'FAIL', '->', path.join(out, 'evidence.json'));
  if (!evidence.ok) process.exitCode = 1;
  delete g.window;
}

main().catch((e) => { console.error('INTRANET_WORKFLOW_CRASH', e); process.exitCode = 1; });
