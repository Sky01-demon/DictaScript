# DictaScript

DictaScript 是一个本地优先的 Windows 自动化流程（RPA）平台，附带一个可独立使用的语音助手。

本仓库只包含两个产品：**DictaScript 自动化流程平台** 与 **DictaScript 语音助手**。

## 下载安装

- 安装包在 [Releases](https://github.com/Sky01-demon/DictaScript/releases) 发布，下载最新的 `DictaScript-Setup-0.9.0.exe`。
- 系统要求：Windows 10/11 x64。安装包包含 DictaScript 主平台、语音助手、语音模型及许可材料；Tauri 版的外部浏览器拾取无需安装浏览器扩展，`browser-extension/` 仍随源码提供供旧版/独立使用。
- 当前安装包未做正式 Authenticode 代码签名，Windows 可能显示未知发布者提示；校验值见对应 Release。

## 仓库结构

| 路径 | 说明 |
| --- | --- |
| `src/`、`index.html`、`vite.config.ts` | 自动化流程平台的 React + Vite 界面（画布、清单、组件库、属性面板、AI 助手等） |
| `src-tauri/` | DictaScript 的 Tauri 2 桌面壳（Rust） |
| `src-python/` | 平台 Python 后端：窗口/UIA、浏览器自动化、键鼠、文件、邮件、数据库、Office、调度等 |
| `src-tauri-ui/` | 桌面元素 / 窗口 / 录制 / AI 的 Tauri 工作台界面（`npm run tauri:workbench`） |
| `electron/` | 早期 Electron 桌面版的主进程代码（仍可单独构建） |
| `desktop-agent/` | **DictaScript 语音助手**（独立浮窗、语音识别、指令路由、安全门、脚本录制、长任务） |
| `browser-extension/` | 浏览器元素拾取器（页面元素定位） |
| `vendor/tauri-plugin-py-runtime/` | 随仓库提供的 Tauri Python 运行时插件（构建依赖） |
| `scripts/` | 构建、打包、自测与端到端测试脚本 |

## 自动化流程平台

- 可视化流程编排：画布与清单编辑、变量、条件/循环、断点单步、运行日志与输出面板。
- 桌面自动化：Windows UIA 控件操作、全局桌面录制、窗口控制、键鼠输入。
- 浏览器自动化：Playwright 驱动内置/外部 Edge、Chrome，复用登录态，支持页内元素拾取。
- 丰富的内置组件：文件、进程、Python、通知、截图、邮件、数据库、Office/PDF、定时任务等。
- AI 助手：使用 OpenAI 兼容接口生成/修复流程与执行 AI 组件；配置只保存在本机。
- 可导出独立的可运行机器人目录（`.rpa.json` 流程文件 / 双击即运行的 EXE）。
- 当前主桌面壳为 **Tauri 2**（`src-tauri/` + `src-python/`），`electron/` 为旧版主进程代码。

### 构建与运行

环境：Windows 10/11、Node.js + npm、Python 3.11+；Tauri 2 构建还需要 Rust/Cargo 与 MinGW64（release 构建使用 Nuitka 加固 Python 后端）。

```powershell
npm install

# 界面开发（Vite；浏览器预览）
npm run dev

# Python 后端测试
node scripts/tauri-test.mjs

# Tauri debug 构建（开发时直接运行 venv 里的 Python）
node scripts/tauri-build.mjs

# Tauri release 构建（Nuitka 后端 + Rust 发布壳）
node scripts/tauri-build.mjs --release

# 生成 NSIS 安装包（默认复用已有 release 产物；加 --full 先完整构建）
node scripts/tauri-installer.mjs --skip-build
```

构建脚本头部说明了所需的工具链路径与环境变量覆盖方式（`RPA_TOOLCHAIN`、`RPA_TARGET_DIR`、`RPA_ASSETS_DIR` 等）。Python 后端依赖见 `src-python/pyproject.toml`。

Electron 旧版入口：

```powershell
npm run electron:dev
npm run electron:build
```

### macOS 运行说明

当前主桌面壳是 **Tauri 2**（`src-tauri/` + `src-python/`）。macOS（Apple Silicon / Intel）上可按下面步骤做 debug 构建；`electron/` 仍可作为旧版壳单独运行。Windows 原有逻辑不受影响。

环境：Node.js + npm、**Python 3.12**（系统自带的 `/usr/bin/python3` 多为 3.9，不满足 `requires-python >= 3.11`）、Rust/Cargo（`rustup`）。

```bash
npm install

# Python 后端虚拟环境（插件会优先使用 src-python/.venv/bin/python）
cd src-python
uv sync --python 3.12
cd ..

# 运行 macOS / 跨平台 Python 后端测试（请用 3.12）
python3.12 -m unittest src-python/tests/test_macos_compat.py -v

# Tauri debug 构建（会构建前端 + cargo build，产物在 release-tauri/DictaScript-debug）
node scripts/tauri-build.mjs

# 启动 Tauri debug 壳
./release-tauri/DictaScript-debug

# （可选）旧版 Electron 桌面壳
npm run electron:dev
# 或
npm run electron:start
```

- **已适配的 macOS 原生能力**：系统信息（`sysctl`）、剪贴板（`pbcopy`/`pbpaste`）、系统通知（`osascript`）、进程管理（`ps`/`pgrep`/`open`）、原生文件/消息对话框、窗口枚举与激活（`System Events`）、废纸篓删除、全屏截图（`screencapture`）、Chrome/Edge/Chromium 路径探测与 Python 3 解释器探测。
- **平台边界说明**：Windows 专属的 Win32 UIA 桌面元素拾取与 Microsoft Word COM 自动化在 macOS 上不会导致导入崩溃，而是返回明确的结构化平台提示（Word 转 PDF 在安装 LibreOffice 后可自动支持）。
- **Tauri 说明**：debug 模式直接跑 venv 里的 Python；当前 Nuitka release 加固流水线仍主要面向 Windows。若 PATH 上的 `python3` 是 3.9，请务必创建上面的 3.12 虚拟环境，否则后端无法启动。

## DictaScript 语音助手

位于 `desktop-agent/`，是一个独立的 Windows 桌面浮窗（pywebview/WebView2）：

- 本地语音识别：默认离线 **SenseVoiceSmall int8**（sherpa-onnx）；说完约 0.5 秒静音自动结束（Silero VAD）；也支持 SAPI / 云端 / 本地 OpenAI 兼容识别路线。
- 输入方式：语音或直接打字；快捷指令走本机确定性路由，不截图、不调用模型。
- 浮窗：可拖动、可一键收成 52px 单行条，单行仍可输入、发送、停止、切换模式。
- 三种模式：**单次指令**、**持续对话**（自动再听，说「退出对话」退出）、**长任务**（可见步骤计划、逐步执行与验证、步数/重试/时限护栏）。
- 安全门：高风险动作先确认；可对普通高风险类别**永久授权**（默认关闭；payment/credential 不纳入一键授权，可随时撤销）。
- 录制与脚本：录制真实操作生成可复用脚本，敏感输入不落盘；结束录制后立即返回，脚本后台编译。

```powershell
# 开发环境依赖（也依赖仓库内 src-python 的后端模块）
python -m pip install -r desktop-agent/requirements.txt

# 直接运行浮窗
python desktop-agent/agent.py --ui

# 构建独立语音助手（PyInstaller onedir）
python desktop-agent/build_voice_exe.py
```

更多细节见 [`desktop-agent/README.md`](desktop-agent/README.md)。

## 隐私与安全

- API Key、模型配置、用户数据与日志存放在本机用户数据目录，不在仓库中；`.env`、私钥、本地配置、录制数据均被 `.gitignore` 排除。
- 语音、模型与浏览器数据默认仅使用本机资源；使用云端模型时，仅发送完成当前指令所需的内容。
- 高风险动作经过本机安全门确认；默认不会静默执行支付、凭据等敏感操作。
- 本软件不包含遥测与云端数据上报逻辑。

## 浏览器插件签名私钥

`build-assets/extension-key.pem` 是浏览器插件的 CRX3 私有签名密钥，已被 `.gitignore` 排除、**不在仓库里**。全新克隆后不要复用别人的密钥：

```powershell
node scripts/gen-extension-key.cjs
```

把脚本打印的 `"key"` 写回 `browser-extension/manifest.json`；**插件签名私钥与 `manifest.key` 必须同源**，否则桌面版会拒绝打包（浏览器报 `Invalid key`）。扩展 ID 由公钥派生，更换密钥会改变扩展 ID。不要把生成的 `.pem`、CRX 或 `build-assets/` 提交到版本库。

## 参与贡献

欢迎通过 Issue 和 Pull Request 改进 DictaScript。提交前请阅读 [`CONTRIBUTING.md`](CONTRIBUTING.md)，并确保不提交 API Key、Cookie、账号截图、日志或本机路径等敏感信息。

## 许可证

项目以 Apache License 2.0 发布，详见 [`LICENSE`](LICENSE)。第三方组件、构建工具与语音模型的许可和声明见 [`NOTICE`](NOTICE)、[`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md) 以及 [`licenses/`](licenses/README.md)。安装包内同样包含这些文件。
