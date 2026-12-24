# Free-RPA 桌面助手（desktop-agent）

参考 Skydive / Opensky / Freefall 的思路，在 Free-RPA 现有桌面能力上做的桌面 AI 助手：**看屏幕（按需截图 → 视觉模型）、听/收指令（文字 + 真实麦克风语音）、操作电脑（点击/滚动/输入/按键/打开白名单程序）**。

> **2026-12-24 r15 语音 UX 修复（当前）**：用户反馈 SAPI 识别不准/必须手动结束/图标状态栏丑后，默认 `voice.route="sensevoice"`（`voice_route_version=3`，旧 v1/v2 的 cloud/sapi 默认自动迁移）：`sensevoice_asr.py` 用 **sherpa-onnx 2.0.4 + SenseVoiceSmall int8** 本机离线中文识别（约 0.1–0.3 秒/条、零网络、零 Key；模型 `model.int8.onnx`+`tokens.txt`+`silero_vad.onnx` 随语音包 `_internal/models/sensevoice-int8` 提供，也可放 `%APPDATA%\free-rpa\asr-models\sensevoice-int8`）。麦克风改用 `sounddevice 0.5.6`（PortAudio）：`voice_input.py` + `endpoint_vad.py` 用 Silero VAD，**说完停顿约 0.65 秒自动结束并识别**（最短有效语音 250ms，10 秒没说话自动取消；`auto_stop/silence_ms/min_speech_ms/no_speech_timeout_s` 可配）；`webui.get_state()` 每 150ms 暴露 `mic_level`/`vad_phase`，浮窗画实时音量条并显示「上次听到」。语音转写后仍走同一 `submit()/agent.run` 安全门与脚本录制。手动点麦克风=提前结束并识别；Esc/停止键=取消不执行；`voice_stop` 以 `_voice_stopping` 原子认领避免自动与手动/双击重复转写。新 `voice-assistant.ico/png` 统一用于 exe、任务栏窗口、桌面快捷方式和 header（header 用 data URI 内嵌保证 WebView html-string 下可见）。**PyInstaller onedir 现在产出双 exe**：`Free-RPA-Voice-Assistant.exe`（GUI，console=False，无黑控制台）与 `Free-RPA-Voice-CLI.exe`（console=True，用于 `--wav/--json/--record-*` 自动化）；`build_voice_exe.py` 打包 sherpa_onnx/lib、PortAudio DLL、numpy 与模型（不再 exclude numpy），不包含 LGPL pystray。SAPI 仍是设置页可选的兼容兜底，云端/本地 OpenAI 兼容路线保留；详细证据/哈希见 [`docs/语音操作屏幕与可复用脚本-20261224.md`](../docs/语音操作屏幕与可复用脚本-20261224.md) §6。

> **2026-12-17 晚修正**：第一版把「数据不能上云」误读成「必须用本地 VLM」，还做成了朴素的 Tk 浮条。用户反馈「很丑啊，而且我没说调用本地模型吧」之后：
> - **默认路线改为复用 Free-RPA 现有云端 AI 配置**（`%APPDATA%\free-rpa\ai-config.json`）。截图**只在用户主动发送视觉指令时**发给已配置的模型；不后台抓屏、默认不落盘、审计不含图片 base64；默认仍需人工确认。
> - **界面改为 WebView2 现代浮层**（`webui.py` + `web/index.html`，pywebview 6.2.1 / Edge WebView2）。
> - 23:10 又按反馈「后面是白框不难看吗」修掉浅灰底：WebView2 在 Windows 上实际不透明，现改为**整窗深色满铺 + DWM 圆角**（窗口 950×268@125%），不再有浅色外框。
> - **本地 loopback VLM 仍可选**（设置里切换，或配置 `model.route="local"`）；本地守卫、动作白名单、确认/停止/接管、审计等安全机制不变。
> - **2026-12-18 凌晨补内网模式**：`network.mode="intranet"` 禁云端视觉/语音，只允许本机/内网私有地址；设置页新增「互联网模式 / 内网模式（禁云端）」开关。见[内网模式实测](../docs/desktop-agent-内网模式实测-2026-12-18.md)。
>
> 详细修正记录：[`docs/desktop-agent-云端视觉与WebView2界面修正-2026-12-17.md`](../docs/desktop-agent-云端视觉与WebView2界面修正-2026-12-17.md)。第一版参考分析与实测见 [`docs/本地桌面助手-Skydive参考与实现报告-2026-12-17.md`](../docs/本地桌面助手-Skydive参考与实现报告-2026-12-17.md)（其中“强制 local-only”已过时）。

---

## 1. 路线与能力

| 路线 | 触发 | 是否截图 / 是否调用模型 | 说明 |
|---|---|---|---|
| **fast 快捷指令** | 滚动、打开白名单程序、输入文字、按键、常用热键、等待 | **不截图、不调用模型** | 确定性参数校验后直接执行 |
| **vision（默认 cloud）** | 其它需要看屏幕的指令 | 截图一次 → 发给 Free-RPA 已配置的云端视觉模型 | 有确认面板、验收/重试、停止/接管；不持续传屏 |
| **vision（可选 local）** | 设置里切到「仅本地」 | 截图 → loopback VLM（Ollama / OpenAI 兼容） | 只允许 `127.0.0.1`/`localhost`/`::1`；无云端回退 |
| **语音输入** | UI 的麦克风按钮（录音开始/结束）或 CLI `--wav` | 麦克风 16k 单声道 WAV → ASR（默认云端 `qwen-audio-3.0-asr-flash`；可设 local） | 点击才开始录；转写文本再走 fast/vision 路由；用完即删音频 |

采用的设计（来自 Opensky 文章）：
1. **两级路由**：简单指令直接执行，只有需要认屏幕才截图调视觉模型。
2. **0..1000 归一化坐标**：模型输出相对坐标，由执行层映射到物理屏（本机 125% DPI 实测 1920×1080 物理 / 1536×864 Tk 逻辑）。
3. **按需截图**：每条视觉指令抓一张主屏图，不持续传屏。
4. **可控与可停**：视觉动作默认需确认（Enter 执行 / Esc 取消）；模型思考时鼠标移动 >12px 视为接管取消；全局急停 `Ctrl+Alt+Q`；迟到的响应丢弃。
5. **动作校验**：每批最多 8 个；坐标/动作/热键黑名单/应用白名单校验，非法计划整批拒绝。
6. **浮条不挡目标**：截图前、执行前自动隐藏浮条，完成后恢复。
7. **本地审计**：`%LOCALAPPDATA%\free-rpa\agent-data\audit.jsonl`，记录路线、计划（文本摘要/截断）、确认决定、执行结果、停止原因；不含截图 base64。

未做：Skydive 式持续视频/音频流、流式边录边识别（当前是按一下开始、再按一下结束的一段式录音）、多显示器、UIA 感知、拖拽/剪贴板；仍只支持 Windows 主屏。

---

## 2. 安装与启动

依赖：`.\src-python\.venv`（已装 Pillow、**pywebview 6.2.1** 及 pythonnet/clr_loader 等）、Free-RPA 后端 `src-python/rpa_backend`、Windows 自带 Edge WebView2 Runtime。旧 Tk 浮条仅作备用（`--legacy-ui`），Tkinter 为 Python 自带。

若换机器需补装（以下命令均在仓库根目录执行）：

```powershell
& .\src-python\.venv\Scripts\python.exe -m pip install -r .\desktop-agent\requirements.txt
```

```powershell
$py='.\src-python\.venv\Scripts\python.exe'

# 1) 初始配置（写入 %APPDATA%\free-rpa\desktop-agent.json；不存密钥；默认 model.route=cloud）
& $py .\desktop-agent\agent.py --write-config
& $py .\desktop-agent\agent.py --show-config

# 2) 启动常驻浮条（默认 WebView2 现代界面，也可双击 start-desktop-agent.cmd）
& $py .\desktop-agent\agent.py --ui
# 备用旧 Tk 浮条
& $py .\desktop-agent\agent.py --ui --legacy-ui

# 3) 一次性 CLI
& $py .\desktop-agent\agent.py "向下滚动 3 格" --dry-run
& $py .\desktop-agent\agent.py "打开计算器"
& $py .\desktop-agent\agent.py "看看屏幕上有什么" --dry-run
```

- 不加 `--auto-confirm` 时：视觉动作（以及 `auto_execute_fast=false` 时的快捷动作）会先展示待确认计划，确认后才执行。`--auto-confirm` 只用于测试/明确要自动执行时。
- `--dry-run` 只识别/校验并显示计划，不执行任何动作。
- `--json` 的 stdout 只输出一行结果 JSON，提示/日志走 stderr。

### 云端视觉（默认）

- 读取 **Free-RPA 现有的 AI 配置** `%APPDATA%\free-rpa\ai-config.json` 中的 `baseUrl` / `model` / `apiKey` / `timeoutSec`（本机现为 `deepseek-v4.1-flash-1214`）。API Key 留在该文件，desktop-agent 不另存、不打印。
- 可选覆盖（写在 `%APPDATA%\free-rpa\desktop-agent.json` 的 `model.cloud` 里）：
  - `ai_config_path`：另指一份 ai-config 文件；
  - `model_override`：覆盖模型名。
- 如果 ai-config 缺失/不完整，视觉指令会明确报错，并提示去 Free-RPA 设置里配置 AI 或切换到仅本地模型。
- 云端请求走 OpenAI 兼容 `/chat/completions`，`temperature=0`、`max_tokens=512`，示意图用 `image_url` data URL；拒绝 HTTP 重定向。错误信息只显示协议/主机/路径，不带 Key。
- 实测（合成图，不发真实屏幕）：返回 `{"say":"…","actions":[{"action":"click","x":500,"y":500,…}]}`，约 1064ms。

### 可选：仅本地 VLM

在浮条设置页点「仅本地」会写回 `model.route="local"` 并持久化（执行中不可切换）。配置示例：

```json
{"model":{"route":"local","provider":"openai_compatible","base_url":"http://127.0.0.1:1234/v1","model":"<本地模型名>","timeout_sec":90}}
```

- Ollama 默认 `provider=ollama, base_url=http://127.0.0.1:11434, model=qwen3-vl:2b-instruct`。
- 本地路线在发请求前强制 `ensure_local_endpoint()`：只允许 http(s) + 127.0.0.1/localhost/::1（localhost 会解析并验证所有地址都是 loopback）；拒绝公网域名、`0.0.0.0`、`localhost.evil.com`、`file://` 等 → `E_LOCAL_ONLY`。
- `_local_post` 禁用系统/环境代理与 HTTP 重定向，发请求前、响应后再校验最终 URL 是 loopback。**本地路线不会回退到云端。**
- 本机目前**没有安装**真实本地 VLM（Ollama/LM Studio 等也没装），所以本地路线用 127.0.0.1 mock 验证，不代表真实模型效果。

### 语音输入（麦克风；默认云端 ASR，可设 local）

`voice.enabled=true`、`voice.route="cloud"`（默认）。WebView2 浮条输入框右侧有**麦克风按钮**：点一下开始录音（16 kHz 单声道 WAV，最长 20 秒）→ 再点一下结束 → 转写文本当指令提交（fast 直接执行；视觉指令仍先弹确认）。录音中按钮发红光并显示「正在录音…」；录完显示「正在识别语音…」。

- **云端（默认）**：把这次 WAV（data URI）发到 Free-RPA 现有 AI 配置同源的 DashScope 端点 `/api/v1/services/aigc/multimodal-generation/generation`，模型 `qwen-audio-3.0-asr-flash`；Key 读同一份 `ai-config.json`，不另存/不打印。可覆盖 `voice.cloud.model` / `voice.cloud.endpoint` / `voice.cloud.ai_config_path`。
- **本地（可选）**：`voice.route="local"` 时用 `voice.base_url`（默认 `http://127.0.0.1:8000`）的 OpenAI 兼容 `/v1/audio/transcriptions`（whisper.cpp server 等），`voice.model` 默认 `whisper-1`；仍强制 loopback，非本机报 `E_LOCAL_ONLY`。
- **CLI**：`agent.py --wav <file.wav> [--dry-run]` 走同一 `transcribe_wav`（输出 🎤 云端语音识别 / 本地语音识别）；`--wav` 也支持普通文本——转写文本会继续走 fast/vision 路由。
- **隐私**：只有点击麦克风才会录音；录音临时存 `data_dir/voice/voice-*.wav`，识别结束立即删除；审计只记 voice_route/model/elapsed/text_len，不含音频/base64。云端语音默认会把这一次 WAV 发给已配置模型，不想外发请设 `voice.route="local"` 并配好本机 ASR。
- **实现**：Windows `winmm` MCI 默认输入设备录音，无额外 pip 依赖。MCI 设备别名是**线程局部**的，而 pywebview 的 JS API 每次调用线程不同 → `voice_input.MicRecorder` 用专用录音线程持有 open→record→stop→save 全流程。
- **局限**：一段式「点按开始/结束」，不是实时流式、无唤醒词/端点检测。

实测（2026-12-17 23:33）：Microsoft Huihui TTS 通过扬声器播「打开计算器」→ **真实麦克风**录 3 秒 → `qwen-audio-3.0-asr-flash` 返回「打开计算器。」→ fast 路由 → **真的打开了计算器窗口**（`voice_real_e2e.py` 17 项 PASS，`%LOCALAPPDATA%\free-rpa\agent-data\voice-real-20261217-233316`）。

### 内网模式（无公网）`network.mode="intranet"`

默认 `network.mode="internet"`（云端可用）。设置页点 **「内网模式（禁云端）」**（或配置 `network.mode="intranet"`，或环境变量 `DESKTOP_AGENT_NETWORK_MODE=intranet`）后：

- **云端视觉 / 云端语音一律拒绝**（`_cloud_target` / `_voice_cloud_target` 在发请求前抛 `LocalOnlyViolation`）；`set_route("cloud")` 也被拒。
- **允许本机 + 内网私有地址**（http/https）：`127.0.0.0/8`、`10.0.0.0/8`、`172.16.0.0/12`、`192.168.0.0/16`、`100.64.0.0/10`、`169.254.0.0/16`、`::1`、`fc00::/7`、`fe80::/10`；公网域名/IP、`0.0.0.0`、多播、`file://` 照样拒绝。`_local_post` 的请求前后校验也换用 `ensure_intranet_endpoint`，禁代理。
- 开启时自动把 `model.route` 与 `voice.route` 设为 `local` 并保存（避免仍停云端路线）；把 `model.base_url` / `voice.base_url` 指向内网 Ollama / vLLM / whisper.cpp 服务即可（例如 `http://10.0.0.5:11434` → Ollama；`http://10.0.0.5:8000` → ASR）。
- 互联网模式下 local 路线仍是旧的**只允许 loopback** 边界；只有内网模式放开私网地址。
- **全内网真实流程**：`node scripts/run-e2e-intranet-workflow.mjs` —— 本地 HTTP 服务绑定 `0.0.0.0`、用私网 `http://192.168.42.42:<port>` 访问，12 节点图（10 个执行）→ 写报告 → 回读校验 → 日志，**没有任何公网请求**，PASS（`%LOCALAPPDATA%\free-rpa\agent-data\intranet-workflow-20261217161733\evidence.json`）。纯内网环境请用这个版本，不要用需要 GitHub 的外网版。
- **边界**：本机未安装真实本地/内网 VLM 或 Whisper；私网连通性用本机私网 IP 上的 mock 服务验证（不是另一台物理内网主机，也不是真实模型效果）。不是全系统防火墙——它只约束 desktop-agent 的模型/语音通道（WorkflowEngine 的 http 组件如果是公网 URL 不拦）。内网若是非 RFC1918 的公网可路由网段，需要改 `config._INTRANET_NETS`。

---

## 3. 使用

### 3.1 快捷指令（不截图、不调用模型）

| 示例 | 动作 |
|---|---|
| `向下滚动` / `向下滚动 5 格` / `scroll up 2` / `向左滚动 4 次` | 鼠标滚轮（默认 3 格） |
| `打开计算器` / `open notepad` / `打开字符映射表` / `打开画图` / `打开资源管理器` | 白名单程序（calc/notepad/charmap/explorer/mspaint） |
| `输入文字：hello` / `type: abc` | 当前焦点窗口键入（最多 2000 字） |
| `按回车` / `按 Esc` / `press enter` | 单键 |
| `复制` / `粘贴` / `全选` / `保存` / `显示桌面` / `按 Ctrl+C` | 常用快捷键（有黑名单） |
| `等待 2 秒` / `wait 500ms` | 等待（100–5000ms） |
| `停止` / `stop` / `取消` | 不执行任何动作 |

快捷指令默认直接执行；要逐个确认可设 `"auto_execute_fast": false`。未知 App 不猜，会落视觉路线；`open` 永远只允许白名单。

### 3.2 视觉流程

- 示例：`点击测试窗口里的【点我】按钮`、`帮我看屏幕上的设置按钮并点它`、`当前屏幕中间是什么`。
- 流程：隐藏浮条 → 主屏截图 → 缩放/JPEG（max_edge=1280）→ 按 `model.route` 发云端或本地模型 → 解析 `{"say","actions"}` → 安全校验 → 默认弹确认卡片 → 执行 → 逐条显示结果。
- 动作：`click`（左/右/中键、1–3 连击）、`move`、`scroll`、`type`、`key`、`hotkey`、`open`（白名单）、`wait`、`ask`（只提问不执行）、`done`；每批最多 8 个。
- 提示语建议给出目标和所在应用/区域。看不清时模型会返回 `ask` 而不是猜坐标。

### 3.3 停止 / 接管

- 视觉批次默认需确认：Enter/「执行」批准，Esc/「取消」拒绝。
- 模型思考期间**移动鼠标超过 12px** → 视为用户接管，取消并丢弃迟到结果。
- 全局急停 **`Ctrl+Alt+Q`**（`GetAsyncKeyState` 轮询，不依赖窗口焦点）；浮条上也有「停止」按钮，Esc 可取消/停止。
- 执行过程中遇到停止 → 在动作之间/等待中尽快停；**已经发出的点击/按键无法撤回**。
- 确认界面只展示要做什么，预览 ≠ 已执行。

### 3.4 容错（参考影刀「通用指令」）

配置 `tolerance`（默认开启）：
- **点击前**：等目标附近画面稳定（最多 700ms，稳定判定 180ms，有界）。
- **点击后验收**：目标半径 150px 内像素变化，或前台窗口变化；1.5s 内变化即成功。
- **失败重试**：没变化则重试，最多 5 次（硬上限；期间可停止/接管）；5 次仍无变化 → `ok=false`、停止后续动作并报「未变化（已尝试 N 次）」。
- **打开应用**：轮询窗口出现最多 6s，找到才 `ok=true`（记录 hwnd/title/process），超时明确失败。
- **跳过验收**：模型对 `click` 可写 `"verify": false`（点击只是聚焦输入框等无画面变化时）。
- **局限**：这是像素/前台窗口启发式，不是 DOM/UIA 语义；有动画可能被当成功，变化在验证区外可能误判失败并重试。有副作用的按钮保持确认、慎用自动重试。
- 每动作结果记录 `attempts/verified/verify_effect`。

---

## 4. 隐私与安全

| 项目 | 云端路线（默认） | 本地路线 / 语音 |
|---|---|---|
| 端点 | 只使用 `ai-config.json` 里配置的 endpoint；拒绝重定向；错误信息不含 Key/请求体 | 互联网模式：`ensure_local_endpoint` 只允许 loopback；内网模式：`ensure_intranet_endpoint` 允许 loopback+私网；`_local_post` 禁代理、禁重定向，前后都验证最终 URL；无云端回退 |
| 数据外发 | **只在用户主动发送视觉指令时**上传这一次截图（以及指令文字）；**只有点击麦克风录音时**上传这一次 WAV 给云端 ASR（默认 qwen-audio-3.0-asr-flash）；无后台抓屏/录音、无持续流 | 截图 / WAV 只在本机 loopback 内 |
| 截图 | 默认只在内存：`screenshot.retain=false`；审计只记 `screenshot_sha256/bytes`、`screenshot_retained=false`；开启 retain 时只存本机 `data/screenshots/`，保留最近 N 张 | 同左 |
| 审计 | `audit.jsonl` 仅本机；`type` 文本做摘要/截断；模型原始输出不落审计 | 同左 |
| 动作权限 | 动作白名单、坐标 0..1000、最多 8 个、热键黑名单（win+r、win+l、win+x、alt+f4、ctrl+alt+delete、ctrl+shift+esc、win+s、win+q 等）、open 仅白名单；无任意 exe/shell | 同左 |
| 模型输出 | 未过校验整批拒绝（`E_PLAN_INVALID`），不执行 | 同左 |
| 确认/停止 | 视觉默认必须人工确认；停止按钮、Esc、Ctrl+Alt+Q、鼠标接管；迟到结果丢弃 | 同左 |
| 配置 | `%APPDATA%\free-rpa\desktop-agent.json` 无密钥；`local_only` 由 `model.route` 推导；`voice.route` 独立（默认 cloud）；`network.mode=intranet` 禁云端并只允许私网；`public_config` 给 api_key 打码 | 同左 |

**注意**：
- 默认云端路线下，**视觉指令的截图和指令文字会离开本机**去已配置的模型服务；默认语音也会把这次 WAV 发给云端 ASR。不想外发就视觉切到「仅本地」、语音设 `voice.route="local"`（需自备本地 ASR）。这条不同于第一版“强制不出本机”的说法，请以当前实现为准。
- 不想出公网/纯内网部署：设置页切「内网模式（禁云端）」，或设 `network.mode="intranet"`。这时云端视觉/语音在发请求前即被拒绝，只允许本机/内网私有地址（见上一节）。
- `audit.jsonl` 仍保留指令原文与动作（本机文件）；不要把密码等敏感信息写进指令。
- 点击/键入会真实操作系统。请先在测试窗口/非生产环境、保持确认模式下使用；有副作用的操作不要盲目自动重试。

---

## 5. 文件结构

```
desktop-agent/
  agent.py              核心编排 + CLI（两级路由、确认、停止/接管、审计、--ui）
  router.py             fast 快捷指令 → 动作（不调用模型）
  model_client.py       云端/本地视觉客户端 + 本地 ASR；ask_vision 按 route 分派
  voice_input.py        Windows MCI 麦克风录音（专用线程持有设备，16k 单声道 WAV）
  actions.py            动作 schema 校验、坐标映射、StopController、执行/验收重试
  config.py             配置默认值、cloud/local 路线、loopback/内网校验、network.mode、数据路径
  webui.py              WebView2 浮窗（pywebview）+ JS API + 窗口/状态机 + __dir__ 白名单
  web/index.html        UI（单文件 HTML/CSS/JS）
  ui.py                 旧 Tk 浮条（--legacy-ui 备用）
  requirements.txt      pillow、pywebview
  start-desktop-agent.cmd
  tests/
    test_desktop_agent.py   30 项单测（含内网模式 6 项：私网/公网判定、云端被拒、私网 IP 真请求、UI 切换）
    webui_smoke.py           WebView2 真页面 smoke（31 项 PASS，含真实麦克风+本地 mock ASR+内网模式往返）
    voice_real_e2e.py        真麦克风→云端 qwen-audio-3.0-asr-flash→打开计算器（17 项 PASS）
    ui_smoke.py              旧 Tk 浮条 smoke（上一版 PASS，未重跑）
    e2e_local.py             端到端（真实 Tk 点击/重试/确认/接管/热键/音频/拒绝云/审计）
    mock_local_vlm.py        127.0.0.1 mock VLM（OpenAI/Ollama 请求格式）/ mock ASR
    target_window.py         真实 Tk 目标窗口
```

数据目录 `%LOCALAPPDATA%\free-rpa\agent-data\`：`audit.jsonl`、`screenshots/`（仅 retain 时）、测试输出。配置 `%APPDATA%\free-rpa\desktop-agent.json`。

---

## 6. 测试与实测（2026-12-17 晚，含语音轮 + 内网模式）

```powershell
$py='.\src-python\.venv\Scripts\python.exe'
& $py .\desktop-agent\tests\test_desktop_agent.py   # 30 tests OK（含内网模式）
& $py .\desktop-agent\tests\webui_smoke.py          # 31 checks PASS（WebView2 真页面 + 麦克风 + 内网模式开关）
& $py .\desktop-agent\tests\voice_real_e2e.py       # 17 checks PASS（真麦克风 + 云端 ASR + 真计算器）
# 以下会移动鼠标/点真实 Tk 窗口，请勿在会议/正在使用电脑时跑：
& $py .\desktop-agent\tests\e2e_local.py
& $py .\desktop-agent\tests\ui_smoke.py             # 旧 Tk 备用界面
node scripts\run-selftest.mjs          # 721 通过 / 0 失败（含 E2E 18）
node scripts\run-flowtree-check.mjs    # 88 过 / 0 挂
node scripts\run-audit.mjs             # 127 组件，0 问题
node scripts\tauri-test.mjs            # Python 后端 67 tests OK（约 66s）
node scripts\run-e2e-real-workflow.mjs # 真 GitHub API → 报告 → 回读，PASS
node scripts\run-e2e-intranet-workflow.mjs # 全内网私网地址本地 HTTP → 报告，PASS
```

本轮结果：

- **语音输入真实端到端 17/17 PASS**（`tests/voice_real_e2e.py`，`%LOCALAPPDATA%\free-rpa\agent-data\voice-real-20261217-233316\voice-real-result.json`）：Microsoft Huihui TTS 播「打开计算器」→ **真实麦克风**录音 → `qwen-audio-3.0-asr-flash` 转写「打开计算器。」→ fast 路由 → **真的出现「计算器」窗口**；审计有 phase=voice 且无音频 base64。
- **WebView2 smoke 31/31 PASS**（`%LOCALAPPDATA%\free-rpa\agent-data\webui-smoke-20261218-001901\webui-smoke-result.json`）：原有语音/视觉/设置/fast 等 29 项继续过；新增设置页 **内网模式↔互联网模式** 点击往返（`network_mode`）2 项通过。
- **单元 30 项全过**：`IntranetModeTests` 6 项（私网/公网判定、加载保存、内网允许私网/拒绝公网、内网阻断云端视觉+语音、**私网 IP 真 HTTP 请求 ask_vision 成功**、UI `set_network_mode` 切 local + 禁 cloud）；另含 `test_cloud_voice_route_uses_dashscope_asr_and_never_leaks_key`。
- **组件体检（本轮）**：`run-selftest.mjs` **721 通过 / 0 失败**（含 E2E 18）；`run-flowtree-check.mjs` **88 过 / 0 挂**；`run-audit.mjs` **127 个组件、问题 0**；`tauri-test.mjs` **Python 后端 67 项全部通过**（65.97s，真实 charmap/Tk/UIA/浏览器等）。
- **真实 WorkflowEngine 流程 PASS**（`node scripts/run-e2e-real-workflow.mjs`，`%LOCALAPPDATA%\free-rpa\agent-data\real-workflow-20261217153735\evidence.json`）：实网 GitHub API 200×2 → 变量表达式 → 写 Markdown → 回读 → 条件校验 → 成功日志；10 个节点实际执行（12 节点图里另 2 个是未走的分支）；报告 `github-heat-report.md`（332 字符，OpenSky 4385★、Freefall 23993★，以运行结果为准）。
- **全内网版真实 WorkflowEngine 流程 PASS**（`node scripts/run-e2e-intranet-workflow.mjs`，`%LOCALAPPDATA%\free-rpa\agent-data\intranet-workflow-20261217161733\evidence.json`）：本地 HTTP 服务 bind `0.0.0.0`，通过**私网 `http://192.168.42.42:49909`** 访问 → 12 节点图（10 个执行）→ 写报告 → 回读 → 条件校验 → 日志；`serverRequests` 只有 2 个本地 URL，**无公网请求**；报告 254 字符。
- **真实启动**（白框修正后）：进程存活；`ready()` → 窗口 (485,748,950,268) active；截图 `%LOCALAPPDATA%\free-rpa\agent-data\webui-window-crop-voice.png` 为深色满铺圆角，输入框右侧已出现麦克风按钮，顶栏显示 **云端 · deepseek-v4.1-flash-1214**。
- **组件边界（不能夸大）**：127 组件体检与 721 自测里不少外部服务（邮件/数据库/浏览器/Office 等）用的是 mock/本地临时服务；`tauri-test` 的真实测试覆盖 charmap/Tk/UIA/本机浏览器等，但不是给每个外部系统接真实生产账号。本轮真机验证的是：真实麦克风、云端语音识别、云端视觉（合成图）、GitHub API、真实文件读写、真实计算器窗口、真实 Tk 点击。
- **之前的老问题**：`e2e_local.py` 上一版（20:04）41 项全绿，改为云端默认后前一轮 4 次重跑被用户鼠标/焦点干扰没拿到全绿（未算通过）；本轮未再重跑它。旧 Tk `ui_smoke.py` 上一版 PASS；未重跑。
- **注意**：视觉测试计划来自 mock/合成图或固定坐标，**不等于真实模型看真实屏幕的准确率**。本地路线本机仍未装真实 VLM/Whisper。

详细证据与失败记录：[内网模式实测](../docs/desktop-agent-内网模式实测-2026-12-18.md)、[语音输入与组件实测记录](../docs/desktop-agent-语音输入与组件实测-2026-12-17.md)、[云端视觉与 WebView2 修正记录](../docs/desktop-agent-云端视觉与WebView2界面修正-2026-12-17.md)。

---

## 7. 已知边界 / 下一步

1. **真实屏幕的云端视觉准确率**：只做了合成图探测 + mock 管道验证。请用真实小任务（如“看看屏幕中间是什么”“点击记事本里的保存按钮”）在确认模式下试，观察命中率、延迟、误点。
2. **修正版 E2E 待重跑**：桌面清闲时跑 `e2e_local.py`；若再失败，保留 TMP 输出以定位。
3. **语音**：已可用（麦克风→云端 qwen-audio-3.0-asr-flash；可设 local loopback）；仍是一段式点按，无实时流式/VAD/唤醒词、无设备选择。下一步可做流式 ASR 或本地 Whisper。
4. **持续视觉**：当前按需单张截图；可做动作前后重截图/多步闭环（仍然不持续传屏）。
5. **动作/环境覆盖**：主屏、Windows；无拖拽/剪贴板/多显示器/UIA；可把 UIA 树作为本地感知补充。
6. **集成**：仍是独立 desktop-agent（WebView2 浮窗 + CLI），未并入 Free-RPA 主窗口/安装包。
7. **误操作评估**：真实 Tk 按钮已验证确认/取消/接管等，但没有大规模盲测命中率/误点率；上线前应做。
8. **内网部署仍缺真实模型**：内网模式与私网连通性已用本机私网 IP 上的 mock 服务验证；本机没有真实本地 VLM/Whisper，也没有第二台内网主机。真正上线需在内网部署 Ollama/vLLM/whisper.cpp 并配置 `model.base_url`/`voice.base_url`；非 RFC1918 的公司网段需扩 `_INTRANET_NETS`。内网模式只约束 desktop-agent 的模型/语音通道，不是系统级断网防火墙。
