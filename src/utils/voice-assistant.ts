import { isTauriRuntime, nextApiOrNull } from './runtime';

const VOICE_EXE = 'voice-assistant\\DictaScript 语音助手.exe';

/** 只请求打开/唤起浮窗。进程回执不是窗口就绪或已经开始录音的证据。 */
async function requestVoiceWindow(): Promise<void> {
  const next = nextApiOrNull();
  const api = typeof window !== 'undefined' ? (window as any).electronAPI : undefined;
  if (!isTauriRuntime() || !next?.app?.paths || !api?.fsExists || !api?.process?.start) {
    throw new Error('启动接口不可用，请打开或重启 DictaScript 桌面版（Tauri）。');
  }
  const paths = await next.app.paths();
  const exeDir = typeof paths?.exeDir === 'string' ? paths.exeDir.trim() : '';
  if (!/^(?:[a-z]:[\\/]|\\\\)/i.test(exeDir)) {
    throw new Error('无法确定主程序目录，请从完整安装目录重新打开桌面版。');
  }
  const filePath = `${exeDir.replace(/[\\/]+$/, '')}\\${VOICE_EXE}`;
  const stat = await api.fsExists(filePath);
  if (stat?.isFile !== true || stat.exists === false) {
    throw new Error(`未找到随包的语音助手（${VOICE_EXE}）。请完整解压发行包或重新安装；开发模式可手动运行仓库根目录的「启动DictaScript语音助手.cmd」。`);
  }
  const res = await api.process.start({ filePath, args: '--ui', workDir: exeDir });
  if (res?.success !== true || res.error) {
    throw new Error(res?.error || res?.detail || '未收到有效的启动回执，请检查桌面版是否正常运行。');
  }
  // 单实例助手第二次启动时可通知已有窗口并以 0 退出，不应误报失败。
  if (res.exitCode != null && res.exitCode !== 0) {
    throw new Error(`语音助手异常退出（退出码 ${res.exitCode}），请检查安装包是否完整。`);
  }
  if (!Number.isSafeInteger(res.pid) || res.pid <= 0) {
    throw new Error('未收到有效的进程号，无法确认启动。请先查看语音助手浮窗是否已打开，再决定是否重试。');
  }
}

/** 两个入口共用同一个启动器。即使进程在双击间隔内就返回，也只发出一次请求。 */
export function createVoiceAssistantLauncher() {
  let busy = false;
  let nextAllowedAt = 0;
  return (): Promise<void> | undefined => {
    const now = performance.now();
    if (busy || now < nextAllowedAt) return;
    busy = true;
    nextAllowedAt = now + 800;
    return requestVoiceWindow().finally(() => { busy = false; });
  };
}
