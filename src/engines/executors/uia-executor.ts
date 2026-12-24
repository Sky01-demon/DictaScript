/**
 * 桌面元素（UIA）与窗口控制组件执行器。
 * 能力由 Free-RPA Next 的 Python 后端提供（window.rpaNext.uia / window.rpaNext.window），
 * 元素描述符支持「元素库引用 + 内联描述符」两种来源，见 desktop-element-ref.ts。
 */
import { getNextApi } from '../../utils/runtime';
import { ExecutionContext } from './activity-router';
import { describeDesktopElement, resolveDesktopElement } from './desktop-element-ref';

type RegisterFn = (type: string, fn: (ctx: ExecutionContext) => Promise<any>) => void;

export function registerUiaExecutors(register: RegisterFn) {
  register('uia.click', async (ctx) => {
    const cfg = ctx.config || {};
    const resolved = resolveDesktopElement(ctx);
    const mode = String(cfg.mode || 'auto');
    const button = String(cfg.button || 'left');
    const clickCount = Math.max(1, Math.round(Number(cfg.clickCount) || 1));
    const activate = cfg.activate !== false;
    const api = getNextApi();
    ctx.log('info', `🎯 点击桌面元素：${describeDesktopElement(resolved)}`);
    const res = await api.uia.click({ element: resolved.element, mode, button, clickCount, activate });
    const method = String(res?.method || '');
    const x = Number(res?.x) || 0;
    const y = Number(res?.y) || 0;
    if (!res?.ok) {
      ctx.log('error', `❌ 点击没有成功：${res?.error || '未知原因'}`);
      return { success: false, method, x, y };
    }
    ctx.log('success', `✅ 已点击（${method === 'invoke' ? 'UIA Invoke' : '鼠标'} @ ${x},${y}）`);
    return { success: true, method, x, y };
  });

  register('uia.setValue', async (ctx) => {
    const cfg = ctx.config || {};
    const resolved = resolveDesktopElement(ctx);
    const text = String(cfg.text ?? '');
    const mode = String(cfg.mode || 'auto');
    const clear = cfg.clear !== false;
    const activate = cfg.activate !== false;
    const resultVariable = String(cfg.resultVariable || '').trim();
    const api = getNextApi();
    ctx.log('info', `✏️ 向桌面元素写入文本（${text.length} 字符）：${describeDesktopElement(resolved)}`);
    const res = await api.uia.setValue({ element: resolved.element, text, mode, clear, activate });
    const method = String(res?.method || '');
    const readback = res?.readback == null ? '' : String(res.readback);
    if (resultVariable) ctx.setVariable(resultVariable, readback);
    if (!res?.ok) {
      ctx.log('error', '❌ 写入没有成功');
      return { success: false, method, readback };
    }
    ctx.log('success', `✅ 写入成功（${method === 'value' ? 'ValuePattern' : '键盘输入'}${resultVariable ? `，已存入 {{${resultVariable}}}` : ''}）`);
    return { success: true, method, readback };
  });

  register('uia.getText', async (ctx) => {
    const cfg = ctx.config || {};
    const resolved = resolveDesktopElement(ctx);
    const mode = String(cfg.mode || 'auto');
    const maxLength = Math.max(1, Number(cfg.maxLength) || 20000);
    const resultVariable = String(cfg.resultVariable || '').trim();
    const api = getNextApi();
    ctx.log('info', `📖 读取桌面元素文本：${describeDesktopElement(resolved)}`);
    const res = await api.uia.getText({ element: resolved.element, mode, maxLength });
    const text = res?.text == null ? '' : String(res.text);
    const source = String(res?.source || '');
    if (resultVariable) ctx.setVariable(resultVariable, text);
    ctx.log('success', `✅ 读取到 ${text.length} 字符（来源 ${source || '?'}）${resultVariable ? `，已存入 {{${resultVariable}}}` : ''}`);
    return { text, source };
  });

  register('uia.wait', async (ctx) => {
    const cfg = ctx.config || {};
    const resolved = resolveDesktopElement(ctx);
    const state = String(cfg.state || 'exists');
    const timeoutSec = Math.max(0, Number(cfg.timeoutSec ?? 5));
    const intervalMs = Math.max(50, Number(cfg.intervalMs ?? 250));
    const failOnTimeout = cfg.failOnTimeout !== false;
    const resultVariable = String(cfg.resultVariable || '').trim();
    const api = getNextApi();
    ctx.log('info', `⏳ 等待桌面元素 ${state}（最长 ${timeoutSec}s）：${describeDesktopElement(resolved)}`);
    const res = await api.uia.wait({ element: resolved.element, state, timeoutSec, intervalMs });
    const found = !!res?.found;
    const elapsedMs = Number(res?.elapsedMs) || 0;
    if (resultVariable) ctx.setVariable(resultVariable, found);
    if (!found) {
      if (failOnTimeout) throw new Error(`等待桌面元素超时（${timeoutSec}s，状态 ${state}）：${describeDesktopElement(resolved)}`);
      ctx.log('warn', `ℹ️ 等待超时（${elapsedMs}ms），按配置继续执行`);
      return { found: false, elapsedMs };
    }
    ctx.log('success', `✅ 元素已满足 ${state}（${elapsedMs}ms）`);
    return { found: true, elapsedMs };
  });

  register('uia.exists', async (ctx) => {
    const cfg = ctx.config || {};
    const resolved = resolveDesktopElement(ctx);
    const state = String(cfg.state || 'exists');
    const resultVariable = String(cfg.resultVariable || '').trim();
    const api = getNextApi();
    const res = await api.uia.exists({ element: resolved.element, state });
    const matched = !!res?.matched;
    const exists = !!res?.exists;
    const visible = !!res?.visible;
    if (resultVariable) ctx.setVariable(resultVariable, matched);
    ctx.log('info', `❓ 桌面元素「${state}」= ${matched}${resultVariable ? `（已存入 {{${resultVariable}}}` : ''}`);
    return { matched, exists, visible };
  });

  register('uia.pattern', async (ctx) => {
    const cfg = ctx.config || {};
    const resolved = resolveDesktopElement(ctx);
    const action = String(cfg.action || 'invoke');
    const activate = cfg.activate !== false;
    const api = getNextApi();
    ctx.log('info', `⚙️ 执行 UIA 模式 ${action}：${describeDesktopElement(resolved)}`);
    const res = await api.uia.pattern({ element: resolved.element, action, activate });
    const state = res?.state == null ? '' : String(res.state);
    if (!res?.ok) {
      ctx.log('error', `❌ UIA 模式 ${action} 没有成功`);
      return { success: false, action, state };
    }
    ctx.log('success', `✅ 已执行 ${action}${state ? `（状态 ${state}）` : ''}`);
    return { success: true, action: String(res?.action || action), state };
  });

  register('uia.getAttribute', async (ctx) => {
    const cfg = ctx.config || {};
    const resolved = resolveDesktopElement(ctx);
    const resultVariable = String(cfg.resultVariable || '').trim();
    const api = getNextApi();
    const attr: any = await api.uia.getAttribute({ element: resolved.element });
    const name = String(attr?.name || '');
    if (resultVariable) ctx.setVariable(resultVariable, attr);
    ctx.log('success', `🧾 已读取属性：${attr?.controlType || '?'}${name ? `[${name}]` : ''}${Array.isArray(attr?.patterns) ? ` · 模式 ${attr.patterns.join('/')}` : ''}`);
    return { attribute: attr, name };
  });

  register('window.control', async (ctx) => {
    const cfg = ctx.config || {};
  const target = String(cfg.target || 'title');
  const windowTitle = String(cfg.windowTitle || '').trim();
  const processName = String(cfg.processName || '').trim();
  const hwndRaw = cfg.hwnd;
    const action = String(cfg.action || 'activate');
    const x = Math.round(Number(cfg.x) || 0);
    const y = Math.round(Number(cfg.y) || 0);
    const width = Math.round(Number(cfg.width) || 0);
    const height = Math.round(Number(cfg.height) || 0);
    const resultVariable = String(cfg.resultVariable || '').trim();
    const api = getNextApi();

    let info: any = null;
  if (target === 'hwnd') {
      const hwnd = Number(hwndRaw);
      if (!Number.isFinite(hwnd) || hwnd <= 0) throw new Error('按句柄定位窗口时，请填写有效的窗口句柄（hwnd）');
    const r = await api.window.info(hwnd);
    info = r?.window;
  } else if (target === 'process') {
    if (!processName) throw new Error('按进程名定位窗口时，请填写「进程名（目标程序）」，例如 notepad.exe');
    const r = await api.window.find({ processName, ...(windowTitle ? { titleContains: windowTitle } : {}) });
    const wins: any[] = r?.windows || [];
    info = windowTitle
      ? (wins.find((w) => String(w?.title || '').toLowerCase().includes(windowTitle.toLowerCase())) || wins[0])
      : wins[0];
    if (!info) throw new Error(`未找到进程「${processName}」${windowTitle ? `且标题包含「${windowTitle}」` : ''}的窗口`);
  } else if (target === 'active') {
      const r = await api.window.active();
      info = r?.window;
      if (!info) throw new Error('当前没有前台窗口');
    } else {
      if (!windowTitle) throw new Error('按标题定位窗口时，请填写「窗口标题包含」');
      const r = await api.window.find({ titleContains: windowTitle });
      info = r?.windows?.[0];
      if (!info) throw new Error(`未找到标题包含「${windowTitle}」的窗口`);
    }
    const hwnd = Number(info?.hwnd) || 0;
    ctx.log('info', `🪟 窗口${action}：${info?.title || windowTitle || hwnd}`);
    if (action === 'moveResize') {
      if (width <= 0 || height <= 0) throw new Error('移动/缩放窗口需要填写大于 0 的宽和高');
      await api.window.moveResize({ hwnd, x, y, width, height });
    } else if (action === 'activate' || action === 'minimize' || action === 'maximize' || action === 'restore') {
      const winApi: any = api.window;
      await winApi[action](hwnd);
    } else if (action === 'close') {
      await api.window.close(hwnd);
    } else {
      throw new Error(`不支持的窗口动作: ${action}`);
    }
    if (resultVariable) ctx.setVariable(resultVariable, hwnd);
    ctx.log('success', `✅ 窗口${action}完成${resultVariable ? `，hwnd 已存入 {{${resultVariable}}}` : ''}`);
    return { success: true, hwnd, title: String(info?.title || '') };
  });
}
