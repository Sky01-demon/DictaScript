/** 与 Python 后端（tauri-plugin-py-runtime）通信的薄封装。 */

export interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface WindowInfo {
  hwnd: number;
  title: string;
  className: string;
  processName: string;
  pid: number;
  bounds: Rect;
  visible: boolean;
  enabled: boolean;
  minimized: boolean;
  maximized: boolean;
  active: boolean;
  activated?: boolean;
  success?: boolean;
  closed?: boolean;
}

export interface PathLevel {
  controlType: string;
  name: string;
  automationId: string;
  className: string;
  index: number;
}

export interface ElementDescriptor {
  window: WindowInfo;
  path: PathLevel[];
}

export interface ElementInfo {
  controlType: string;
  name: string;
  automationId: string;
  className: string;
  bounds: Rect;
  enabled: boolean;
  offscreen: boolean;
  hwnd: number;
  processId: number;
  patterns?: string[];
  value?: string | null;
  hasFocus?: boolean;
  focusable?: boolean;
  helpText?: string;
  isPassword?: boolean;
}

export interface TreeNode extends ElementInfo {
  path: PathLevel[];
  depth: number;
  key: string;
  childCount: number;
  children: TreeNode[];
}

export interface TreeResult {
  window: WindowInfo;
  root: TreeNode;
  truncated: boolean;
  nodeCount: number;
}

export interface RecorderStatus {
  recording: boolean;
  eventCount: number;
  stepCount: number;
  elapsedMs: number;
  truncated: boolean;
  modifiers: string[];
}

export interface RecordedStep {
  kind: 'click' | 'text' | 'hotkey' | 'key' | 'scroll';
  ts: number;
  text?: string;
  keys?: string;
  key?: string;
  button?: string;
  x?: number;
  y?: number;
  direction?: string;
  amount?: number;
  mods?: string[];
  window?: { hwnd: number; title: string; processName: string };
}

export interface RecorderStopResult extends RecorderStatus {
  events: any[];
  steps: RecordedStep[];
}

export interface AiConfig {
  baseUrl: string;
  model: string;
  temperature: number;
  timeoutSec: number;
  hasKey: boolean;
  apiKeyMasked: string;
  configPath: string;
}

export interface ChatMessage {
  role: 'user' | 'assistant' | 'system';
  content: string;
}

export interface AppInfo {
  name: string;
  version: string;
  runtime: string;
  python: string;
  platform: string;
  arch: string;
  pid: number;
  startedAt: number;
  uptimeMs: number;
  capabilities: string[];
  commands: string[];
  frozen: boolean;
  aiConfigPath: string;
}

export class PyError extends Error {
  code: string;
  data: unknown;
  constructor(code: string, message: string, data?: unknown) {
    super(message);
    this.name = 'PyError';
    this.code = code;
    this.data = data;
  }
}

declare global {
  interface Window {
    __TAURI__?: { core?: { invoke: (cmd: string, args?: any, options?: any) => Promise<any> } };
  }
}

let callSeq = 0;

/** 调用 Python 后端命令。命令名如 "uia.tree"，参数用 camelCase（后端会自动映射到 snake_case）。 */
export async function pyInvoke<T = any>(cmd: string, args: Record<string, unknown> = {}, opts: { timeoutMs?: number } = {}): Promise<T> {
  const core = window.__TAURI__?.core;
  if (!core?.invoke) {
    throw new PyError('no_tauri', '当前不在 Tauri 运行环境中（请用 Tauri 壳启动本工作台）');
  }
  const callId = `ui-${Date.now().toString(36)}-${(callSeq++).toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  const headers: Record<string, string> = { 'x-py-cmd': cmd, 'x-py-call-id': callId };
  if (opts.timeoutMs != null) headers['x-py-timeout-ms'] = String(opts.timeoutMs);
  try {
    return (await core.invoke('plugin:py-runtime|invoke', args, { headers })) as T;
  } catch (err: any) {
    if (err && typeof err === 'object' && 'code' in err && 'message' in err) {
      throw new PyError(String((err as any).code), String((err as any).message), (err as any).data);
    }
    throw new PyError('internal', err?.message ? String(err.message) : String(err));
  }
}

export function errText(err: unknown): string {
  if (err instanceof PyError) return `${err.message}${err.code && err.code !== 'internal' ? `（${err.code}）` : ''}`;
  if (err instanceof Error) return err.message;
  return String(err);
}

export function fmtTime(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  const m = Math.floor(s / 60);
  return `${String(m).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
}

export function shortBounds(b: Rect | undefined): string {
  if (!b) return '';
  return `${b.x},${b.y} · ${b.width}×${b.height}`;
}
