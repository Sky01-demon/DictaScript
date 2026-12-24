import { DesktopElementDescriptor } from '../../types';
import { elementRefKey } from '../element-ref';
import { ExecutionContext } from './activity-router';

export interface ResolvedDesktopElement {
  element: DesktopElementDescriptor;
  name: string;
  info?: { controlType?: string; name?: string; automationId?: string; windowTitle?: string; processName?: string };
}

/**
 * 解析桌面元素字段：
 *  1) 元素库引用（elementId）→ 以元素库当前的 UIA 描述符为准（重拾一次全局生效）；
 *  2) 内联描述符（config.element 是 {window,path} 对象，或 JSON 字符串）→ AI 生成 / 导入的流程可直接写；
 *  3) 都没有 → 明确报错。
 */
export function resolveDesktopElement(ctx: Pick<ExecutionContext, 'config' | 'elements'>, prop = 'element'): ResolvedDesktopElement {
  const cfg = ctx.config || {};
  const refKey = elementRefKey(prop);
  const refId = (cfg as any)[refKey];
  if (typeof refId === 'string' && refId.trim()) {
    const el = (ctx.elements || []).find(e => e.id === refId);
    if (!el) throw new Error(`元素库中找不到桌面元素（${refId}）：请重新选择，或在属性面板重新拾取`);
    if (el.kind !== 'desktop' || !el.desktop) throw new Error(`元素「${el.name}」不是桌面元素：请为这个字段选择桌面元素`);
    return { element: el.desktop, name: el.name, info: el.desktopInfo };
  }
  const inline = (cfg as any)[prop];
  let parsed: any = inline;
  if (typeof inline === 'string' && inline.trim().startsWith('{')) {
    try { parsed = JSON.parse(inline); } catch { parsed = null; }
  }
  if (parsed && typeof parsed === 'object' && parsed.window && Array.isArray(parsed.path)) {
    const d = parsed as DesktopElementDescriptor;
    return {
      element: d,
      name: `桌面元素：${d.path[d.path.length - 1]?.controlType || '控件'}${d.path[d.path.length - 1]?.name ? `「${d.path[d.path.length - 1].name}」` : ''}`,
    };
  }
  throw new Error('缺少桌面元素：请在「桌面元素」字段选择元素库里的桌面元素，或点「拾取桌面元素」后重试');
}

export function describeDesktopElement(resolved: ResolvedDesktopElement): string {
  const d = resolved.element;
  const win = d.window?.title || d.window?.processName || '未知窗口';
  const last = d.path[d.path.length - 1];
  const tail = last ? `${last.controlType}${last.name ? `[${last.name}]` : ''}` : '窗口';
  return `${resolved.name}（${win} › ${tail}）`;
}
