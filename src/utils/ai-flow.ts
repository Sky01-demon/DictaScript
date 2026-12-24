/**
 * AI 生成流程 JSON → 画布 WorkflowData 的规整与预检。
 *
 * 设计目标：
 *  - 不认识的组件类型直接报错（避免画布上出现空节点）；
 *  - 补默认配置、补开始/结束节点、分支出口兜底；
 *  - 修正常见模型错误：单位写反（秒/毫秒）、kind/browserKind 别名、未知字段；
 *  - 生成 warning 列表（缺必填项、枚举值不合法、引用了未定义变量等），
 *    在「应用到画布」之前展示给用户核对；warning 不阻塞应用（用户可自行决定）。
 */
import { getActivityByType } from '../activities';
import { WorkflowData } from '../types';

export interface NormalizedAiFlow {
  workflow: WorkflowData;
  warnings: string[];
}

const START_END_TYPES = new Set(['start', 'flow.end']);
const BUILTIN_VARS = new Set(['pageId', 'pageTitle', 'pageUrl', '_screenshot', '_pageHtml', '_pageLinks', '_formFields']);
const VAR_DEFINING_KEYS = ['resultVariable', 'variableName', 'variable', 'saveAs', 'outputVariable'];

function isStartEndType(at: string, type?: string): boolean {
  return START_END_TYPES.has(at) || type === 'startEnd';
}

function makeEdgeId(): string {
  return `ai-e-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
}
function makeNodeId(): string {
  return `ai-n-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
}

function truncate(s: any, n = 60): string {
  const t = String(s ?? '').replace(/\s+/g, ' ').trim();
  return t.length > n ? t.slice(0, n - 1) + '…' : t;
}

function collectRefs(value: any, out: Set<string>, depth = 0): void {
  if (depth > 8 || value == null) return;
  if (typeof value === 'string') {
    const re = /\{\{\s*([^{}]+?)\s*\}\}/g;
    let m: RegExpExecArray | null;
    while ((m = re.exec(value))) {
      const expr = m[1].trim();
      const root = expr.match(/^[A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff]*/);
      if (root) out.add(root[0]);
    }
    return;
  }
  if (Array.isArray(value)) {
    value.forEach((v) => collectRefs(v, out, depth + 1));
    return;
  }
  if (typeof value === 'object') {
    Object.values(value).forEach((v) => collectRefs(v, out, depth + 1));
  }
}

export function normalizeAiFlow(raw: any): NormalizedAiFlow {
  const warnings: string[] = [];
  const warn = (msg: string) => {
    const s = String(msg || '').trim();
    if (s && !warnings.includes(s)) warnings.push(s);
  };
  if (!raw || !Array.isArray(raw.nodes) || !Array.isArray(raw.edges)) {
    throw new Error('AI 返回的流程缺少 nodes / edges');
  }
  const rawNodes: any[] = raw.nodes;
  // 注意：copy，避免 normalize 时修改 genRes.flow 原文（预览与真正应用会各调用一次）
  const rawEdges: any[] = raw.edges.map((e: any) => ({ ...(e || {}) }));
  const isStartEndNode = (activityType: string, type?: string) => isStartEndType(activityType, type);

  const unknown: string[] = [];
  const nodes: any[] = [];
  rawNodes.forEach((n: any, idx: number) => {
    const data = n?.data || {};
    const activityType = String(data.activityType || '');
    if (!isStartEndNode(activityType, n?.type)) {
      const def = getActivityByType(activityType);
      if (!def) {
        unknown.push(activityType || `(第 ${idx + 1} 个节点缺少 activityType)`);
        return;
      }
      const cfg: Record<string, any> = {};
      def.properties.forEach((p) => {
        if (p.defaultValue !== undefined) cfg[p.name] = p.defaultValue;
      });
      Object.assign(cfg, data.config || {});
      const label = String(data.label || def.label);

      // 别名：模型常把 browserKind 写成 kind（默认值里已有 browserKind，所以要对比原始 data.config）
      const rawCfg = data.config && typeof data.config === 'object' ? data.config : {};
      if (activityType === 'browser.open' && Object.prototype.hasOwnProperty.call(rawCfg, 'kind')) {
        if (!Object.prototype.hasOwnProperty.call(rawCfg, 'browserKind')) {
          cfg.browserKind = rawCfg.kind;
          warn(`步骤「${label}」: 已把不存在的字段 kind 纠正为 browserKind`);
        }
        delete cfg.kind;
      }

      // 删除组件不认识的字段（避免用户以为它生效了）
      const knownProps = new Map(def.properties.map((p) => [p.name, p]));
      Object.keys(cfg).forEach((key) => {
        if (!knownProps.has(key)) {
          delete cfg[key];
          warn(`步骤「${label}」(${activityType}) 的字段「${key}」不是 ${activityType} 的参数，已忽略`);
        }
      });

      // 必填项 / 枚举值检查
      def.properties.forEach((p) => {
        const v = cfg[p.name];
        if (p.required && (v === undefined || v === null || String(v).trim() === '')) {
          warn(`步骤「${label}」(${activityType}) 缺少必填项「${p.label || p.name}」`);
        }
        const opts = (p.options || []) as readonly { value: string; label: string }[];
        if (opts.length && v !== undefined && v !== null && String(v) !== '') {
          const ok = opts.some((o) => String(o.value) === String(v));
          if (!ok) {
            warn(`步骤「${label}」(${activityType}) 的「${p.label || p.name}」值 ${JSON.stringify(v)} 不在可选值 ${opts.map((o) => o.value).join('/')} 中`);
            if (p.defaultValue !== undefined) cfg[p.name] = p.defaultValue;
            else delete cfg[p.name];
          }
        }
      });

      // 常见单位错误自动修正：标签里写明 (毫秒) / (秒) 的字段
      def.properties.forEach((p) => {
        const v = cfg[p.name];
        if (typeof v !== 'number' || !isFinite(v)) return;
        const labelText = String(p.label || '');
        const dv = typeof p.defaultValue === 'number' ? p.defaultValue : undefined;
        if (labelText.includes('毫秒') && dv !== undefined && dv >= 1000 && v > 0 && v < 100) {
          cfg[p.name] = Math.round(v * 1000);
          warn(`步骤「${label}」的「${labelText}」单位是毫秒：已由 ${v} 自动换算为 ${cfg[p.name]}（默认 ${dv}）`);
        } else if (labelText.includes('秒') && !labelText.includes('毫秒') && dv !== undefined && dv > 0 && dv <= 600 && v >= 1000 && v % 1000 === 0) {
          cfg[p.name] = v / 1000;
          warn(`步骤「${label}」的「${labelText}」单位是秒：已由 ${v} 自动换算为 ${cfg[p.name]}（默认 ${dv}）`);
        }
      });

      nodes.push({
        id: String(n.id || makeNodeId()),
        type: 'base',
        position: { x: Number(n?.position?.x) || 400, y: Number(n?.position?.y) || 160 + idx * 110 },
        data: { label, activityType, config: cfg, outputs: data.outputs || {} },
      });
      return;
    }
    const at = activityType || (n?.type === 'startEnd' ? (idx === 0 ? 'start' : 'flow.end') : 'start');
    nodes.push({
      id: String(n.id || (at === 'start' ? 'start' : makeNodeId())),
      type: 'startEnd',
      position: { x: Number(n?.position?.x) || 400, y: Number(n?.position?.y) || 40 + idx * 110 },
      data: { label: String(data.label || (at === 'start' ? '开始' : '结束')), activityType: at, config: data.config || {}, outputs: data.outputs || {} },
    });
  });
  if (unknown.length) {
    throw new Error(`AI 返回了不存在的组件类型：${unknown.slice(0, 5).join('、')}${unknown.length > 5 ? ' 等' : ''}，请让它重新生成或手动修改`);
  }
  if (nodes.length === 0) throw new Error('AI 返回的流程没有可用节点');

  const validNodes: any[] = nodes;
  const nodeById = new Map(validNodes.map((n) => [n.id, n]));

  // 校验/过滤边
  const rawValidEdges = rawEdges.filter((e: any) => e?.source && e?.target);
  const edgesSrc = rawValidEdges.filter((e: any) => nodeById.has(String(e.source)) && nodeById.has(String(e.target)));
  if (edgesSrc.length !== rawValidEdges.length) {
    warn(`AI 返回了 ${rawValidEdges.length - edgesSrc.length} 条指向不存在节点的连线，已忽略`);
  }

  // 补开始节点
  let hasStart = validNodes.some((n) => n.data.activityType === 'start' || (n.type === 'startEnd' && n.data.activityType !== 'flow.end' && /开始|start/i.test(n.data.label)));
  if (!hasStart) {
    const first = validNodes[0];
    const startNode = {
      id: 'start', type: 'startEnd', position: { x: first.position.x, y: Math.max(40, first.position.y - 120) },
      data: { label: '开始', activityType: 'start', config: {}, outputs: {} },
    };
    validNodes.unshift(startNode);
    nodeById.set('start', startNode);
    edgesSrc.push({ id: makeEdgeId(), source: 'start', target: first.id, sourceHandle: 'default' });
    warn('AI 漏了开始节点，已自动补上');
  }
  // 补结束节点：从「没有出边」的末端节点接上（修正旧实现误把没有入边的头节点当末端的问题）
  let hasEnd = validNodes.some((n) => n.data.activityType === 'flow.end' || n.id === 'end');
  if (!hasEnd) {
    const hasOut = new Set(edgesSrc.map((e: any) => String(e.source)));
    const tails = validNodes.filter((n) => !hasOut.has(n.id) && n.data.activityType !== 'start');
    const tail = tails[tails.length - 1] || validNodes[validNodes.length - 1];
    const maxY = Math.max(...validNodes.map((n) => n.position.y));
    const endNode = {
      id: 'end', type: 'startEnd', position: { x: tail.position.x, y: maxY + 120 },
      data: { label: '结束', activityType: 'flow.end', config: {}, outputs: {} },
    };
    validNodes.push(endNode);
    nodeById.set('end', endNode);
    edgesSrc.push({ id: makeEdgeId(), source: tail.id, target: endNode.id, sourceHandle: 'default' });
    warn('AI 漏了结束节点，已自动补上');
  }

  // 分支节点 sourceHandle 兜底
  const branchOut: Record<string, { handles: string[]; fallback: Record<string, string[]> }> = {
    'flow.condition': { handles: ['true', 'false'], fallback: { true: ['true', 'yes', '真', '是'], false: ['false', 'no', '假', '否'] } },
    'flow.for': { handles: ['loop', 'done'], fallback: { loop: ['loop', 'body', 'continue', '循环', '循环体'], done: ['done', 'end', 'exit', '完成', '结束'] } },
    'flow.while': { handles: ['loop', 'done'], fallback: { loop: ['loop', 'body', 'continue', '循环', '循环体'], done: ['done', 'end', 'exit', '完成', '结束'] } },
    'flow.forEach': { handles: ['loop', 'done'], fallback: { loop: ['loop', 'body', 'continue', '循环', '循环体'], done: ['done', 'end', 'exit', '完成', '结束'] } },
    'flow.try': { handles: ['try', 'catch', 'finally'], fallback: { try: ['try', 'success', '成功'], catch: ['catch', 'error', '失败'], finally: ['finally', 'always', '完成'] } },
    'flow.retry': { handles: ['try', 'done', 'catch'], fallback: { try: ['try', '成功'], done: ['done', 'finish', '失败', '结束'], catch: ['catch', 'error', '异常'] } },
  };
  const outgoing = new Map<string, any[]>();
  edgesSrc.forEach((e: any) => {
    const list = outgoing.get(String(e.source)) || [];
    list.push(e);
    outgoing.set(String(e.source), list);
  });

  const edges = edgesSrc.map((e: any, i: number) => {
    const node = nodeById.get(String(e.source));
    const at = node?.data?.activityType;
    const spec = branchOut[at];
    let handle = e.sourceHandle ? String(e.sourceHandle) : '';
    if (spec) {
      const key = handle.toLowerCase();
      const matched = spec.handles.find((h) => h === key) || spec.handles.find((h) => (spec.fallback[h] || []).includes(key));
      if (matched) handle = matched;
    }
    if (!handle || handle === 'default') {
      const specForNode = node?.data?.activityType ? branchOut[node.data.activityType] : undefined;
      if (specForNode) {
        const siblings = (outgoing.get(String(e.source)) || []).filter((x: any) => nodeById.has(String(x.target)));
        const goodSiblings = siblings.filter((x: any) => x.sourceHandle && specForNode.handles.includes(String(x.sourceHandle).toLowerCase()));
        if (goodSiblings.length > 1) {
          const used = new Set(goodSiblings.map((x: any) => String(x.sourceHandle).toLowerCase()));
          const next = specForNode.handles.find((h) => !used.has(h));
          if (next) handle = next;
        } else if (siblings.length > 1) {
          const idxInSiblings = siblings.indexOf(e);
          handle = specForNode.handles[Math.min(Math.max(idxInSiblings, 0), specForNode.handles.length - 1)] || handle;
        }
      }
    }
    if (!handle) handle = 'default';
    return {
      id: String(e.id || makeEdgeId()),
      source: String(e.source),
      target: String(e.target),
      sourceHandle: handle,
      type: 'smoothstep',
      animated: true,
      style: { stroke: '#2f3d54', strokeWidth: 2 },
      markerEnd: { type: 'arrowclosed', color: '#2f3d54' },
    };
  });

  // 分支出口完整性提示（不阻塞）
  validNodes.forEach((n) => {
    const at = n.data.activityType;
    const spec = branchOut[at];
    if (!spec) return;
    const outs = edges.filter((e) => e.source === n.id);
    const handles = new Set(outs.map((e) => String(e.sourceHandle)));
    if (at === 'flow.condition') {
      if (!handles.has('true') && !handles.has('false')) warn(`条件节点「${n.data.label}」没有 true/false 分支，可能不会执行任何分支`);
      else if (!handles.has('false')) warn(`条件节点「${n.data.label}」缺少 false 分支；条件不成立时会直接继续后面的步骤`);
    } else if (['flow.for', 'flow.while', 'flow.forEach'].includes(at)) {
      if (!handles.has('loop')) warn(`循环节点「${n.data.label}」缺少 loop 出口，循环体不会执行`);
    }
  });

  // 变量引用检查：defined = 声明变量 + 节点写入的变量 + 引擎自动输出变量 + 内置页面变量
  const defined = new Set<string>(BUILTIN_VARS);
  if (Array.isArray(raw.variables)) {
    raw.variables.forEach((v: any) => {
      if (v && typeof v.name === 'string' && v.name.trim()) defined.add(v.name.trim());
    });
  }
  validNodes.forEach((n) => {
    const cfg = n.data.config || {};
    VAR_DEFINING_KEYS.forEach((k) => {
      if (typeof cfg[k] === 'string' && cfg[k].trim()) defined.add(cfg[k].trim());
    });
    if (n.data.activityType === 'data.setVariable' && typeof cfg.name === 'string' && cfg.name.trim()) defined.add(cfg.name.trim());
    const def = getActivityByType(n.data.activityType);
    if (def) (def.outputs || []).forEach((o) => defined.add(`${n.data.activityType.replace(/\./g, '_')}_${o.name}`));
  });
  const refs = new Set<string>();
  validNodes.forEach((n) => collectRefs(n.data.config || {}, refs));
  Array.from(refs).forEach((r) => {
    if (!defined.has(r) && !/^\s*(\d|true$|false$|null$|undefined$)/.test(r)) {
      warn(`引用了未定义的变量 {{${r}}}：它不会被赋值（需要在 variables 里声明，或由前面组件的 resultVariable / data.setVariable 写入）`);
    }
  });

  // 变量规整
  const vars = Array.isArray(raw.variables)
    ? raw.variables.filter((v: any) => v && typeof v.name === 'string' && v.name.trim()).map((v: any) => ({
        name: String(v.name).trim(),
        type: ['string', 'number', 'boolean', 'object', 'array', 'page', 'element'].includes(v.type) ? v.type : 'string',
        defaultValue: v.defaultValue,
        description: v.description ? String(v.description) : undefined,
      }))
    : [];

  const now = new Date().toISOString();
  const workflow: WorkflowData = {
    id: `ai-${Date.now().toString(36)}`,
    name: String(raw.name || 'AI 生成的流程'),
    description: String(raw.description || ''),
    nodes: validNodes,
    edges,
    variables: vars,
    elements: [],
    createdAt: now,
    updatedAt: now,
  };
  return { workflow, warnings };
}
