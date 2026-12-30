# 第三方许可与声明

本文件是 0.9.0 发布包的工程清单，**不是法律意见**。项目自身代码按 Apache License 2.0 授权；随 Release 安装包分发的第三方组件、构建工具和语音模型仍按各自许可授权，不因本项目的 Apache-2.0 许可而改变。第三方依赖的版本与许可以其安装元数据、包内 LICENSE 原文及下述许可材料为准。

## 1. 项目许可与范围

- 项目自身代码：Apache License 2.0，见 [LICENSE](LICENSE) 与 [NOTICE](NOTICE)。
- 范围：Tauri 主平台、Python 后端、语音助手、浏览器扩展、构建脚本与随仓库提供的运行时代码。
- 源码仓库不含 `release*`、`.venv`、模型权重、插件私钥或真实配置；`build-assets/`、`release-tauri/`、`release-voice/`、`release/` 均被忽略。
- [Releases](https://github.com/Sky01-demon/DictaScript/releases) 中的 Windows 安装包含 DictaScript 主平台、语音助手、语音模型以及项目/第三方许可材料。安装目录根部包含 `LICENSE`、`NOTICE`、`THIRD-PARTY-NOTICES.md`，`licenses/` 目录包含许可原文与依赖清单。
- 旧 `electron/` 入口仅历史兼容；若构建/分发 Electron 版本，还涉及 Electron/Chromium/Node.js/FFmpeg/NSIS 等，本文件不覆盖该二进制的完整再分发合规。当前发布路径为 Tauri。

## 2. 关键事项

| 事项 | 状态/要求 |
| --- | --- |
| **pynput（LGPLv3）** | 已从主平台 Nuitka 运行时的编译输入中移出：`src-python/pyproject.toml` 使用 `--nofollow-import-to=pynput`；`scripts/tauri-build.mjs` 把 venv 中未修改的 `pynput` 源码复制到 `runtime/vendor/pynput` 并附 `COPYING.LGPL`。分发时保留源码与许可，允许用户替换该库。 |
| **SenseVoiceSmall int8 模型** | 不在源码仓库中；随 0.9.0 Release 安装包分发。`model.int8.onnx` 与 `tokens.txt` 来自 k2-fsa/sherpa-onnx 的 `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17` 发布，是 SenseVoiceSmall 的 ONNX/INT8 衍生权重。官方 `SenseVoiceSmall` 许可说明确认适用 FunASR Model Open Source License Agreement v1.1，并允许商业使用及随安装包分发 ONNX/INT8 等衍生权重；使用时须署名并保留模型名称。见 [licenses/README.md](licenses/README.md)、`licenses/SenseVoiceSmall-MODEL_LICENSE.md` 与 `licenses/FunASR-MODEL_LICENSE.txt`。 |
| **Silero VAD** | 随语音助手分发的 `silero_vad.onnx` 为 Silero VAD 模型，MIT License，Copyright (c) 2020-present Silero Team；见 `licenses/Silero-VAD-LICENSE.txt`。 |
| **sherpa-onnx** | 语音识别运行时/工具，Apache-2.0；见 `licenses/sherpa-onnx-LICENSE.txt`。 |
| **PyInstaller（语音 EXE 构建工具）** | 仅构建期使用；语音 PYZ 中已排除 `PyInstaller`、`altgraph`、`pefile`、`win32ctypes`、`setuptools`。PyInstaller 为 GPLv2-or-later 且带 bootloader 例外；许可文本见 `licenses/build-tools/PyInstaller-COPYING.txt` 与 `PyInstaller-hooks-contrib-LICENSE.txt`。 |
| **Nuitka（AGPLv3 + Runtime Library Exception v1.0）** | 主平台 `runtime.exe` 的构建工具；不是把 Nuitka 自身当作普通运行时依赖分发。其运行时库/生成代码受 Nuitka Runtime Library Exception 约束；许可/例外说明见 `licenses/build-tools/Nuitka-LICENSE.txt`、`Nuitka-LICENSE-RUNTIME.txt`、`Nuitka-NOTICE.txt`。 |
| **Electron / Chromium / Node / FFmpeg** | 旧 Electron 构建才涉及；`release/` 不在仓库。若分发旧包，需附 Electron/Chromium/Node 等许可文本并完整核对；当前默认构建与发布路径是 Tauri。 |
| **WebView2 Runtime** | 由 Windows/微软提供。安装包使用 Tauri 的 `embedBootstrapper` 模式引导 WebView2；相关系统组件适用微软的条款。 |
| **第三方系统与数据** | 本仓库不授权你使用他人模型、网站、ERP、微信或企业系统；请自行确认账号授权、数据合规与第三方条款。 |

## 3. 语音模型文件与许可

以下文件随 0.9.0 Release 安装包位于 `voice-assistant/_internal/models/sensevoice-int8/`；源码仓库不提交这些权重。

| 文件 | 大小（字节） | SHA-256 | 来源与许可 |
| --- | ---: | --- | --- |
| `model.int8.onnx` | 239233841 | `c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51` | SenseVoiceSmall 的 ONNX/INT8 衍生权重，来自 k2-fsa/sherpa-onnx `asr-models` 发布；FunASR Model Open Source License Agreement v1.1。 |
| `tokens.txt` | 315894 | `f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc` | 同上模型发布。 |
| `silero_vad.onnx` | 643854 | `9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6` | Silero VAD，MIT。 |

SenseVoiceSmall 署名：

> SenseVoiceSmall by FunAudioLLM / FunASR, Alibaba Group. [Original model](https://huggingface.co/FunAudioLLM/SenseVoiceSmall) · [FunASR Model License v1.1 and SenseVoiceSmall clarification](https://github.com/QwenAudio/SenseVoice/blob/main/MODEL_LICENSE.md)

官方说明明确允许商业使用，并允许以原始、转换、量化或压缩形式分发权重（包括 ONNX、INT8 和随安装包分发）。使用、复制、修改或分发时需注明来源与作者并保留相关模型名称。详见 `licenses/SenseVoiceSmall-MODEL_LICENSE.md`（官方说明与协议原文）和 `licenses/FunASR-MODEL_LICENSE.txt`。

## 4. Python 依赖（主平台运行时与语音助手）

当前构建环境的 Python distribution 元数据见 [licenses/python-packages.csv](licenses/python-packages.csv)（83 个条目）。主要直接依赖（以实际安装版本/元数据为准）：

| 包 | 典型许可 | 用途/备注 |
| --- | --- | --- |
| uiautomation、comtypes | MIT/Apache-2.0 | Windows UI 自动化；comtypes 含动态导入 |
| Pillow | HPND | 图像处理（许可证以发行包内文本为准） |
| playwright | Apache-2.0 | 浏览器自动化；其 driver 内含 Node.js 等组件及许可 |
| pymysql、pg8000、python-tds、pypdf、python-docx、croniter、lxml、pythonnet、clr_loader | 以各包元数据/包内 LICENSE 为准（MIT/BSD/Apache 等） | 数据库、文档、计划任务、.NET 桥 |
| sherpa_onnx、sherpa-onnx-core、sounddevice、webrtcvad-wheels、numpy | 以各包元数据/包内 LICENSE 为准（MIT/BSD 等） | **语音助手** |
| pynput | LGPLv3 | 主平台录制；外部源码提供，不编入 runtime.exe |
| pywebview、bottle、proxy_tools、pywin32、pythonnet | 以元数据/包内文本为准 | 语音/桌面 UI 支持 |

- `nuitka` 为 AGPLv3 + Runtime Library Exception；`PyInstaller` 为 GPLv2-or-later 且带 bootloader 例外。不要仅凭元数据空字段判断“无许可”。
- CSV 是依赖元数据快照，不替代各发行包内的许可证原文；Python 包的许可文件通常位于 `*.dist-info/licenses/`。

## 5. npm / Node 依赖

- `package-lock.json` 已提交；当前清单包含 872 个包条目（268 个 production、592 个 development、12 个 optional），见 [licenses/npm-packages.csv](licenses/npm-packages.csv)。按实际选择与署名要求处理 MIT、ISC、Apache-2.0、BSD、CC-BY-4.0（caniuse-lite，开发依赖）等许可。
- 需注意的组合许可：`jszip` 为 MIT OR GPL（可选 MIT）；`caniuse-lite` 为 CC-BY-4.0；`@zone-eu/mailsplit` 为 MIT OR EUPL（选 MIT）。
- Electron 33 / electron-builder 25 等仅旧入口使用；默认 `npm run build` 为 Tauri 前端，不再默认打包 Electron。

## 6. Rust / Tauri 与 vendored 组件

- 当前 Windows GNU 目标的 registry/git 依赖共 234 个 crate，均带 license 字段，清单见 [licenses/rust-packages.csv](licenses/rust-packages.csv)。它由 `cargo metadata --format-version 1 --locked --offline --filter-platform x86_64-pc-windows-gnu` 生成；具体许可文本以各 crate 包内 LICENSE 及上游仓库为准。
- `vendor/tauri-plugin-py-runtime`：上游 `InfernalAzazel/tauri-plugin-py-runtime` v0.3.0，作者 kylin，**MIT OR Apache-2.0**；`LICENSE-MIT`、`LICENSE-APACHE` 已在目录内，副本见 `licenses/third-party/`。
- Tauri、wry、tao、NSIS、WebView2 引导器等组件的许可与再分发条款以其各自官方文本为准；本文件仅列出工程核对结果，不替代逐项法律审计。

## 7. 构建工具与模型来源

- **Nuitka 4.4.3**：AGPLv3 + Nuitka Runtime Library Exception v1.0；生成的主平台运行时含 Nuitka 运行时库/代码，不要声称“运行时不包含 Nuitka 代码”。
- **PyInstaller 6.22.3**：GPLv2-or-later + bootloader 例外；语音 PYZ 已排除构建期模块，仍随安装包附带其许可并复核 bootloader/loader 文件。
- **SenseVoiceSmall / FunASR**：官方 `QwenAudio/SenseVoice` 的 `MODEL_LICENSE.md` 确认适用 FunASR Model Open Source License Agreement v1.1，并明确允许商业使用及分发原版/转换/量化/压缩权重（含 ONNX、INT8）。本项目随安装包分发的权重来源于 k2-fsa/sherpa-onnx 的官方转换发布，并按许可署名、保留模型名称、随包提供许可文本。
- **Silero VAD**：MIT License，Copyright (c) 2020-present Silero Team。
- **参考与灵感**：语音/桌面助手的部分设计参考了以下公开项目，仓库未复制其源码或素材：MiniSkydive（Apache-2.0）、Freefall（MIT）、Opensky（MIT）。若发现归属遗漏，请提供证据以便更正。

## 8. 复核

- Python：读取 `importlib.metadata.distributions()` 的 `Name/Version/License*/Classifier`；npm：从 `package-lock.json` 的 `packages[].license` 汇总；Rust：从 `cargo metadata`（当前 Windows 目标）汇总。清单见 `licenses/*.csv`。
- 2026-12-30 对 0.9.0 Release 安装包核对：模型文件哈希与上表一致；安装包包含 `LICENSE`、`NOTICE`、`THIRD-PARTY-NOTICES.md` 与 `licenses/`。安装包未做 Authenticode 代码签名。
- 本文件是工程清单，不是法律意见；未覆盖的模型/二进制/工具链条款，以相应权利人许可原文为准。
