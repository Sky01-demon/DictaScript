/**
 * CLI 无界面运行逻辑检查（src/cli/run-flow.ts）：变量覆盖、日志顺序、成功/失败结果与退出契约。
 * 运行：node scripts/run-cli-check.mjs
 */
import { runCliFlow, validateCliFlow, safeVariables, type CliApi, type CliFlowInfo } from '../src/cli/runner';
import {
  terminalConfirm, terminalInput, terminalSelect, terminalForm, terminalMessage, terminalPath,
  type TerminalIo,
} from '../src/cli/dialogs';
import { registerExecutor } from '../src/engines/executors/activity-router';
import { runCliAction, historyPathOf } from '../src/cli/actions';
import type { Node, Edge } from '@xyflow/react';

let passed = 0;
let failed = 0;
function check(name: string, cond: boolean, detail = '') {
  if (cond) { passed++; console.log(`  ✓ ${name}`); }
  else { failed++; console.error(`  ✗ ${name} ${detail}`); }
}

const node = (id: string, activityType: string, config: Record<string, any> = {}): Node =>
  ({ id, type: 'base', position: { x: 0, y: 0 }, data: { label: id, activityType, config } } as Node);
const edge = (source: string, target: string): Edge =>
  ({ id: `${source}->${target}`, source, target, sourceHandle: 'default' } as Edge);

function makeInfo(workflow: any, overrides: Record<string, any> = {}): CliFlowInfo {
  return {
    title: workflow.name || '测试流程',
    file: 'C:\\flows\\test.rpa.json',
    workflowJson: JSON.stringify(workflow),
    variables: overrides,
  };
}

interface Recorded {
  ok: boolean;
  message: string;
  variables: any;
  errors: string[];
  warnings: string[];
  logs: string[];
  logCount: number;
  finishedCalls: number;
  /** 传给 cli_finished 的显式退出码（未传 = undefined，由 Rust 按 ok 推导 0/1） */
  code: number | null | undefined;
}

async function runWith(fn: (api: CliApi) => Promise<void>, api: Partial<CliApi>): Promise<Recorded> {
  const rec: Recorded = {
    ok: false, message: '', variables: null, errors: [], warnings: [], logs: [], logCount: 0, finishedCalls: 0, code: undefined,
  };
  const full: CliApi = {
    info: api.info,
    prompt: api.prompt,
    print: api.print,
    log: api.log || (async (level, message) => { rec.logCount++; rec.logs.push(`[${level}] ${message}`); }),
    finished: api.finished || (async (ok, message, variables, errors, warnings, code) => {
      rec.finishedCalls++;
      rec.ok = ok;
      rec.message = message;
      rec.variables = variables;
      rec.errors = errors || [];
      rec.warnings = warnings || [];
      rec.code = code;
    }),
  };
  await fn(full);
  return rec;
}

const run = (api: Partial<CliApi>) => runWith(runCliFlow, api);
const validate = (api: Partial<CliApi>) => runWith(validateCliFlow, api);

async function main() {
  // 测试专用执行器：验证失败节点与自定义日志
  registerExecutor('test.fail', async (ctx) => {
    ctx.log('error', '❌ 模拟失败节点');
    return { success: false, error: 'boom' };
  });
  registerExecutor('test.echo', async (ctx) => {
    ctx.log('info', `echo:${JSON.stringify(ctx.config.value)}`);
    ctx.setVariable('echoed', ctx.config.value);
    return { value: ctx.config.value };
  });

  console.log('\n[1] 成功流程：--var 覆盖 + 变量求值 + 日志回传');
  {
    const workflow = {
      name: '变量测试',
      variables: [
        { name: 'name', type: 'string', defaultValue: '默认' },
        { name: 'count', type: 'number', defaultValue: 1 },
      ],
      nodes: [
        node('start', 'start'),
        node('setGreeting', 'data.setVariable', { name: 'greeting', value: 'name', varType: 'auto' }),
        node('setTotal', 'data.setVariable', { name: 'total', value: 'count + 2', varType: 'auto' }),
        node('end', 'flow.end'),
      ],
      edges: [edge('start', 'setGreeting'), edge('setGreeting', 'setTotal'), edge('setTotal', 'end')],
    };
    const rec = await run({ info: async () => makeInfo(workflow, { name: '世界', count: 3 }) });
    check('运行成功', rec.ok === true, JSON.stringify({ ok: rec.ok, message: rec.message }));
    check('--var 字符串覆盖生效', rec.variables?.greeting === '世界', String(rec.variables?.greeting));
    check('--var 数字覆盖按类型参与求值', rec.variables?.total === 5, String(rec.variables?.total));
    check('覆盖值进入变量表', rec.variables?.name === '世界' && rec.variables?.count === 3, JSON.stringify({ n: rec.variables?.name, c: rec.variables?.count }));
    check('日志已回传', rec.logCount > 0 && rec.logs.some(l => l.includes('流程运行完成')), `logs=${rec.logCount}`);
    check('只结束一次', rec.finishedCalls === 1, String(rec.finishedCalls));
  }

  console.log('\n[2] 未传 --var 时沿用流程默认值');
  {
    const workflow = {
      variables: [{ name: 'name', type: 'string', defaultValue: '默认' }],
      nodes: [node('start', 'start'), node('echo', 'test.echo', { value: '{{name}}' }), node('end', 'flow.end')],
      edges: [edge('start', 'echo'), edge('echo', 'end')],
    };
    const rec = await run({ info: async () => makeInfo(workflow) });
    check('默认值生效', rec.ok === true && rec.variables?.echoed === '默认', JSON.stringify({ ok: rec.ok, echoed: rec.variables?.echoed }));
  }

  console.log('\n[3] 节点失败（failOnError）：返回 ok=false 与错误信息');
  {
    const workflow = {
      nodes: [node('start', 'start'), node('bad', 'test.fail', { failOnError: true }), node('end', 'flow.end')],
      edges: [edge('start', 'bad'), edge('bad', 'end')],
    };
    const rec = await run({ info: async () => makeInfo(workflow) });
    check('报告失败', rec.ok === false && rec.message.includes('步骤失败'), rec.message);
    check('失败前日志已回传', rec.logs.some(l => l.includes('模拟失败节点')), JSON.stringify(rec.logs));
    check('失败只结束一次', rec.finishedCalls === 1, String(rec.finishedCalls));
  }

  console.log('\n[4] 未声明变量 / 坏流程文件 / 缺少接口');
  {
    const workflow = { variables: [], nodes: [node('start', 'start')], edges: [] };
    const rec = await run({ info: async () => makeInfo(workflow, { nope: 1 }) });
    check('未知变量报错', rec.ok === false && rec.message.includes('未知变量') && rec.message.includes('nope'), rec.message);

    const recBadJson = await run({ info: async () => ({ title: '', file: '', workflowJson: '{bad', variables: {} }) });
    check('坏 JSON 报错', recBadJson.ok === false && recBadJson.message.includes('解析失败'), recBadJson.message);

    const recNoNodes = await run({ info: async () => ({ title: '', file: '', workflowJson: JSON.stringify({ edges: [] }), variables: {} }) });
    check('缺少 nodes 报错', recNoNodes.ok === false && recNoNodes.message.includes('缺少 nodes'), recNoNodes.message);

    const recNoInfo = await run({});
    check('缺少 cli.info 接口报错', recNoInfo.ok === false && recNoInfo.finishedCalls === 1, recNoInfo.message);

    const recNullInfo = await run({ info: async () => null });
    check('非 CLI 模式报错', recNullInfo.ok === false && recNullInfo.message.includes('不是 CLI'), recNullInfo.message);
  }

  console.log('\n[5] 日志与结束通知严格按顺序发出');
  {
    const events: string[] = [];
    const workflow = {
      nodes: [node('start', 'start'), node('echo', 'test.echo', { value: 'x' }), node('end', 'flow.end')],
      edges: [edge('start', 'echo'), edge('echo', 'end')],
    };
    const rec = await run({
      info: async () => makeInfo(workflow),
      log: async (level, message) => {
        // 故意让日志异步晚于 finished：串行链必须保证日志全部先送达
        await new Promise(r => setTimeout(r, 5));
        events.push(`log:${level}:${message}`);
      },
      finished: async (ok) => { events.push(`finished:${ok}`); },
    });
    const lastLog = events.map(e => e.startsWith('log:')).lastIndexOf(true);
    const firstFinished = events.findIndex(e => e.startsWith('finished:'));
    check('finished 在全部日志之后', events[firstFinished] === 'finished:true' && firstFinished > 0 && lastLog === firstFinished - 1, events.join(' | '));
  }

  console.log('\n[6] safeVariables 清理运行时变量');
  {
    const circular: any = { a: 1 };
    circular.self = circular;
    const safe = safeVariables(circular);
    check('循环引用不抛异常且被标记', safe.a === 1 && safe.self === '[循环引用]', JSON.stringify(safe));
    check('非对象输入返回空对象', JSON.stringify(safeVariables(null)) === '{}' && JSON.stringify(safeVariables([1])) === '{}');
    const shared = { v: 1 };
    const withShared = safeVariables({ a: shared, b: shared });
    check('共享引用不误判为循环引用', withShared.a?.v === 1 && withShared.b?.v === 1, JSON.stringify(withShared));
  }

  console.log('\n[7] validateCliFlow：校验流程文件（不执行）');
  {
    const validFlow = {
      name: '校验测试',
      nodes: [
        node('start', 'start'),
        node('v', 'data.setVariable', { name: 'x', value: '1' }),
        node('orphan', 'data.setVariable', { name: 'y', value: '2' }),
      ],
      edges: [edge('start', 'v')],
    };
    const rec = await validate({ info: async () => ({ ...makeInfo(validFlow), action: 'validate' }) });
    check('有问题警告但校验通过', rec.ok === true && rec.errors.length === 0 && rec.warnings.length === 1, JSON.stringify({ ok: rec.ok, e: rec.errors, w: rec.warnings }));
    check('警告日志已回传', rec.logs.some(l => l.includes('[warn]') && l.includes('未连接到流程')), JSON.stringify(rec.logs));
    check('结果携带 warnings', rec.message === '校验通过' && rec.warnings[0].includes('未连接到流程'), rec.message);

    const noStart = { nodes: [node('v', 'data.setVariable', { name: 'x', value: '1' })], edges: [] };
    const recBad = await validate({ info: async () => ({ ...makeInfo(noStart), action: 'validate' }) });
    check('缺少开始节点校验失败', recBad.ok === false && recBad.errors.some(e => e.includes('开始')), JSON.stringify(recBad.errors));
    check('错误日志已回传且带 errors', recBad.logs.some(l => l.includes('[error]')) && recBad.errors.length >= 1, JSON.stringify(recBad.logs));

    const missingReq = {
      nodes: [node('start', 'start'), node('v', 'data.setVariable', { name: '', value: '' })],
      edges: [edge('start', 'v')],
    };
    const recReq = await validate({ info: async () => ({ ...makeInfo(missingReq), action: 'validate' }) });
    check('必填参数为空校验失败', recReq.ok === false && recReq.errors.filter(e => e.includes('必填参数')).length === 2, JSON.stringify(recReq.errors));

    const recJson = await validate({ info: async () => ({ title: '', file: '', workflowJson: '{bad', variables: {} }) });
    check('校验遇到坏 JSON 报错', recJson.ok === false && recJson.message.includes('解析失败'), recJson.message);

    const recNull = await validate({ info: async () => null });
    check('校验非 CLI 模式报错', recNull.ok === false && recNull.message.includes('不是 CLI'), recNull.message);
  }

  console.log('\n[8] 终端内交互对话框（--交互）');
  {
    const makeIo = (lines: string[]) => {
      const prompts: string[] = [];
      const prints: string[] = [];
      const secrets: boolean[] = [];
      let i = 0;
      const io: TerminalIo = {
        prompt: async (text, opts) => {
          prompts.push(text);
          secrets.push(!!opts?.secret);
          if (i >= lines.length) throw new Error('EOF');
          return lines[i++];
        },
        print: (text) => { prints.push(text); },
      };
      return { io, prompts, prints, secrets };
    };

    // 确认框
    {
      const y = makeIo(['y']);
      const r1 = await terminalConfirm(y.io, { title: '继续？', message: '要执行吗' });
      check('confirm y → 确认', r1.confirmed === true && r1.canceled === false, JSON.stringify(r1));
      check('confirm 提示包含标题与说明', y.prompts[0].includes('继续？') && y.prompts[0].includes('要执行吗'), y.prompts[0]);

      const n = makeIo(['N']);
      const r2 = await terminalConfirm(n.io, { title: '确认' });
      check('confirm n → 取消', r2.confirmed === false && r2.canceled === false, JSON.stringify(r2));

      const enter = makeIo(['']);
      const r3 = await terminalConfirm(enter.io, { title: '确认' });
      check('confirm 直接回车 → 默认否', r3.confirmed === false && r3.canceled === false);

      const retry = makeIo(['maybe', 'yes']);
      const r4 = await terminalConfirm(retry.io, { title: '确认' });
      check('confirm 非法输入重问', r4.confirmed === true && retry.prompts.length === 2 && retry.prints.some(p => p.includes('y 或 n')), JSON.stringify({ p: retry.prompts.length, prints: retry.prints }));

      const eof = makeIo([]);
      const r5 = await terminalConfirm(eof.io, { title: '确认' });
      check('confirm EOF → 取消', r5.confirmed === false && r5.canceled === true);
    }

    // 输入框
    {
      const a = makeIo(['Alice']);
      const r1 = await terminalInput(a.io, { title: '请输入姓名', message: '用于测试', required: true });
      check('input 读取一行', r1.ok === true && r1.value === 'Alice' && r1.canceled === false, JSON.stringify(r1));

      const b = makeIo(['']);
      const r2 = await terminalInput(b.io, { title: '城市', defaultValue: '北京' });
      check('input 空行用默认值', r2.ok === true && r2.value === '北京', JSON.stringify(r2));

      const c = makeIo(['', 'Bob']);
      const r3 = await terminalInput(c.io, { title: '姓名', required: true });
      check('input 必填为空重问', r3.ok === true && r3.value === 'Bob' && c.prompts.length === 2 && c.prints.some(p => p.includes('必填')), JSON.stringify({ v: r3.value, p: c.prompts.length }));

      const d = makeIo(['secret123']);
      await terminalInput(d.io, { title: '密码', inputType: 'password' });
      check('input 密码带 secret 标记', d.secrets[0] === true);

      const e = makeIo([]);
      const r4 = await terminalInput(e.io, { title: '姓名' });
      check('input EOF → 取消', r4.ok === false && r4.canceled === true);
    }

    // 选择框
    {
      const opts = ['苹果', '香蕉', '橙子'];
      const a = makeIo(['2']);
      const r1 = await terminalSelect(a.io, { title: '选水果', options: opts });
      check('select 序号选值', r1.ok === true && r1.value === '香蕉', JSON.stringify(r1));
      check('select 提示列出全部选项', opts.every(o => a.prompts[0].includes(o)), a.prompts[0]);

      const b = makeIo(['9', '3']);
      const r2 = await terminalSelect(b.io, { title: '选水果', options: opts });
      check('select 非法序号重问', r2.ok === true && r2.value === '橙子' && b.prompts.length === 2, JSON.stringify({ v: r2.value, p: b.prompts.length }));

      const c = makeIo(['3,1,3']);
      const r3 = await terminalSelect(c.io, { title: '多选', options: opts, multiple: true });
      check('select 多选去重保序', r3.ok === true && JSON.stringify(r3.value) === JSON.stringify(['橙子', '苹果']), JSON.stringify(r3.value));

      const d = makeIo(['']);
      const r4 = await terminalSelect(d.io, { title: '选水果', options: opts });
      check('select 空行取消', r4.ok === false && r4.canceled === true && r4.value === '');
    }

    // 自定义表单
    {
      const fields = [
        { label: '姓名', type: 'text' as const, defaultValue: '', options: [], required: true },
        { label: '年龄', type: 'number' as const, defaultValue: '', options: [], required: false },
        { label: '同意', type: 'checkbox' as const, defaultValue: '是', options: [], required: false },
        { label: '颜色', type: 'select' as const, defaultValue: '红', options: ['红', '绿', '蓝'], required: false },
      ];
      const a = makeIo(['张三', 'abc', '30', 'y', '2']);
      const r1 = await terminalForm(a.io, { title: '登记', fields });
      check('form 收集并按类型转换', r1.ok === true && JSON.stringify(r1.values) === JSON.stringify({ 姓名: '张三', 年龄: 30, 同意: true, 颜色: '绿' }), JSON.stringify(r1));
      check('form 数字非法重问', a.prompts.length >= 5 && a.prints.some(p => p.includes('数字')), JSON.stringify({ p: a.prompts.length, prints: a.prints }));

      const b = makeIo(['李四', '', '', '']);
      const r2 = await terminalForm(b.io, { title: '登记', fields });
      check('form 默认值生效', r2.ok === true && r2.values.年龄 === null && r2.values.同意 === true && r2.values.颜色 === '红', JSON.stringify(r2.values));

      const c = makeIo([]);
      const r3 = await terminalForm(c.io, { title: '登记', fields });
      check('form EOF → 取消', r3.ok === false && r3.values === null && r3.canceled === true);
    }

    // 消息与文件路径
    {
      const a = makeIo(['/tmp/a.txt']);
      await terminalMessage(a.io, { title: '提示', message: '处理完成' });
      check('message 输出标题与内容', a.prints.some(p => p.includes('[提示]') && p.includes('处理完成')), JSON.stringify(a.prints));

      const p1 = makeIo(['D:\\a\\b.txt']);
      const r1 = await terminalPath(p1.io, { title: '打开文件', mode: 'openFile' });
      check('path 单文件', r1.canceled === false && r1.path === 'D:\\a\\b.txt' && r1.paths.length === 1, JSON.stringify(r1));

      const p2 = makeIo(['a.txt; b.txt']);
      const r2 = await terminalPath(p2.io, { title: '打开多个', mode: 'openFiles' });
      check('path 多文件分号分隔', r2.canceled === false && JSON.stringify(r2.paths) === JSON.stringify(['a.txt', 'b.txt']), JSON.stringify(r2));

      const p3 = makeIo(['']);
      const r3 = await terminalPath(p3.io, { title: '保存文件', mode: 'saveFile', defaultPath: 'C:\\out.txt' });
      check('path 空行默认值', r3.canceled === false && r3.path === 'C:\\out.txt', JSON.stringify(r3));

      const p4 = makeIo([]);
      const r4 = await terminalPath(p4.io, { title: '打开文件' });
      check('path EOF → 取消', r4.canceled === true && r4.paths.length === 0);
    }
  }

  console.log('\n[9] 命令组动作：nodes tree（清单树）与 undo/redo/history（内存文件系统）');
  {
    const files = new Map<string, string>();
    (globalThis as any).window = {
      electronAPI: {
        readFile: async (p: string) => { if (!files.has(p)) throw new Error(`ENOENT ${p}`); return files.get(p); },
        writeFile: async (p: string, content: string) => { files.set(p, content); },
      },
      rpaNext: {},
    };
    const flowPath = 'C:\\flows\\tree.rpa.json';
    const histPath = historyPathOf(flowPath);
    const mk = (id: string, activityType: string, label: string) => ({
      id, type: activityType === 'start' ? 'startEnd' : 'base', position: { x: 0, y: 0 },
      data: { label, activityType, config: {} },
    });
    const seed = {
      name: '树测试', variables: [], elements: [],
      nodes: [mk('start', 'start', '开始'), mk('c', 'flow.condition', '条件'), mk('k1', 'browser.click', '点击'), mk('e', 'flow.end', '结束'), mk('o1', 'data.setVariable', '游离步骤')],
      edges: [
        { id: 'e1', source: 'start', target: 'c', sourceHandle: 'default' },
        { id: 'e2', source: 'c', target: 'k1', sourceHandle: 'true' },
        { id: 'e3', source: 'c', target: 'e', sourceHandle: 'done' },
      ],
    };
    files.set(flowPath, JSON.stringify(seed, null, 2));
    const disk = () => JSON.parse(files.get(flowPath) || '{}');
    const hist = () => JSON.parse(files.get(histPath) || '{"entries":[],"index":-1}');
    const runAction = async (action: string, args: string[]) => {
      const rec = { ok: false, message: '', result: null as any, code: undefined as number | undefined, prints: [] as string[] };
      await runCliAction(
        {
          print: async (t: string) => { rec.prints.push(t); },
          log: async () => {},
          finished: async (ok: boolean, message: string, result: any, _e?: any, _w?: any, code?: number | null) => {
            rec.ok = ok; rec.message = message; rec.result = result; rec.code = code ?? undefined;
          },
        } as any,
        { action, args, cwd: 'C:\\flows' } as any,
      );
      return rec;
    };

    check('历史侧车文件名', histPath === 'C:\\flows\\tree.rpa.history.json', histPath);
    const tree = await runAction('nodes', ['tree', 'tree.rpa.json']);
    const text = tree.prints.join('\n');
    check('tree 成功并带流程名与开始节点', tree.ok === true && tree.prints[0].includes('树测试') && tree.prints[0].includes('start: start'), tree.prints.join(' | '));
    check('tree 根步骤编号 1/2（开始是固定行不编号）', ['1. 条件', '2. 结束'].every(s => text.includes(s)), text);
    check('tree 嵌套块标题与编号', text.includes('├─ if true') && text.includes('1.1. 点击') && text.includes('└─ if false  (empty)'), text);
    check('tree 标出未接入流程的步骤', text.includes('Not connected to the flow (will not run):') && text.includes('• 游离步骤'), text);
    check('tree --json 结构', tree.result?.startId === 'start' && tree.result?.steps?.length === 2 && tree.result?.steps?.[0]?.blocks?.[0]?.title === 'if true'
      && tree.result?.steps?.[0]?.blocks?.[0]?.steps?.[0]?.number === '1.1' && tree.result?.orphans?.length === 1, JSON.stringify(tree.result));

    const added = await runAction('nodes', ['add', 'tree.rpa.json', '--type', 'data.setVariable', '--label', 'X', '--after', 'start']);
    check('nodes add --after start 插到开始之后并接好线', added.ok === true && disk().nodes.some((n: any) => n.data.label === 'X')
      && disk().edges.some((e: any) => e.source === 'start' && e.target === disk().nodes.find((n: any) => n.data.label === 'X')?.id), added.message);
    const tree2 = await runAction('nodes', ['tree', 'tree.rpa.json']);
    const text2 = tree2.prints.join('\n');
    check('插入后 tree 顺序为 X → 条件', text2.includes('1. X ') && text2.includes('\n2. 条件'), text2);
    const orphanAdd = await runAction('nodes', ['add', 'tree.rpa.json', '--type', 'data.setVariable', '--label', 'Z', '--after', 'o1']);
    check('--after 未接入流程的节点 → 用法错误', orphanAdd.ok === false && orphanAdd.code === 2 && orphanAdd.message.includes('not connected'), orphanAdd.message);
    check('第一次修改记录 initial + edit', hist().entries.length === 2 && hist().index === 1 && hist().entries[0].kind === 'initial' && hist().entries[1].label.startsWith('nodes add'), JSON.stringify(hist().entries.map((e: any) => e.kind)));
    check('历史里的 initial 就是改前文件', JSON.stringify(hist().entries[0].flow) === JSON.stringify(seed));

    const renamed = await runAction('nodes', ['rename', 'tree.rpa.json', 'X', 'Y']);
    check('nodes rename 成功', renamed.ok === true && disk().nodes.some((n: any) => n.data.label === 'Y'), renamed.message);
    const listed = await runAction('history', ['list', 'tree.rpa.json']);
    check('history list 标出当前条目', listed.ok === true && listed.result?.index === 2 && listed.prints.some((l: string) => l.startsWith('* 2.')) && listed.prints.some((l: string) => l.includes('initial state')), listed.prints.join(' | '));
    const listedShort = await runAction('history', ['tree.rpa.json']);
    check('history <flow-file> 等价于 history list', listedShort.ok === true && listedShort.result?.index === 2 && listedShort.prints[0].startsWith('History:'), listedShort.message);

    const u1 = await runAction('history', ['undo', 'tree.rpa.json']);
    check('undo 撤销 rename', u1.ok === true && disk().nodes.some((n: any) => n.data.label === 'X') && u1.result?.index === 1 && u1.message.startsWith('Undone: nodes rename'), JSON.stringify({ m: u1.message, idx: u1.result?.index }));
    const u2 = await runAction('history', ['undo', 'tree.rpa.json']);
    check('undo 回到修改前', u2.ok === true && JSON.stringify(disk()) === JSON.stringify(hist().entries[0].flow) && disk().nodes.length === seed.nodes.length, JSON.stringify({ m: u2.message, n: disk().nodes.length }));
    const u3 = await runAction('history', ['undo', 'tree.rpa.json']);
    check('没有可撤销的 → 失败', u3.ok === false && u3.message === 'Nothing to undo', u3.message);
    const r1 = await runAction('history', ['redo', 'tree.rpa.json']);
    check('redo 重做 add', r1.ok === true && disk().nodes.some((n: any) => n.data.label === 'X') && r1.result?.index === 1, r1.message);

    const disabled = await runAction('nodes', ['disable', 'tree.rpa.json', 'X']);
    check('nodes disable 成功', disabled.ok === true && disk().nodes.find((n: any) => n.data.label === 'X')?.data?.disabled === true, disabled.message);
    check('撤销后再修改会丢弃可重做分支', hist().entries.length === 3 && hist().index === 2, JSON.stringify({ n: hist().entries.length, i: hist().index }));
    const r2 = await runAction('history', ['redo', 'tree.rpa.json']);
    check('没有可重做的 → 失败', r2.ok === false && r2.message === 'Nothing to redo', r2.message);

    // 模拟 GUI 在 CLI 之外保存了流程：撤销必须拒绝，--force 才继续
    const external = disk(); external.name = 'GUI 改过'; files.set(flowPath, JSON.stringify(external, null, 2));
    const u4 = await runAction('history', ['undo', 'tree.rpa.json']);
    check('外部修改后 undo 拒绝并提示 --force', u4.ok === false && u4.message.includes('--force') && disk().name === 'GUI 改过', u4.message);
    const u5 = await runAction('history', ['undo', 'tree.rpa.json', '--force']);
    check('--force 强制撤销', u5.ok === true && disk().name === '树测试' && disk().nodes.find((n: any) => n.data.label === 'X')?.data?.disabled !== true, u5.message);

    const cleared = await runAction('history', ['clear', 'tree.rpa.json']);
    check('history clear 清空', cleared.ok === true && hist().entries.length === 0 && hist().index === -1, JSON.stringify(hist()));
    const u6 = await runAction('history', ['undo', 'tree.rpa.json']);
    check('清空后无可撤销', u6.ok === false && u6.message === 'Nothing to undo', u6.message);

    const v = await runAction('vars', ['add', 'tree.rpa.json', '--name', 'city', '--type', 'string', '--default-value', '北京']);
    check('vars add 也记入历史', v.ok === true && hist().entries.length === 2 && hist().entries[1].label === 'vars add city', JSON.stringify(hist().entries.map((e: any) => e.label)));
    const u7 = await runAction('history', ['undo', 'tree.rpa.json']);
    check('undo 撤销 vars add', u7.ok === true && disk().variables.length === 0, u7.message);

    const badTree = await runAction('nodes', ['tree', 'nope.rpa.json']);
    check('tree 文件不存在 → 用法错误退出码 2', badTree.ok === false && badTree.code === 2, badTree.message);
  }

  console.log('\n[10] 用户在断点提示按 q 停止 → cancelled，退出码 130（与上游 robot/GUI 约定一致）');
  {
    const workflow = {
      name: '停止测试',
      nodes: [node('start', 'start'), node('n1', 'test.echo', { value: 'a' }), node('n2', 'test.echo', { value: 'b' }), node('end', 'flow.end')],
      edges: [edge('start', 'n1'), edge('n1', 'n2'), edge('n2', 'end')],
    };
    const prompts: string[] = [];
    const rec = await runWith(runCliFlow, {
      info: async () => ({ ...makeInfo(workflow), breakpoints: ['n2'] }),
      prompt: async (text: string) => { prompts.push(text); return 'q'; },
    });
    check('断点处提示一次并停止', prompts.length === 1 && prompts[0].startsWith('Breakpoint: next "n2"'), JSON.stringify(prompts));
    check('停止 = cancelled 而非普通失败', rec.ok === false && rec.message === 'Run stopped by user' && rec.code === 130 && rec.finishedCalls === 1, JSON.stringify({ ok: rec.ok, m: rec.message, code: rec.code }));
    check('停止前已执行的步骤不报错', !rec.logs.some(l => l.includes('[error]')), rec.logs.join(' | '));
    check('停住的那一步不再执行（n1 已跑、n2 未跑）', rec.variables?.echoed === 'a', JSON.stringify(rec.variables));

    const recRun = await runWith(runCliFlow, { info: async () => makeInfo(workflow) });
    check('正常跑完不传显式退出码（Rust 推导 0）', recRun.ok === true && recRun.code === undefined, JSON.stringify({ ok: recRun.ok, code: recRun.code }));
  }

  console.log(`\n结果：${passed} 通过，${failed} 失败`);
  if (failed > 0) process.exitCode = 1;
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
