/**
 * 桌面元素（UIA）对象：元素库里的元素现在有两种来源——浏览器拾取（kind=web，默认）和桌面拾取（kind=desktop）。
 * 这里集中放桌面元素的展示摘要、默认命名与 RpaElement 构造，避免属性面板 / 元素库 / 拾取弹窗三处各写一套。
 */
import { DesktopElementDescriptor, RpaElement } from '../types';

export interface DesktopPickResult {
  descriptor: DesktopElementDescriptor;
  info: {
    controlType?: string;
    name?: string;
    automationId?: string;
    className?: string;
    patterns?: string[];
    bounds?: { x: number; y: number; width: number; height: number };
  };
  window?: { hwnd?: number; title?: string; processName?: string; className?: string };
  cursor?: { x: number; y: number };
}

function shortText(s: any, max = 40): string {
  const t = String(s ?? '').replace(/\s+/g, ' ').trim();
  return t.length > max ? t.slice(0, max) + '…' : t;
}

/** 元素库 / 属性面板里显示的一行摘要：窗口 › 控件类型[名称] */
export function desktopElementSummary(descriptor: DesktopElementDescriptor, info?: { controlType?: string; name?: string; automationId?: string }): string {
  const win = descriptor?.window || ({} as any);
  const winLabel = shortText(win.title || win.processName || '未知窗口', 24);
  const ct = info?.controlType || descriptor?.path?.[descriptor.path.length - 1]?.controlType || '元素';
  const nm = shortText(info?.name || descriptor?.path?.[descriptor.path.length - 1]?.name || '', 26);
  const aid = info?.automationId ? `#${info.automationId}` : '';
  return `窗口「${winLabel}」› ${ct}${nm ? `[${nm}]` : ''}${aid ? ` ${aid}` : ''}`;
}

export function defaultDesktopElementName(result: DesktopPickResult): string {
  const info = result.info || {};
  const win = result.window || result.descriptor?.window || {};
  const nm = shortText(info.name || info.automationId || '', 16);
  const base = nm || `${info.controlType || '元素'}@${shortText(win.processName || win.title || '窗口', 12)}`;
  return base.slice(0, 30);
}

export function buildDesktopElement(name: string, result: DesktopPickResult): RpaElement {
  const now = new Date().toISOString();
  const summary = desktopElementSummary(result.descriptor, result.info);
  return {
    id: `desktop-el-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`,
    name: name.trim() || defaultDesktopElementName(result),
    description: `桌面元素（UIA）· ${summary}`,
    selector: summary,
    selectorType: 'desktop',
    candidates: [],
    kind: 'desktop',
    desktop: result.descriptor,
    desktopInfo: {
      controlType: result.info?.controlType,
      name: result.info?.name,
      automationId: result.info?.automationId,
      windowTitle: result.window?.title || result.descriptor?.window?.title,
      processName: result.window?.processName || result.descriptor?.window?.processName,
      patterns: result.info?.patterns,
    },
    createdAt: now,
    updatedAt: now,
  };
}

export function desktopElementUpdate(result: DesktopPickResult, name?: string): Partial<RpaElement> {
  const summary = desktopElementSummary(result.descriptor, result.info);
  return {
    ...(name ? { name } : {}),
    description: `桌面元素（UIA）· ${summary}`,
    selector: summary,
    selectorType: 'desktop',
    kind: 'desktop',
    desktop: result.descriptor,
    desktopInfo: {
      controlType: result.info?.controlType,
      name: result.info?.name,
      automationId: result.info?.automationId,
      windowTitle: result.window?.title || result.descriptor?.window?.title,
      processName: result.window?.processName || result.descriptor?.window?.processName,
      patterns: result.info?.patterns,
    },
    updatedAt: new Date().toISOString(),
  };
}
