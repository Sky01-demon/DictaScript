# THIRD-PARTY NOTICES — Free-RPA Next (voice / reusable-script round 2026-12-24)

> 非法律意见（not legal advice）。本清单由本机安装元数据与 `package-lock.json` 自动汇总，发布日期前请权利人或法务复核。
> 本轮新增 `LICENSE`（Apache-2.0 全文）+ `NOTICE`；本文件是依赖/捆绑二进制清单与合规待办。

## 1. 需要用户/权利人开源前重点处理（非法律意见）

- **pynput 1.8.2 — LGPLv3**：`src-python/pyproject.toml` 的 Nuitka 参数含 `--include-package=pynput`，且 `rpa_backend/recorder.py` 顶层 `from pynput import keyboard, mouse`，所以 **当前 `release-tauri/runtime/runtime.exe` 内已静态编入 pynput**（目录列表看不到并不代表没有；它是 C 编译进 exe 的）。
  - LGPLv3 对「可替换/可重新链接」有要求；Nuitka 把纯 Python 包静态 C 编译进单一 exe，需妥善处理后再以 Apache-2.0 对外发布。可选方向：(a) 将 pynput 改为 exe 同级外置可替换 .py/.pyd 目录动态加载；(b) 随发布提供可重链接的目标文件/源码与构建脚本；(c) 换用 MIT 等宽松库或 ctypes 自研键盘/鼠标钩子。是否及如何做由权利人权衡。
  - **r15 最终语音助手为 PyInstaller 6.22.3 onedir（字节码，不是 Nuitka C 编译）双 exe**：`Free-RPA-Voice-Assistant.exe`（窗口 GUI，无黑控制台）+ `Free-RPA-Voice-CLI.exe`（命令行/自动化），共用同一 PYZ。`PYZ-00.toc` 实测 `pynput / playwright / cv2 / imageio_ffmpeg / rpa_backend.recorder / rpa_backend.browser / pystray` 全 0（**pystray 0.19.5 为 LGPLv3，已弃用并卸载，无托盘依赖**）；磁盘无 `rpa_backend` 源码 .py。r15 新增捆绑依赖见下方 §3 的「r15 语音 ASR/VAD 新增第三方」；早期 Nuitka build3 语音 exe 与 hybrid 降级包已作废（详见 `docs/语音操作屏幕与可复用脚本-20261224.md` §3.1）。
- **Nuitka 4.4.3 — AGPLv3（构建工具，不随产品运行时分发）**：仍用于把主后端编译为 `release-tauri/runtime/runtime.exe`；Nuitka 的运行时组件是否附带额外义务请自行核对。**PyInstaller 6.22.3 — GPLv2-or-later with bootloader exception**：用于语音助手 onedir；其 bootloader 随 `Free-RPA-Voice-Assistant.exe` 分发（GPL 的 bootloader 例外允许打包后的应用以 Apache-2.0 等任意许可发布；打包工具本身仍为 GPL，装在隔离目录（可用 `RPA_PYI_LIB` 指定），未加入项目 venv）。发布前请保留其 LICENSE/NOTICE 文本并复核。
- **FFmpeg / OpenCV / onnxruntime / ddddocr / numpy**：`src-python/pyproject.toml` 的 `nuitka-args` 已 `--nofollow-import-to=ddddocr,onnxruntime,cv2,numpy`；实际检查 `release-tauri/runtime/` 无 `ffmpeg/avcodec/avformat/opencv/onnx/cv2` 等文件。venv 里装有的 `imageio-ffmpeg`/`opencv-python`/`numpy` 未打进主 `runtime.exe`。**r15 语音包是独立 PyInstaller 目录：必须包含 numpy 2.5.5 与 sherpa_onnx/lib/onnxruntime.dll（Sherpa 自带 ONNX Runtime 原生库，不是 Python onnxruntime 包）用于本机 SenseVoice 推理；不再把整个语音包描述为不含 numpy/onnxruntime。** Playwright、cv2、imageio_ffmpeg 在语音包中仍为 0。
- **certifi（MPL-2.0）**：文件级弱 copyleft，若修改其文件需公开修改；原样随依赖分发并保留许可声明。
- **npm 锁文件许可证汇总**（872 个带 license 字段的包；含 devDependencies）：MIT 699、ISC 99、Apache-2.0 20、Apache-2.0 OR MIT 12、BSD-3-Clause 11、BSD-2-Clause 10、BlueOak-1.0.0 8、0BSD 2，其余单包各 1。
  - 仅有的 GPL 字样包：`jszip@3.10.2` 是 **`(MIT OR GPL-3.0-or-later)` 双许可——我们选择 MIT**；`(MIT OR EUPL-1.1+)`、`(MIT OR CC0-1.0)`、`(WTFPL OR ISC)`、`(WTFPL OR MIT)` 同理按 MIT/ISC 选。主依赖（react/antd/xyflow/zustand/playwright 等）未发现 GPL-only 许可证。
  - 可用 `node -e` 脚本从 `package-lock.json` 重算许可汇总。

## 2. 随发布的 Python 组件（按 venv 安装元数据；全部版本源自本机 2026-12-24 扫描）

`release-tauri/runtime/runtime.exe` 由 `src-python/pyproject.toml` 的 `--include-package`/`--include-package-data` 等参数打包；下表为 venv 的全部已安装 dist（含构建/开发工具，标注的排除项未进入 runtime）。

| 包 | 版本 | 许可证（元数据） |
|---|---|---|
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| asn1crypto | 1.5.1 | MIT |
| attrs | 26.1.0 | MIT |
| bottle | 0.13.5 | MIT |
| certifi | 2026.11.20 | MPL-2.0 |
| cffi | 2.1.1 | MIT-0 |
| charset-normalizer | 3.5.3 | MIT |
| click | 8.5.1 | BSD-3-Clause |
| clr_loader | 0.3.1 | 未声明（见包内 LICENSE） |
| coloredlogs | 15.0.1 | MIT |
| comtypes | 1.5.0 | MIT |
| croniter | 8.0.0 | MIT |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause |
| ddddocr | 1.6.1 | The MIT License (MIT) Copyright © 2022 <copyright holders>  Permission is hereby granted, free of ch… |
| et_xmlfile | 2.0.0 | MIT |
| flatbuffers | 26.12.11 | Apache 2.0 |
| greenlet | 3.5.6 | MIT AND PSF-2.0 |
| h11 | 0.16.0 | MIT |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpcore2 | 2.18.1 | BSD-3-Clause |
| httpx | 0.29.0 | BSD-3-Clause |
| httpx-sse | 0.4.3 | MIT |
| httpx2 | 2.18.1 | BSD-3-Clause |
| humanfriendly | 10.1 | MIT |
| idna | 3.22 | BSD-3-Clause |
| imageio-ffmpeg | 0.8.2 | BSD-2-Clause |
| jsonschema | 4.26.0 | MIT |
| jsonschema-specifications | 2025.9.1 | MIT |
| lxml | 6.2.1 | BSD-3-Clause |
| mcp | 1.30.0 | MIT |
| mcp-types | 2.3.0 | MIT |
| mpmath | 1.3.0 | BSD |
| Nuitka | 4.4.3 | GNU Affero General Public License v3 |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| onnxruntime | 1.20.1 | MIT License |
| opencv-python | 5.1.0.95 | Apache 2.0 |
| openpyxl | 3.1.5 | MIT |
| opentelemetry-api | 1.46.2 | Apache-2.0 |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pg8000 | 1.31.8 | BSD 3-Clause License |
| pillow | 13.0.0 | MIT-CMU |
| pip | 26.3.1 | MIT |
| playwright | 1.66.0 | Apache-2.0 |
| protobuf | 7.37.1 | BSD-3-Clause |
| proxy_tools | 0.1.0 | MIT |
| pycparser | 3.12 | BSD-3-Clause |
| pydantic | 2.14.4 | MIT |
| pydantic-settings | 2.16.4 | MIT |
| pydantic_core | 2.50.5 | MIT |
| PyJWT | 2.15.1 | MIT |
| PyMySQL | 1.2.4 | MIT |
| pynput | 1.8.2 | LGPLv3 |
| pypdf | 7.4.0 | BSD-3-Clause |
| pyreadline3 | 3.6.1 | BSD-3-Clause |
| python-dateutil | 4.0.0 | BSD-3-Clause |
| python-docx | 1.2.0 | MIT |
| python-dotenv | 1.2.4 | BSD-3-Clause |
| python-multipart | 0.0.35 | Apache-2.0 |
| python-tds | 1.17.1 | MIT |
| pythonnet | 3.2.1 | MIT |
| pywebview | 6.2.1 | BSD 3-Clause License  Copyright (c) 2014-2017, Roman Sirokov All rights reserved.  Redistribution an… |
| pywin32 | 312 | PSF |
| referencing | 0.37.0 | MIT |
| reportlab | 5.1.3 | BSD license (see license.txt for details), Copyright (c) 2000-2025, ReportLab Inc. |
| rpds-py | 2026.9.1 | MIT |
| scramp | 1.5.0 | MIT-0 |
| six | 1.17.0 | MIT |
| sse-starlette | 4.0.1 | BSD-3-Clause |
| starlette | 1.10.0 | BSD-3-Clause |
| sympy | 1.14.0 | BSD |
| tauri-runtime | 0.3.0 | MIT OR Apache-2.0 |
| truststore | 0.10.5 | MIT |
| typing-inspection | 0.4.5 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| tzdata | 2026.6 | Apache-2.0 |
| uiautomation | 2.0.29 | Apache 2.0 |
| uvicorn | 0.58.0 | BSD-3-Clause |

来源/许可证全文：各包安装目录的 `*.dist-info/METADATA`、`LICENSE*` 或上游仓库；若需以源码/再分发形式发布，请保留每个包自带的 LICENSE 文件（pip/Nuitka 产物中未必自动带出全部文本，发布前应补齐）。

## 3. 捆绑/运行时二进制与素材

| 组件 | 位置 | 许可/说明 |
|---|---|---|
| Python 3.12 运行时 (python312.dll, python3.dll, stdlib pyd) | release-tauri/runtime/、语音助手 exe | PSF License（Python Software Foundation） |
| OpenSSL 3 (libcrypto-3-x64.dll, libssl-3-x64.dll) | release-tauri/runtime/ | OpenSSL 3 系 Apache-2.0（保留其版权/许可见发行包）；Pillow/cryptography 等依赖用到 |
| SQLite (sqlite3.dll) | release-tauri/runtime/ | Public Domain |
| MSVC 运行库 (vcruntime140.dll, vcruntime140_1.dll 等) | release-tauri/runtime/ | Microsoft Visual C++ Redistributable 再分发条款（非 Apache-2.0 源代码） |
| pywebview 6.2.1 + pythonnet 3.2.1 + clr_loader 0.3.1 + comtypes | 语音助手 exe / venv | BSD-3-Clause / MIT / MIT / MIT；含 SocketsHttpHandler 等运行时按各自许可 |
| Microsoft.Web.WebView2.Core.dll / WebView2Loader.dll | 语音助手 exe 的 webview/lib、release-tauri/WebView2Loader.dll | Microsoft WebView2 SDK / 可再分发组件（见包内 license）；依赖系统已装 Edge WebView2 Runtime |
| uiautomation 2.0.29 | 语音助手 exe / runtime | Apache-2.0 |
| sherpa-onnx 2.0.4 + sherpa_onnx/lib（onnxruntime.dll 等） | 语音助手 `_internal\sherpa_onnx` | sherpa-onnx Apache-2.0；ONNX Runtime MIT（Sherpa 随 wheel 分发，不是 `onnxruntime` Python 包） |
| sounddevice 0.5.6 + PortAudio（`_sounddevice_data\portaudio-binaries\libportaudio64bit.dll`） | 语音助手 `_internal` | sounddevice MIT；PortAudio MIT（wheel 附带；另一平台 DLL 也被 collect_all 模式一并收集） |
| webrtcvad-wheels 2.0.14.post1 | 语音助手 PYZ（SILERO 模型不可用时的兜底 VAD） | MIT |
| NumPy 2.5.5 | 语音助手 PYZ / `_internal` | BSD-3-Clause + 0BSD/MIT/Zlib/CC0 混合（BSD 家族，包内保留 LICENSES；主 runtime 仍排除） |
| SenseVoiceSmall int8 ONNX（model.int8.onnx 239,233,841 B + tokens.txt） | 语音助手 `_internal\models\sensevoice-int8` | **FunASR Model License / FunAudioLLM（Alibaba Tongyi Lab；HuggingFace metadata=other，非 Apache-2.0）**：<https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17>（sherpa-onnx 导出；原始 FunAudioLLM/SenseVoiceSmall）——发布前请复核模型许可并保留来源/许可文本 |
| Silero VAD ONNX（silero_vad.onnx 643,854 B） | 语音助手 `_internal\models\sensevoice-int8` | silero-vad 模型（MIT，上游 snakers4/silero-vad；出自 sherpa-onnx 配套资产） |
| Nuitka runtime / PyInstaller 6.22.3 bootloader（`Free-RPA-Voice-Assistant.exe` 顶层） | release-tauri/runtime、release-voice/Free-RPA-Voice-Assistant | Nuitka 构建产物按 Nuitka 许可复核；PyInstaller bootloader 为 GPLv2-or-later with bootloader exception，随应用分发时该例外适用；工具在隔离目录 pyi-lib，未进 venv；发布前请保留第三方 LICENSE/NOTICE 并复核（非法律意见） |
| 图标/Fonts | — | 仓库内既有图标来自项目自有素材；本轮未引入第三方图片/字体。如后续引入需列明许可 |

**未捆绑**：FFmpeg/OpenCV/imageio_ffmpeg/Playwright/onnxruntime **Python 包**在语音包中为 0（Sherpa 自带 `sherpa_onnx/lib/onnxruntime.dll` 除外，见上表）；Playwright 浏览器二进制不在 exe 中（仅 driver，按需另装，遵循 Apache-2.0）。**r15 新图标** `voice-assistant.ico/png` 为 WorkBuddy 于本项目内生成的原创素材（蓝紫底+白麦+薄荷声波徽章；无第三方图片/字体），已在 exe/窗口/快捷方式/header 统一使用。

## 4. 参考项目（仅思路借鉴，未复制源码/素材）

| 项目 | 来源 | 许可 | 借鉴点 |
|---|---|---|---|
| MiniSkydive | https://github.com/MiG-NJU/MiniSkydive | Apache-2.0 | Fast action vs deep planning；打断即停；执行后验收（did it succeed） |
| Freefall | https://github.com/walidboulanouar/freefall | MIT | instant 命令严格匹配；safety gate 高风险确认/防重复；#N 可访问性元素动作；用户接管打断 |
| Opensky | https://github.com/saadkamal/opensky | MIT | 两级路由（本地快捷/视觉）；0..1000 归一化坐标；epoch 取消；隐私默认 |
| inside-opensky 工程文章 | Opensky 项目 | 仅阅读文章作思路 | 批校验上限、会话计数、避免浮条遮挡等 |

上述项目均不是本轮代码来源（我们自己实现），故未在源码中复制其版权头；如后续确实移植任何代码片段，请在该文件/源码头保留原作者版权与许可证全文并更新本 NOTICE。Freefall 作者为 Walid Boulanouar；Opensky 作者 Saad Kamal；MiniSkydive 由南京大学 MiG 组维护——以上版权人信息请以各项目 LICENSE 文件为准。

## 5. 重新生成 / 验证

- npm：从 `package-lock.json` 的 `packages[].license` 汇总（本机 node v24 脚本，输出 `npm-deps-scan.txt`）。
- Python：`importlib.metadata.distributions()` 读 `Name/Version/License*/Classifier`（输出 `python-deps-scan.txt`）。
- 捆绑二进制：`release-tauri/runtime` 目录列表 + 名称 grep（0 个 ffmpeg/opencv/onnx/cv2）。
- r15 语音助手产物为 PyInstaller onedir（不再是 Nuitka）：构建日志 `lead\r16-voice-pyi-build.log`，包内 PYZ 为 `lead\pyi-ux-build\work\Free-RPA-Voice-Assistant\PYZ-00.toc`；历史 Nuitka 语音 build3/hybrid 已作废，`release-voice\nuitka-report.xml` 是 04:00 失败残报告，不可作为 r15 交付证据。Nuitka 仅用于主 `runtime.exe`。
