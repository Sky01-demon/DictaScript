# 许可材料

本目录随 DictaScript 源码和 Windows Release 安装包提供；安装后位于安装目录的 `licenses/`，同目录根部还会放置 `LICENSE`、`NOTICE` 和 `THIRD-PARTY-NOTICES.md`。本目录是工程合规材料，**不是法律意见**；具体权利义务以许可证原文为准。

## 随安装包分发的语音模型

源码仓库不提交模型权重；Release 安装包的语音助手目录 `voice-assistant/_internal/models/sensevoice-int8/` 包含以下文件。这里的哈希是当前发布文件的实际 SHA-256。

| 文件 | SHA-256 | 来源与许可 |
| --- | --- | --- |
| `model.int8.onnx` | `c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51` | k2-fsa/sherpa-onnx 的 `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17` ONNX/INT8 转换版本，衍生自 FunAudioLLM 的 SenseVoiceSmall 权重。许可见 `SenseVoiceSmall-MODEL_LICENSE.md`。 |
| `tokens.txt` | `f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc` | 同上模型发布。 |
| `silero_vad.onnx` | `9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6` | Silero VAD 模型（Silero Team），MIT；见 `Silero-VAD-LICENSE.txt`。 |

### SenseVoiceSmall 署名

> SenseVoiceSmall by FunAudioLLM / FunASR, Alibaba Group. [Original model](https://huggingface.co/FunAudioLLM/SenseVoiceSmall) · [FunASR Model License v1.1 and SenseVoiceSmall clarification](https://github.com/QwenAudio/SenseVoice/blob/main/MODEL_LICENSE.md)

官方 `SenseVoiceSmall` 许可说明明确允许商业使用，并允许以原始、转换、量化或压缩形式分发权重（包括 ONNX、INT8，以及随安装包分发）。使用、复制、修改或分发时需按 FunASR Model Open Source License Agreement v1.1 注明出处和作者信息并保留模型名称。`SenseVoiceSmall-MODEL_LICENSE.md` 为官方说明与协议原文，`FunASR-MODEL_LICENSE.txt` 为 FunASR 协议独立副本；另附 `sherpa-onnx-LICENSE.txt`（Apache-2.0，运行时/转换工具）。

## 依赖许可元数据

- `python-packages.csv`：当前构建 venv 中 83 个 Python distribution 的名称、版本、许可元数据与主页。
- `npm-packages.csv`：`package-lock.json` 的 872 个包条目（含 268 个 production、592 个 development、12 个 optional），含许可字段与 resolved 地址。
- `rust-packages.csv`：`cargo metadata` 中当前 Windows GNU 目标的 234 个 registry/git 依赖 crate 的版本、SPDX 许可表达式、仓库与来源。

这些 CSV 是依赖元数据快照，不替代各发行包内的许可证原文；CSV 中的空值也不代表没有许可。Python 包许可文件通常位于 `*.dist-info/licenses/`，npm 包许可文件通常位于各包的 `LICENSE*`，Rust crate 许可可在其仓库或 crate 包内找到。依赖版本以 `package-lock.json`、Python 环境及 `Cargo.lock` 为准。

## 构建工具

- `build-tools/PyInstaller-COPYING.txt`：PyInstaller 许可与 bootloader 例外。
- `build-tools/PyInstaller-hooks-contrib-LICENSE.txt`：PyInstaller hooks-contrib 许可。
- `build-tools/Nuitka-LICENSE.txt`、`Nuitka-LICENSE-RUNTIME.txt`、`Nuitka-NOTICE.txt`：Nuitka 及其运行时库例外。
- `third-party/tauri-plugin-py-runtime-LICENSE-MIT.txt`、`tauri-plugin-py-runtime-LICENSE-APACHE.txt`：仓库内 vendored 插件的许可副本。

## 打包提示

发布或再分发安装包时，请保留安装目录根部的 `LICENSE`、`NOTICE`、`THIRD-PARTY-NOTICES.md` 以及整个 `licenses/` 目录；它们已经随 0.9.0 的 NSIS 安装包打包。
