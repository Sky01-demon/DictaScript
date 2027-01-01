import React from 'react';
import { ConfigProvider, App as AntdApp } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import MainLayout from './components/Layout/MainLayout';
import FlowRunner from './components/Runner/FlowRunner';
import CliRunner from './components/Runner/CliRunner';
import SchedulerRunner from './components/Scheduler/SchedulerRunner';
import DialogHost from './components/Dialogs/DialogHost';
import { setCliTerminalDialogs } from './engines/ui-dialogs';
import { useUIStore } from './store/ui-store';
import { applyThemeTokens, buildAntdTheme } from './theme/palette';
import { isTauriRuntime } from './utils/runtime';

type Screen = 'editor' | 'runner' | 'cli';

const App: React.FC = () => {
  // 运行器模式：URL 参数 ?autorun=1 可直接进入；Tauri 下还由 Rust 壳判断
  // （--run-robot / exe 同级 robot.json，或 CLI 的 run 子命令）。
  // 判断完成前先不渲染，避免机器人/CLI 窗口里闪一下主编辑器。
  const urlRunner = new URLSearchParams(window.location.search).get('autorun') === '1';
  const [screen, setScreen] = React.useState<Screen | null>(
    urlRunner ? 'runner' : (isTauriRuntime() ? null : 'editor'),
  );
  React.useEffect(() => {
    if (urlRunner || !isTauriRuntime()) return;
    let cancelled = false;
    (async () => {
      try {
        const cliInfo = await (window as any).rpaNext?.cli?.info?.();
        if (!cancelled && cliInfo) {
          setCliTerminalDialogs(!!cliInfo.interactive);
          setScreen('cli');
          return;
        }
      } catch { /* 不是 CLI 模式 */ }
      try {
        const mode = await (window as any).rpaNext?.runner?.mode?.();
        if (!cancelled) setScreen(mode ? 'runner' : 'editor');
      } catch {
        if (!cancelled) setScreen('editor');
      }
    })();
    return () => { cancelled = true; };
  }, [urlRunner]);
  const themeName = useUIStore(s => s.theme);

  // 主题：令牌（CSS 变量）和 antd 主题出自同一份 palette，自己画的面板和组件库才是同一个观感。
  // 首帧之前 main.tsx 已经注入过一次；这里负责切换主题时重新注入（在浏览器绘制之前做完，不闪）。
  React.useLayoutEffect(() => applyThemeTokens(themeName), [themeName]);
  const antdTheme = React.useMemo(() => buildAntdTheme(themeName), [themeName]);
  if (screen === null) return null;

  return (
    <ConfigProvider locale={zhCN} theme={antdTheme}>
      {/* antd 的 App 容器：message/notification 之类的静态方法能拿到当前主题上下文，
          否则控制台会一直提示「Static function can not consume context like dynamic theme」 */}
      <AntdApp>
        {screen === 'cli' ? <CliRunner /> : screen === 'runner' ? <FlowRunner /> : (
          <>
            <MainLayout />
            {/* 定时任务后台运行器：无界面，仅轮询调度事件并执行流程（日志/重试/停用由 Python 调度器负责） */}
            <SchedulerRunner />
          </>
        )}
        {/* 对话框组件（输入/选择/自定义表单）的宿主：编辑器与机器人运行器都要有；
            CLI 不在界面里弹窗（--交互 时改在终端里提示输入/选择/表单） */}
        {screen !== 'cli' && <DialogHost />}
      </AntdApp>
    </ConfigProvider>
  );
};

export default App;
