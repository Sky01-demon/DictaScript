# 第三方许可与声明（r41 审计快照）

本文件是工程清单，**不是法律意见**。本仓库只包含 DictaScript RPA 平台及其语音助手的源码；不发布模型或二进制安装包。任何人自行构建并分发二进制/模型前，必须逐项确认许可、附上所需文本并完成未决事项。第三方依赖的版本与许可以其安装元数据及包内 LICENSE 文本为准。

## 1. 项目许可与范围

- 项目自身代码：Apache License 2.0，见 [LICENSE](LICENSE) 与 [NOTICE](NOTICE)。
- 范围：Tauri 主平台、Python 后端、语音助手、浏览器扩展、构建脚本与随仓库提供的运行时代码。
- 旧 `electron/` 入口仅历史兼容；若构建/分发 Electron 版本，还涉及 Electron/Chromium/Node.js/FFmpeg/NSIS 等，本文件不覆盖该二进制的完整再分发合规。
- 本仓库不含 `release*`、`.venv`、模型文件、插件私钥或真实配置；`build-assets/`、`release-tauri/`、`release-voice/`、`release/` 均被忽略。

## 2. 关键事项（发布前必读）

| 事项 | 状态/要求 |
| --- | --- |
| **pynput（LGPLv3）** | r41 已将 pynput 从主平台 Nuitka 运行时的编译输入中移出：`src-python/pyproject.toml` 不再包含 `--include-package=pynput`，改为 `--nofollow-import-to=pynput`；`scripts/tauri-build.mjs` 把 venv 中未修改的 `pynput` 源码复制到 `runtime/vendor/pynput` 并附 `COPYING.LGPL`。分发时必须保留源码与许可，允许用户替换该库。 |
| **SenseVoiceSmall int8 模型** | **未随仓库分发**；`model.int8.onnx`、`silero_vad.onnx`、`tokens.txt` 的来源、版本、许可证与商用/再分发条件**尚未在本地核实**。使用者需从模型权利人处取得并遵守其条款；不得把模型默认视为 Apache-2.0。没有模型时语音识别不可用。 |
| **PyInstaller（语音 EXE 构建工具）** | 仅构建期使用。r41 在 `desktop-agent/build_voice_exe.py` 的 `excludes` 加入 `PyInstaller`、`altgraph`、`pefile`、`win32ctypes`、`setuptools`，并从重建后的 PYZ 确认这些顶层模块为 0；PyInstaller bootloader 的例外条款只覆盖其 bootloader/loader 等指定部分。发布前仍需按实际产物复核许可文本。 |
| **Nuitka（AGPLv3 + Runtime Library Exception v1.0）** | 主平台 `runtime.exe` 的构建工具；不是把 Nuitka 自身当作运行时依赖分发。其运行时库/生成代码受 Nuitka Runtime Library Exception 约束，发布时保留相关许可/例外说明并复核实际产物。 |
| **Electron / Chromium / Node / FFmpeg** | 旧 Electron 构建才涉及；`release/` 不在仓库。若分发旧包，需附 Electron/Chromium/Node 等许可文本并完整核对；当前默认构建与发布路径是 Tauri。 |
| **第三方系统与数据** | 本仓库不授权你使用他人模型、网站、ERP、微信或企业系统；请自行确认账号授权、数据合规与第三方条款。 |

## 3. Python 依赖（主平台运行时与语音助手）

r41 在隔离 venv 中读取了已安装 distribution 的元数据。主要直接依赖（以实际安装版本/元数据为准）：

| 包 | 典型许可 | 用途/备注 |
| --- | --- | --- |
| uiautomation、comtypes | MIT/Apache-2.0 | Windows UI 自动化；comtypes 含动态导入 |
| Pillow | HPND | 图像处理（许可证以发行包内文本为准） |
| playwright | Apache-2.0 | 浏览器自动化；其 driver 内含 Node.js 等组件及许可 |
| pymysql、pg8000、python-tds、pypdf、python-docx、croniter、lxml、pythonnet、clr_loader | 以各包元数据/包内 LICENSE 为准（MIT/BSD/Apache 等） | 数据库、文档、计划任务、.NET 桥 |
| sherpa_onnx、sherpa-onnx-core、sounddevice、webrtcvad-wheels、numpy | 以各包元数据/包内 LICENSE 为准（MIT/BSD 等） | **语音助手** |
| pynput | LGPLv3 | 主平台录制；r41 外部源码提供，不编入 runtime.exe |
| pywebview、bottle、proxy_tools、pywin32、pythonnet | 以元数据/包内文本为准 | 语音/桌面 UI 支持 |

- `nuitka` 为 AGPLv3 + Runtime Library Exception；`PyInstaller` 为 GPLv2-or-later 且带 bootloader 例外。不要仅凭元数据空字段判断“无许可”。
- 语音包与运行时包内部分包没有附带许可文件；**分发二进制前必须补齐所有随产物分发的第三方 LICENSE/NOTICE 文本**并保留各 wheel 的 `*.dist-info/licenses`。

## 4. npm / Node 依赖

- `package-lock.json` 已提交，r41 快照中包含 872 个带 license 字段的包条目；按要求需按实际选择与署名要求处理 MIT、ISC、Apache-2.0、BSD、CC-BY-4.0（caniuse-lite，开发依赖）等许可。
- 需注意的组合许可：`jszip` 为 MIT OR GPL（可选 MIT）；`caniuse-lite` 为 CC-BY-4.0；`@zone-eu/mailsplit` 为 MIT OR EUPL（选 MIT）。
- Electron 33 / electron-builder 25 等仅旧入口使用；默认 `npm run build` 为 Tauri 前端，不再默认打包 Electron。

## 5. Rust / Tauri 与 vendored 组件

- Tauri 2、wry、tao 等 Rust crates 的完整许可清单**尚未完成**；`Cargo.lock` 可锁定版本但不能代替许可文本。发布前需用离线/在线 cargo 元数据工具生成并归档全部 crates 的 LICENSE。
- `vendor/tauri-plugin-py-runtime`：上游 `InfernalAzazel/tauri-plugin-py-runtime` v0.3.0，作者 kylin，**MIT OR Apache-2.0**；`LICENSE-MIT`、`LICENSE-APACHE` 已在目录内。发布前建议补充上游 commit 与修改说明。NOTICE 已补署名。
- WebView2 Runtime 由 Windows/微软提供；NSIS、WebView2 引导器由 Tauri 构建链下载/使用，分发安装包前复核其许可。

## 6. 构建工具与模型

- **Nuitka 4.x**：AGPLv3 + Nuitka Runtime Library Exception v1.0；生成的主平台运行时含 Nuitka 运行时库/代码，不要声称“运行时不包含 Nuitka 代码”。
- **PyInstaller**：GPLv2-or-later + bootloader 例外；r41 已排除语音 PYZ 中 PyInstaller 构建期模块；仍应附带其许可并复核 bootloader/loader 文件。
- **SenseVoiceSmall / FunASR / Silero VAD**：模型文件未入库。其名称、来源、许可证全文与是否允许再分发**待权利人/模型卡确认**；在确认前不要把含模型产物对外分发。
- **参考与灵感**：语音/桌面助手的部分设计参考了以下公开项目，仓库未复制其源码或素材：MiniSkydive（Apache-2.0）、Freefall（MIT）、Opensky（MIT）。若发现归属遗漏，请提供证据以便更正。

## 7. 复核

- Python：读取 `importlib.metadata.distributions()` 的 `Name/Version/License*/Classifier`；npm：从 `package-lock.json` 的 `packages[].license` 汇总；Rust 与随二进制分发的第三方文件需单独核对。
- 本文件未覆盖的模型/二进制/工具链条款，以相应权利人许可原文为准。
