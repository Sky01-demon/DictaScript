/**
 * 把 Python 后端「全局桌面录制」的步骤转成流程节点 / 连线。
 *
 * 与旧的界面内录制（src/engines/recorder.ts）区别：
 *  - 旧录制只在 Free-RPA 窗口内抓 DOM 事件；
 *  - 全局录制由 Python 后端用 pynput 抓整个 Windows 桌面的鼠标/键盘，能直接录其他软件里的操作。
 *
 * 生成节点仍复用现有桌面组件（desktop.mouseClick / keyboard / hotkey / scroll / window 与 flow.wait），
 * 这样在 Next 版里由 Python 桌面命令执行，在 Electron 版里也是熟悉的组件。
 */
import { getActivityByType } from '../activities';

export interface DesktopRecordedStep {
  kind: 'click' | 'text' | 'hotkey' | 'key' | 'scroll' | string;
  ts: number;
  x?: number;
  y?: number;
  button?: string;
  text?: string;
  keys?: string;
  key?: string;
  mods?: string[];
  direction?: string;
  amount?: number;
  window?: { hwnd?: number; title?: string; processName?: string };
}

const AUTOWAIT_THRESHOLD_MS = 800;

function genId(prefix = 'n'): string {
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
}

function isOwnWindowTitle(title: string): boolean {
  // DictaScript is the current visible brand; Free-RPA is kept for legacy window titles.
  return title.includes('DictaScript') || title.includes('Free-RPA');
}

function isOwnAppStep(step: DesktopRecordedStep): boolean {
  const title = String(step.window?.title || '');
  const proc = String(step.window?.processName || '').toLowerCase();
  return isOwnWindowTitle(title) || proc.includes('free-rpa');
}

function makeEdge(source: string, target: string) {
  return {
    id: genId('e'),
    source,
    target,
    sourceHandle: 'default',
    type: 'smoothstep',
    animated: true,
    style: { stroke: '#2f3d54', strokeWidth: 2 },
    markerEnd: { type: 'arrowclosed', color: '#2f3d54' },
  } as any;
}

function makeNode(label: string, activityType: string, config: Record<string, any>, y: number, x = 400) {
  const def = getActivityByType(activityType);
  const base: Record<string, any> = {};
  def?.properties.forEach((p) => {
    if (p.defaultValue !== undefined) base[p.name] = p.defaultValue;
  });
  return {
    id: genId(),
    type: 'base',
    position: { x, y },
    data: { label, activityType, config: { ...base, ...config }, outputs: {} },
  } as any;
}

const KEY_LABEL: Record<string, string> = {
  enter: '回车', tab: 'Tab', esc: 'Esc', backspace: '退格', delete: 'Delete', space: '空格',
  up: '↑', down: '↓', left: '←', right: '→', home: 'Home', end: 'End',
  pageup: 'PageUp', pagedown: 'PageDown', insert: 'Insert', printscreen: 'PrintScreen',
};

/**
 * @param steps 后端 recorder.stop 返回的 steps
 * @param opts  带 start/end 节点、自动补等待、切换窗口时自动激活
 */
export function generateWorkflowFromDesktopSteps(
  steps: DesktopRecordedStep[],
  opts: { withStartEnd?: boolean; autoWait?: boolean; activateWindows?: boolean } = {},
): { nodes: any[]; edges: any[]; stepCount: number; droppedOwnAppClicks: number } {
  const withStartEnd = opts.withStartEnd !== false;
  const autoWait = opts.autoWait !== false;
  const activateWindows = opts.activateWindows !== false;

  // 点击「停止录制」本身会被全局录制抓到（它发生在 stop 命令之前）；把本应用窗口内的点击过滤掉
  const usable = (steps || []).filter((s) => !(s.kind === 'click' && isOwnAppStep(s)));
  const droppedOwnAppClicks = (steps || []).filter((s) => s.kind === 'click' && isOwnAppStep(s)).length;
  if (usable.length === 0) return { nodes: [], edges: [], stepCount: 0, droppedOwnAppClicks };

  const nodes: any[] = [];
  const edges: any[] = [];
  let lastNodeId: string | null = null;
  let y = 60;

  if (withStartEnd) {
    nodes.push({
      id: 'start', type: 'startEnd', position: { x: 400, y: 40 },
      data: { label: '开始', activityType: 'start', config: {}, outputs: {} },
    });
    lastNodeId = 'start';
    y = 160;
  }

  const chain = (node: any) => {
    if (lastNodeId) edges.push(makeEdge(lastNodeId, node.id));
    lastNodeId = node.id;
  };

  let lastTs = usable[0].ts;
  let currentWindow = '';
  for (const step of usable) {
    const ts = Number(step.ts) || 0;
    const gap = ts - lastTs;
    if (autoWait && lastNodeId && gap > AUTOWAIT_THRESHOLD_MS) {
      const waitMs = Math.round(gap / 100) * 100;
      const waitNode = makeNode(`等待 ${(waitMs / 1000).toFixed(1)} 秒`, 'flow.wait', { duration: waitMs }, y);
      chain(waitNode);
      nodes.push(waitNode);
      y += 110;
    }
    lastTs = ts;

    // 窗口切换时先激活对应窗口（按标题匹配），避免后续点击/输入打到别的窗口
    const winTitle = String(step.window?.title || '').trim();
    if (activateWindows && winTitle && winTitle !== currentWindow && !isOwnWindowTitle(winTitle)) {
      const winNode = makeNode(`激活窗口「${winTitle.slice(0, 24)}${winTitle.length > 24 ? '…' : ''}」`, 'desktop.window', { action: 'activate', windowTitle: winTitle }, y);
      chain(winNode);
      nodes.push(winNode);
      currentWindow = winTitle;
      y += 110;
    }

    let node: any = null;
    if (step.kind === 'click') {
      const x = Number(step.x) || 0;
      const yC = Number(step.y) || 0;
      const button = step.button || 'left';
      node = makeNode(`点击 ${button === 'right' ? '右键' : button === 'middle' ? '中键' : '左键'} (${x}, ${yC})`, 'desktop.mouseClick', {
        clickMode: 'coordinates', x, y: yC, button, clickCount: 1,
      }, y);
    } else if (step.kind === 'text') {
      const text = String(step.text ?? '');
      if (!text) continue;
      const shown = text.length > 18 ? `${text.slice(0, 18)}…` : text;
      node = makeNode(`输入 "${shown}"`, 'desktop.keyboard', { text, interval: 0 }, y);
    } else if (step.kind === 'hotkey') {
      const keys = String(step.keys || '');
      if (!keys) continue;
      node = makeNode(`快捷键 ${keys}`, 'desktop.hotkey', { keys }, y);
    } else if (step.kind === 'key') {
      const key = String(step.key || '').toLowerCase();
      if (!key) continue;
      const mods = (step.mods || []).filter(Boolean);
      const keys = [...mods, key].join('+');
      const label = KEY_LABEL[key] || key;
      node = makeNode(mods.length ? `快捷键 ${keys}` : `按键 ${label}`, 'desktop.hotkey', { keys }, y);
    } else if (step.kind === 'scroll') {
      const dir = String(step.direction || 'down');
      const dirLabel: Record<string, string> = { up: '向上', down: '向下', left: '向左', right: '向右' };
      node = makeNode(`滚动 ${dirLabel[dir] || dir} ×${Number(step.amount) || 1}`, 'desktop.scroll', {
        x: Number(step.x) || 0, y: Number(step.y) || 0, direction: dir, amount: Number(step.amount) || 1,
      }, y);
    }

    if (!node) continue;
    chain(node);
    nodes.push(node);
    y += 110;
  }

  if (withStartEnd) {
    const endNode = {
      id: genId('end'), type: 'startEnd', position: { x: 400, y: y + 20 },
      data: { label: '结束', activityType: 'flow.end', config: {}, outputs: {} },
    };
    if (lastNodeId) edges.push(makeEdge(lastNodeId, endNode.id));
    nodes.push(endNode);
  }

  return { nodes, edges, stepCount: usable.length, droppedOwnAppClicks };
}
