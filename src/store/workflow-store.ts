import { create } from 'zustand';
import { Node, Edge } from '@xyflow/react';
import { WorkflowData, Variable, RpaElement } from '../types';
import { generateId } from '../utils/id-generator';
import {
  anchorBefore, buildFlowTree, cloneClipboard, duplicateStep as duplicateStepIn, freeSpotNear,
  insertStep as insertStepIn, isProtectedStartNode, moveStep as moveStepIn, pasteStep as pasteStepIn,
  removeStep as removeStepIn, removeSteps as removeStepsIn, subtreeIdsOf, type StepTarget,
} from '../utils/flow-tree';

/** 撤销栈快照：普通编辑只存节点/连线；AI 应用到画布时额外存变量/元素/流程元信息，Ctrl+Z 时一起恢复。 */
interface WorkflowHistorySnapshot {
  nodes: Node[];
  edges: Edge[];
  variables?: Variable[];
  elements?: RpaElement[];
  workflow?: WorkflowData;
}

interface WorkflowState {
  // Current workflow
  workflow: WorkflowData;
  nodes: Node[];
  edges: Edge[];
  variables: Variable[];
  elements: RpaElement[];

  // History for undo/redo
  history: WorkflowHistorySnapshot[];
  historyIndex: number;
  redoStack: WorkflowHistorySnapshot[];

  // Selection
  selectedNodeId: string | null;

  // 剪贴板：复制/粘贴节点（放在 store 里，画布与快捷键共用同一份）
  clipboard: { nodes: Node[]; edges: Edge[] } | null;

  // Actions
  setNodes: (nodes: Node[]) => void;
  setEdges: (edges: Edge[]) => void;
  addNode: (node: Node) => void;
  updateNodeData: (nodeId: string, data: any) => void;
  removeNode: (nodeId: string) => void;
  /** 批量删除节点和它们两端的所有连线（只记一次撤销）；返回实际删除的节点数 */
  removeNodes: (nodeIds: string[]) => number;
  addEdge: (edge: Edge) => void;
  removeEdge: (edgeId: string) => void;
  selectNode: (nodeId: string | null) => void;

  /** 重命名节点（只改 label，component 类型不变） */
  renameNode: (nodeId: string, label: string) => void;
  /** 禁用/启用节点：禁用的节点运行时会跳过 */
  setNodeDisabled: (nodeId: string, disabled: boolean) => void;
  toggleNodeDisabled: (nodeId: string) => void;
  /** 复制选中的节点到剪贴板（默认复制当前选中；可传列表） */
  copyNodes: (nodeIds?: string[]) => number;
  /** 把剪贴板内容粘贴出来，返回新节点 id 列表 */
  pasteNodes: (offset?: { x: number; y: number }) => string[];
  /** 复制节点（含下游连线）并立即插入画布 */
  duplicateNode: (nodeId: string) => string | null;
  /** 清单里点选一步：同时同步画布的选中标记，切回画布选中的还是这一步 */
  selectNodeOnly: (nodeId: string | null) => void;
  /** 清单里 Ctrl/⌘ 单击：切换一步的选中状态；多选时 selectedNodeId 为空，只剩一步时同步主选中 */
  toggleNodeSelection: (nodeId: string) => void;

  // 清单模式的步骤编辑（见 utils/flow-tree.ts）：增删挪都会自动接好上下游连线
  /** 把新节点插到某个块的第 index 步之前 */
  insertStep: (node: Node, target: StepTarget) => boolean;
  /** 把已有步骤（连同内嵌块）挪到另一个位置 */
  moveStep: (nodeId: string, target: StepTarget) => boolean;
  /** 删掉步骤及内嵌块并接上上下游；返回删掉的节点数 */
  removeStep: (nodeId: string) => number;
  /** 清单里批量删除步骤（连同内嵌块，自动接好剩余步骤，只记一次撤销）；返回删掉的节点数 */
  removeSteps: (nodeIds: string[]) => number;
  /** 粘贴到指定位置 */
  pasteStep: (target: StepTarget) => string[];
  /** 在原步骤后面复制一份（连同内嵌块） */
  duplicateStep: (nodeId: string) => string | null;
  /** 复制一个步骤及内嵌块到剪贴板 */
  copyStep: (nodeId: string) => number;
  /** 粘贴 / 双击添加的默认位置：选中了就插在它后面，否则追加到主流程末尾 */
  targetAfterSelected: () => StepTarget;

  // Variable management
  addVariable: (variable: Variable) => void;
  updateVariable: (name: string, updates: Partial<Variable>) => void;
  removeVariable: (name: string) => void;
  /** 重命名变量并同步改写流程配置里的 {{旧变量名}} 引用；保留原来的值和类型 */
  renameVariable: (oldName: string, newName: string) => boolean;

  // Element library
  addElement: (element: RpaElement) => void;
  updateElement: (id: string, updates: Partial<RpaElement>) => void;
  removeElement: (id: string) => void;

  // History
  pushHistory: () => void;
  undo: () => void;
  redo: () => void;

  // Workflow management
  setWorkflow: (workflow: WorkflowData) => void;
  saveWorkflow: () => string;
  loadWorkflow: (json: string, opts?: { keepUndo?: boolean }) => boolean;
  newWorkflow: () => void;
  updateWorkflowName: (name: string) => void;

  // File path
  filePath: string | null;
  setFilePath: (path: string | null) => void;
}

const defaultWorkflow: WorkflowData = {
  id: generateId(),
  name: '新建流程',
  description: '',
  nodes: [],
  edges: [],
  variables: [],
  createdAt: new Date().toISOString(),
  updatedAt: new Date().toISOString(),
};

const startNode = (): Node => ({
  id: 'start',
  type: 'startEnd',
  position: { x: 400, y: 40 },
  data: { label: '开始', activityType: 'start', config: {}, outputs: {} },
});

/** 节点是否被禁用（禁用 = 运行时跳过，但连线保留） */
function isDisabled(node: Node | undefined): boolean {
  return (node?.data as any)?.disabled === true;
}

/** 把节点选中标记整理成「只选中 nodeId」（nodeId 为 null 时全部取消），供单选类操作复用。 */
function withSingleSelection(nodes: Node[], nodeId: string | null): Node[] {
  return nodes.map(n => {
    const selected = nodeId !== null && n.id === nodeId;
    return (n.selected ?? false) === selected ? n : { ...n, selected };
  });
}

/** 重命名变量时，只替换 {{...}} 里的变量根名，不改普通文案/对象属性名。 */
function renameVariableRefs(value: any, oldName: string, newName: string): any {
  if (typeof value === 'string') {
    if (!value.includes('{{')) return value;
    const esc = oldName.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    // 前一个字符不能是 .（避免把 obj.old 的属性名也改掉）；后面允许 . / [，
    // 因为 {{old.data}}、{{old[0]}} 的根变量也要跟着改名。
    const token = new RegExp(`(^|[^.\\p{L}\\p{N}_])${esc}(?=$|[^\\p{L}\\p{N}_])`, 'gu');
    return value.replace(/\{\{([^{}]+)\}\}/g, (_whole, expr: string) =>
      `{{${expr.replace(token, (_m: string, pre: string) => pre + newName)}}}`);
  }
  if (Array.isArray(value)) return value.map(v => renameVariableRefs(v, oldName, newName));
  if (value && typeof value === 'object') {
    const out: Record<string, any> = {};
    let changed = false;
    for (const [k, v] of Object.entries(value)) {
      const next = renameVariableRefs(v, oldName, newName);
      out[k] = next;
      if (next !== v) changed = true;
    }
    return changed ? out : value;
  }
  return value;
}

export const useWorkflowStore = create<WorkflowState>((set, get) => ({
  workflow: defaultWorkflow,
  nodes: [startNode()],
  edges: [],
  variables: [],
  elements: [],
  history: [],
  historyIndex: -1,
  redoStack: [],
  selectedNodeId: null,
  clipboard: null,
  filePath: null,

  setNodes: (nodes) => {
    set({ nodes });
  },

  setEdges: (edges) => {
    set({ edges });
  },

  addNode: (node) => {
    const { nodes } = get();
    get().pushHistory();
    set({ nodes: [...nodes, node] });
  },

  updateNodeData: (nodeId, data) => {
    const { nodes } = get();
    set({
      nodes: nodes.map(n =>
        n.id === nodeId ? { ...n, data: { ...n.data, ...data } } : n
      ),
    });
  },

  removeNode: (nodeId) => {
    const { nodes, edges } = get();
    const target = nodes.find(n => n.id === nodeId);
    if (!target || isProtectedStartNode(target)) return;
    get().pushHistory();
    set({
      nodes: nodes.filter(n => n.id !== nodeId),
      edges: edges.filter(e => e.source !== nodeId && e.target !== nodeId),
      selectedNodeId: get().selectedNodeId === nodeId ? null : get().selectedNodeId,
    });
  },

  removeNodes: (nodeIds) => {
    const { nodes, edges, selectedNodeId } = get();
    const nodeById = new Map(nodes.map(n => [n.id, n]));
    const ids = new Set((nodeIds || []).filter(id => {
      const node = nodeById.get(id);
      return !!node && !isProtectedStartNode(node);
    }));
    if (ids.size === 0) return 0;
    const removed = nodes.filter(n => ids.has(n.id)).length;
    if (removed === 0) return 0;
    const keepPrimary = selectedNodeId && !ids.has(selectedNodeId) && nodes.some(n => n.id === selectedNodeId)
      ? selectedNodeId : null;
    get().pushHistory();
    set({
      nodes: nodes.filter(n => !ids.has(n.id)).map(n => {
        const selected = n.id === keepPrimary;
        return (n.selected ?? false) === selected ? n : { ...n, selected };
      }),
      edges: edges.filter(e => !ids.has(e.source) && !ids.has(e.target)),
      selectedNodeId: keepPrimary,
    });
    return removed;
  },

  addEdge: (edge) => {
    const { edges } = get();
    get().pushHistory();
    set({ edges: [...edges, edge] });
  },

  removeEdge: (edgeId) => {
    const { edges } = get();
    get().pushHistory();
    set({ edges: edges.filter(e => e.id !== edgeId) });
  },

  selectNode: (nodeId) => {
    const { nodes } = get();
    set({ selectedNodeId: nodeId, nodes: withSingleSelection(nodes, nodeId) });
  },

  renameNode: (nodeId, label) => {
    const next = String(label || '').trim();
    if (!next) return;
    get().updateNodeData(nodeId, { label: next, customLabel: true });
  },

  setNodeDisabled: (nodeId, disabled) => {
    const target = get().nodes.find(n => n.id === nodeId);
    if (!target || isProtectedStartNode(target)) return;
    get().pushHistory();
    get().updateNodeData(nodeId, { disabled });
  },

  toggleNodeDisabled: (nodeId) => {
    const node = get().nodes.find(n => n.id === nodeId);
    if (!node || isProtectedStartNode(node)) return;
    get().setNodeDisabled(nodeId, !isDisabled(node));
  },

  copyNodes: (nodeIds) => {
    const { nodes, edges, selectedNodeId } = get();
    const markedIds = nodes.filter(n => n.selected).map(n => n.id);
    const ids = nodeIds && nodeIds.length
      ? new Set(nodeIds)
      : new Set(markedIds.length > 0 ? markedIds : (selectedNodeId ? [selectedNodeId] : []));
    // 快照当前应选中的节点：显式列表优先，其次画布框选标记，最后兼容旧的 selectedNodeId。
    const picked = nodes.filter(n => ids.has(n.id) && !isProtectedStartNode(n));
    if (picked.length === 0) return 0;
    const pickedIds = new Set(picked.map(n => n.id));
    // 只保留「两端都在选中集合内」的连线，避免复制出来的节点仍连着原来的上游
    const innerEdges = edges.filter(e => pickedIds.has(e.source) && pickedIds.has(e.target));
    set({ clipboard: { nodes: picked.map(n => ({ ...n, data: { ...(n.data as any) } })), edges: innerEdges } });
    return picked.length;
  },

  pasteNodes: (offset = { x: 40, y: 40 }) => {
    const clip = get().clipboard;
    if (!clip || clip.nodes.length === 0) return [];
    get().pushHistory();
    // 每次粘贴都重新生成 id（同一份剪贴板可以粘贴多次，id 不能撞）
    const clone = cloneClipboard(clip, offset);
    const { nodes, edges } = get();
    const firstId = clone.nodes[0]?.id ?? null;
    set({
      nodes: withSingleSelection([...nodes, ...clone.nodes], firstId),
      edges: [...edges, ...clone.edges],
      selectedNodeId: firstId,
    });
    // 剪贴板保留，方便连续粘贴
    return clone.nodes.map(n => n.id);
  },

  duplicateNode: (nodeId) => {
    const node = get().nodes.find(n => n.id === nodeId);
    if (!node || isProtectedStartNode(node)) return null;
    get().pushHistory();
    const newId = generateId();
    const newNode: Node = {
      ...node,
      id: newId,
      position: { x: (node.position?.x || 0) + 40, y: (node.position?.y || 0) + 40 },
      selected: false,
      data: JSON.parse(JSON.stringify(node.data ?? {})),
    };
    set({ nodes: withSingleSelection([...get().nodes, newNode], newId), selectedNodeId: newId });
    return newId;
  },

  /** 在全部块（主流程、内嵌、未接入）里找某个步骤所在的位置 */
  targetAfterSelected: () => {
    const { nodes, edges, selectedNodeId } = get();
    if (!selectedNodeId) return { parentId: null, handle: null, index: -1 };
    const tree = buildFlowTree(nodes, edges);
    const walk = (b: { parentId: string | null; handle: string | null; steps: any[] }): StepTarget | null => {
      const index = b.steps.findIndex(s => s.id === selectedNodeId);
      if (index >= 0) return { parentId: b.parentId, handle: b.handle, index: index + 1 };
      for (const s of b.steps) for (const child of s.blocks) {
        const hit = walk(child);
        if (hit) return hit;
      }
      return null;
    };
    return walk(tree.root) || tree.orphans.map(walk).find(Boolean) || { parentId: null, handle: null, index: -1 };
  },

  selectNodeOnly: (nodeId) => {
    const { nodes } = get();
    set({ selectedNodeId: nodeId, nodes: withSingleSelection(nodes, nodeId) });
  },

  toggleNodeSelection: (nodeId) => {
    const { nodes, selectedNodeId } = get();
    const target = nodes.find(n => n.id === nodeId);
    if (!target || isProtectedStartNode(target)) return;
    // 以节点选中标记为准（兼容画布框选），再把主选中节点也算进来。
    const selected = new Set(nodes.filter(n => n.selected && !isProtectedStartNode(n)).map(n => n.id));
    const primary = selectedNodeId ? nodes.find(n => n.id === selectedNodeId) : undefined;
    if (primary && !isProtectedStartNode(primary)) selected.add(primary.id);
    if (selected.has(nodeId)) selected.delete(nodeId);
    else selected.add(nodeId);
    const ids = [...selected];
    set({
      selectedNodeId: ids.length === 1 ? ids[0] : null,
      nodes: nodes.map(n => (n.selected === selected.has(n.id) ? n : { ...n, selected: selected.has(n.id) })),
    });
  },

  insertStep: (node, target) => {
    const { nodes, edges } = get();
    // 新节点挨着它逻辑上的「上一步」放到画布上，别压到别人
    const anchor = anchorBefore(nodes, edges, target);
    const placed: Node = { ...node, position: freeSpotNear(nodes, anchor) };
    const res = insertStepIn(nodes, edges, placed, target);
    if (!res.ok) return false;
    get().pushHistory();
    set({ nodes: withSingleSelection(res.nodes, node.id), edges: res.edges, selectedNodeId: node.id });
    return true;
  },

  moveStep: (nodeId, target) => {
    const { nodes, edges } = get();
    const res = moveStepIn(nodes, edges, nodeId, target);
    if (!res.ok || res.edges === edges) return res.ok;
    get().pushHistory();
    set({ nodes: withSingleSelection(res.nodes, nodeId), edges: res.edges, selectedNodeId: nodeId });
    return true;
  },

  removeStep: (nodeId) => {
    const { nodes, edges, selectedNodeId } = get();
    const res = removeStepIn(nodes, edges, nodeId);
    if (!res.ok) return 0;
    get().pushHistory();
    set({
      nodes: res.nodes,
      edges: res.edges,
      selectedNodeId: selectedNodeId === nodeId ? null : selectedNodeId,
    });
    return res.removed;
  },

  removeSteps: (nodeIds) => {
    const { nodes, edges } = get();
    const res = removeStepsIn(nodes, edges, nodeIds);
    if (!res.ok || res.removed === 0) return 0;
    get().pushHistory();
    set({
      nodes: res.nodes.map(n => (n.selected ? { ...n, selected: false } : n)),
      edges: res.edges,
      selectedNodeId: null,
    });
    return res.removed;
  },

  pasteStep: (target) => {
    const { nodes, edges, clipboard } = get();
    const res = pasteStepIn(nodes, edges, clipboard, target);
    if (!res.ok) return [];
    get().pushHistory();
    const firstId = res.ids[0] ?? null;
    set({ nodes: withSingleSelection(res.nodes, firstId), edges: res.edges, selectedNodeId: firstId });
    return res.ids;
  },

  duplicateStep: (nodeId) => {
    const { nodes, edges } = get();
    const res = duplicateStepIn(nodes, edges, nodeId);
    if (!res.ok || !res.id) return null;
    get().pushHistory();
    set({ nodes: withSingleSelection(res.nodes, res.id), edges: res.edges, selectedNodeId: res.id });
    return res.id;
  },

  copyStep: (nodeId) => {
    const { nodes, edges } = get();
    const node = nodes.find(n => n.id === nodeId);
    if (!node || isProtectedStartNode(node)) return 0;
    const ids = subtreeIdsOf(buildFlowTree(nodes, edges), nodeId);
    return get().copyNodes([...ids]);
  },

  addVariable: (variable) => {
    const { variables } = get();
    // 同名去重：属性面板逐键登记 / 运行时 onVariableChange 反复上报，都会走到这里。
    // 不去重的话「设置变量」节点每跑一次就把变量面板加长一条（同名变量一堆，改值只能改到其中一条）。
    if (variables.some(v => v.name === variable.name)) {
      const name = variable.name;
      set({
        variables: variables.map(v =>
          v.name === name ? { ...v, ...variable, type: variable.type || v.type } : v
        ),
      });
      return;
    }
    set({ variables: [...variables, variable] });
  },

  updateVariable: (name, updates) => {
    const { variables } = get();
    set({
      variables: variables.map(v => v.name === name ? { ...v, ...updates } : v),
    });
  },

  removeVariable: (name) => {
    const { variables } = get();
    set({ variables: variables.filter(v => v.name !== name) });
  },

  renameVariable: (oldName, newName) => {
    const nextName = newName.trim();
    const { variables, nodes } = get();
    if (!nextName) return false;
    if (nextName === oldName) return true;
    if (!variables.some(v => v.name === oldName)) return false;
    if (variables.some(v => v.name === nextName)) return false;
    set({
      variables: variables.map(v => v.name === oldName ? { ...v, name: nextName } : v),
      nodes: nodes.map(n => ({ ...n, data: renameVariableRefs(n.data, oldName, nextName) })),
    });
    return true;
  },

  addElement: (element) => {
    const { elements } = get();
    set({ elements: [...elements, element] });
  },

  updateElement: (id, updates) => {
    const { elements } = get();
    set({ elements: elements.map(e => e.id === id ? { ...e, ...updates } : e) });
  },

  removeElement: (id) => {
    const { elements } = get();
    set({ elements: elements.filter(e => e.id !== id) });
  },

  pushHistory: () => {
    const { nodes, edges, variables, elements, workflow, history, historyIndex } = get();
    const newHistory = history.slice(0, historyIndex + 1);
    // 快照也保存变量/元素/流程元信息，否则变量新增/改名/删除声称支持撤销但实际回不去
    newHistory.push({
      nodes: [...nodes], edges: [...edges],
      variables: [...variables], elements: [...elements], workflow: { ...workflow },
    });
    // Keep max 50 history states
    if (newHistory.length > 50) newHistory.shift();
    set({ history: newHistory, historyIndex: newHistory.length - 1, redoStack: [] });
  },

  undo: () => {
    const { history, historyIndex, nodes, edges, redoStack, variables, elements, workflow } = get();
    if (historyIndex < 0) return;

    const prev = history[historyIndex];
    const currentSelected = get().selectedNodeId;
    const restoredSelected = prev.nodes.filter(n => n.selected && !isProtectedStartNode(n));
    let nextSelected = currentSelected && prev.nodes.some(n => n.id === currentSelected) ? currentSelected : null;
    // 批量删除后撤销时 selectedNodeId 为空，但快照里的多选标记要原样保留；
    // 只恢复出一个步骤时补回主选中，避免属性面板/复制按钮误以为没有选中。
    if (!nextSelected && restoredSelected.length === 1) nextSelected = restoredSelected[0].id;
    set({
      nodes: nextSelected ? withSingleSelection(prev.nodes, nextSelected) : prev.nodes,
      edges: prev.edges,
      ...(prev.variables ? { variables: prev.variables } : {}),
      ...(prev.elements ? { elements: prev.elements } : {}),
      ...(prev.workflow ? { workflow: prev.workflow } : {}),
      historyIndex: historyIndex - 1,
      redoStack: [...redoStack, { nodes: [...nodes], edges: [...edges], variables: [...variables], elements: [...elements], workflow: { ...workflow } }],
      // 撤销可能删掉刚才选中的新节点（如 Ctrl+D 生成的副本）；清掉悬空选择，
      // 否则随后 Ctrl+C / Delete 会对着一个不存在的 id 操作。
      selectedNodeId: nextSelected,
    });
  },

  redo: () => {
    // 重做 = 把历史指针往回推一格，用的是 undo 当初存下的快照。
    // 不能再往 history 里追加一份（老实现在这里 push，导致：① 重做后第一次撤销点不动，
    // 因为 history[historyIndex] 正好是刚恢复的那份状态；② 反复重做/撤销让历史无限膨胀，
    // 每次都是整份节点+连线的拷贝，长会话白吃内存，还绕过了 pushHistory 的 50 条上限）。
    const { history, historyIndex, redoStack } = get();
    if (redoStack.length === 0) return;

    const next = redoStack[redoStack.length - 1];
    const currentSelected = get().selectedNodeId;
    const restoredSelected = next.nodes.filter(n => n.selected && !isProtectedStartNode(n));
    let nextSelected = currentSelected && next.nodes.some(n => n.id === currentSelected) ? currentSelected : null;
    if (!nextSelected && restoredSelected.length === 1) nextSelected = restoredSelected[0].id;
    set({
      nodes: nextSelected ? withSingleSelection(next.nodes, nextSelected) : next.nodes,
      edges: next.edges,
      ...(next.variables ? { variables: next.variables } : {}),
      ...(next.elements ? { elements: next.elements } : {}),
      ...(next.workflow ? { workflow: next.workflow } : {}),
      historyIndex: Math.min(historyIndex + 1, history.length - 1),
      redoStack: redoStack.slice(0, -1),
      selectedNodeId: nextSelected,
    });
  },

  setWorkflow: (workflow) => {
    set({
      workflow,
      nodes: workflow.nodes as Node[],
      edges: workflow.edges as Edge[],
      variables: workflow.variables,
      elements: workflow.elements || [],
    });
  },

  saveWorkflow: () => {
    const { nodes, edges, variables, elements, workflow } = get();
    const data: WorkflowData = {
      ...workflow,
      nodes: nodes as any,
      edges: edges as any,
      variables,
      elements,
      updatedAt: new Date().toISOString(),
    };
    return JSON.stringify(data, null, 2);
  },

  loadWorkflow: (json, opts) => {
    try {
      const data: WorkflowData = JSON.parse(json);
      if (!data || typeof data !== 'object') throw new Error('不是流程文件');
      if (!Array.isArray(data.nodes)) throw new Error('流程文件里没有节点列表');
      const prev = get();
      // AI 应用到画布时传 keepUndo：把替换前的节点/连线压入撤销栈，应用后仍可按 Ctrl+Z 撤销
      const keep = !!opts?.keepUndo && Array.isArray(prev.nodes) && prev.nodes.length > 0;
      let history = prev.history || [];
      let historyIndex = prev.historyIndex;
      if (keep) {
        history = [...history.slice(0, historyIndex + 1), {
          nodes: [...prev.nodes],
          edges: [...prev.edges],
          variables: [...(prev.variables || [])],
          elements: [...(prev.elements || [])],
          workflow: { ...prev.workflow },
        }];
        if (history.length > 50) history.shift();
        historyIndex = history.length - 1;
      } else {
        history = [];
        historyIndex = -1;
      }
      set({
        workflow: {
          ...defaultWorkflow,
          ...data,
          nodes: data.nodes,
          edges: Array.isArray(data.edges) ? data.edges : [],
        },
        nodes: data.nodes as Node[],
        edges: (Array.isArray(data.edges) ? data.edges : []) as Edge[],
        variables: Array.isArray(data.variables) ? data.variables : [],
        elements: Array.isArray(data.elements) ? data.elements : [],
        history,
        historyIndex,
        redoStack: [],
        selectedNodeId: null,
      });
      return true;
    } catch (e: any) {
      console.error('Failed to load workflow:', e);
      return false;
    }
  },

  newWorkflow: () => {
    set({
      workflow: { ...defaultWorkflow, id: generateId(), createdAt: new Date().toISOString() },
      nodes: [startNode()],
      edges: [],
      variables: [],
      elements: [],
      history: [],
      historyIndex: -1,
      redoStack: [],
      selectedNodeId: null,
      filePath: null,
    });
  },

  updateWorkflowName: (name) => {
    const { workflow } = get();
    set({ workflow: { ...workflow, name } });
  },

  setFilePath: (path) => {
    set({ filePath: path });
  },
}));
