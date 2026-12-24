/**
 * 运行环境判断与 Next 能力入口。
 *
 * - Electron 桌面版：只有 window.electronAPI；
 * - Free-RPA Next（Tauri 2 + Python 后端）：除了兼容旧界面的 electronAPI 外，还有 window.rpaNext
 *   （uia / window / recorder / ai 等新能力，直连 Python 后端）。
 */

export function isTauriRuntime(): boolean {
  return typeof window !== 'undefined' && !!(window as any).__TAURI__?.core?.invoke;
}

export interface NextApi {
  app: { info: () => Promise<any>; paths: () => Promise<any> };
  uia: {
    pickAtCursor: (delayMs?: number) => Promise<any>;
    tree: (opts: any) => Promise<any>;
    find: (opts: any) => Promise<any>;
    atPoint: (x: number, y: number) => Promise<any>;
    click: (opts: any) => Promise<any>;
    setValue: (opts: any) => Promise<any>;
    getText: (opts: any) => Promise<any>;
    getAttribute: (opts: any) => Promise<any>;
    wait: (opts: any) => Promise<any>;
    exists: (opts: any) => Promise<any>;
    pattern: (opts: any) => Promise<any>;
    screenshot: (opts: any) => Promise<any>;
  };
  window: {
    list: (opts?: any) => Promise<any>;
    find: (opts: any) => Promise<any>;
    active: () => Promise<any>;
    info: (hwnd: number) => Promise<any>;
    activate: (hwnd: number) => Promise<any>;
    minimize: (hwnd: number) => Promise<any>;
    maximize: (hwnd: number) => Promise<any>;
    restore: (hwnd: number) => Promise<any>;
    close: (hwnd: number, waitMs?: number) => Promise<any>;
    moveResize: (opts: any) => Promise<any>;
  };
  recorder: {
    start: (opts?: any) => Promise<any>;
    stop: () => Promise<any>;
    status: () => Promise<any>;
    clear: () => Promise<any>;
  };
  ai: {
    getConfig: () => Promise<any>;
    setConfig: (config: Record<string, any>) => Promise<any>;
    listModels: (opts?: { baseUrl?: string; apiKey?: string }) => Promise<any>;
    chat: (opts: any) => Promise<any>;
    testConnection: () => Promise<any>;
    generateWorkflow: (opts: any) => Promise<any>;
  };
}

/** 获取 Next 新能力接口；Electron 版或浏览器预览中会抛出明确错误。 */
export function getNextApi(): NextApi {
  const api = typeof window !== 'undefined' ? (window as any).rpaNext : undefined;
  if (!api) {
    throw new Error('该能力需要 DictaScript 桌面版（Tauri 2 + Python 后端）；当前是 Electron 版或浏览器预览');
  }
  return api as NextApi;
}

export function nextApiOrNull(): NextApi | null {
  return typeof window !== 'undefined' ? ((window as any).rpaNext || null) : null;
}
