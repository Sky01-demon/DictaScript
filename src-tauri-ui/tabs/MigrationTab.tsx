import React from 'react';
import { AppInfo } from '../api';

interface Props {
  info: AppInfo | null;
}

const DONE = [
  ['工具链', 'Rust 1.100.1（x86_64-pc-windows-gnu）+ MSYS2 MinGW gcc 16.2 + Python 3.12.14 + Nuitka 4.4.3（已实测编译并运行）'],
  ['Tauri 2 壳', 'Tauri 2.13 + WebView2 + tauri-plugin-py-runtime v0.3.0：窗口创建、前后端握手、Python 命令调用均已跑通'],
  ['Python 加固', 'Nuitka standalone + 仓库自带 hardening 插件（常量加密/模块名加密/去符号）构建已验证（详见构建说明）'],
  ['桌面元素（UIA）', '窗口树读取、按条件查找、按坐标取元素、读取文本/属性、点击、写入、UIA 模式（Invoke/Toggle/Select/Expand）、等待、存在判断、元素截图'],
  ['窗口集成', '窗口枚举/查找、激活到前台、最小化/最大化/恢复/关闭、移动与缩放'],
  ['桌面录制', '全局鼠标点击、滚轮、键盘输入与快捷键录制，按窗口上下文归并成步骤（点击/文本/快捷键/按键/滚动）'],
  ['AI', 'OpenAI 兼容接口配置、连接测试、多轮对话、按 118 个组件清单自然语言生成流程 JSON（可下载 .rpa.json）'],
  ['工作台 UI', '桌面元素 / 窗口 / 录制 / AI / 迁移状态 五个页签，全部调用 Python 后端（本页面）'],
  ['发布形态', 'release 壳 21.1 MB + Nuitka 加固运行时 48.2 MB（免 Python）；release 下实测 UIA/截图/录制/AI 通过，免安装目录约 69.5 MB'],
];

const NEXT = [
  ['主编辑器 UI 迁移', '把现有 React 编辑器（画布/清单/属性/组件库/输出面板）装进 Tauri 壳；提供 electronAPI → Tauri/Python 的兼容层', 'next'],
  ['流程组件接入新后端', '把 uia.* / window.* / recorder.* / ai.* 做成流程组件（元素库支持桌面元素、属性面板支持桌面元素拾取）', 'next'],
  ['浏览器自动化迁移', 'Playwright（Python 或 Rust 侧）替代 Electron 里的浏览器管理；插件打包/拾取服务随之迁移', 'todo'],
  ['其余组件迁移', '邮件、数据库、Office 文档、进程管理、文件/系统/对话框、Python 组件、定时任务、机器人导出', 'todo'],
  ['AI 深度集成', '编辑器内 AI 助手（自然语言改流程）、报错诊断、元素定位兜底（视觉/语义）、批量数据处理', 'next'],
  ['正式安装包', 'NSIS 安装包、自动更新、代码签名；当前免安装目录（exe + WebView2Loader.dll + runtime/）已跑通', 'next'],
];

const CONSTRAINTS = [
  ['中文路径', '工作区路径含中文时，MinGW 的 windres/dlltool 处理中文路径会失败。构建脚本把工具链、target 目录与图标复制到用户目录下的 ASCII 路径（可用 RPA_TOOLCHAIN、RPA_TARGET_DIR、RPA_ASSETS_DIR 覆盖），并用 TAURI_CONFIG 覆盖配置中的图标路径。'],
  ['crate-type', 'Rust GNU 工具链链接 cdylib 时会出现 export ordinal too large；Tauri 桌面应用只需把 [lib] crate-type 设为 ["rlib"]。'],
  ['Nuitka + Python 3.13', 'Nuitka 4.4.3 不允许 Python 3.13 使用 --mingw64；项目改用 Python 3.12 虚拟环境，并加 --experimental=force-accept-windows-gcc 接受 MSYS2 gcc。'],
  ['加固 ≠ 加密', 'Nuitka 加固能对抗 strings / 解包 / 静态扫描，但密钥随包分发，挡不住调试器与内存转储；API Key、账号等真正机密不要放客户端。'],
  ['Electron 未删除', '原 Electron 1.7.1 继续可用；Tauri 版作为 Next 并行推进，逐项对齐功能后再切换默认入口，避免迁移过程中功能倒退。'],
];

const MigrationTab: React.FC<Props> = ({ info }) => {
  return (
    <div className="mig-grid fade-in">
      <div className="card">
        <div className="card-head">
          <h2>本轮已打通（均有实测）</h2>
          <div className="spacer" />
          <span className="chip green">Tauri 2 + Python</span>
        </div>
        <div className="card-body">
          <ul className="mig-list">
            {DONE.map(([k, v]) => (
              <li key={k}>
                <span className="mark done">✓</span>
                <div><b style={{ color: 'var(--text)' }}>{k}</b>：{v}</div>
              </li>
            ))}
          </ul>
          <div className="divider" />
          <div className="kv">
            <div className="k">当前壳</div><div className="v">Tauri 2 + WebView2（Rust GNU 工具链）</div>
            <div className="k">Python 后端</div><div className="v">{info ? `Python ${info.python} · ${info.frozen ? 'Nuitka 加固运行时' : 'venv 脚本（debug）'}` : '未连接'}</div>
            <div className="k">后端版本</div><div className="v">{info ? `v${info.version} · PID ${info.pid}` : '-'}</div>
            <div className="k">能力</div><div className="v">{info ? info.capabilities.join(' / ') : '-'}</div>
            <div className="k">命令数</div><div className="v">{info ? `${info.commands.length} 个（window/uia/recorder/ai/app）` : '-'}</div>
          </div>
        </div>
      </div>

      <div className="card">
        <div className="card-head">
          <h2>下一步迁移清单</h2>
          <div className="spacer" />
          <span className="chip orange">分阶段推进</span>
        </div>
        <div className="card-body">
          <ul className="mig-list">
            {NEXT.map(([k, v, s]) => (
              <li key={k}>
                <span className={`mark ${s === 'next' ? 'next' : 'todo'}`}>{s === 'next' ? '→' : '·'}</span>
                <div><b style={{ color: 'var(--text)' }}>{k}</b>：{v}</div>
              </li>
            ))}
          </ul>
        </div>
      </div>

      <div className="card" style={{ gridColumn: '1 / -1' }}>
        <div className="card-head">
          <h2>构建约定与已知约束</h2>
          <div className="spacer" />
          <span className="chip">工程笔记</span>
        </div>
        <div className="card-body">
          <div className="kv" style={{ gridTemplateColumns: '110px minmax(0, 1fr)', gap: '9px 14px' }}>
            {CONSTRAINTS.map(([k, v]) => (
              <React.Fragment key={k}>
                <div className="k">{k}</div>
                <div className="v" style={{ fontFamily: 'var(--sans)', fontSize: 12, lineHeight: 1.7 }}>{v}</div>
              </React.Fragment>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
};

export default MigrationTab;
