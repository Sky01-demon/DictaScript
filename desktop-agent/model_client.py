"""Vision / voice clients for the desktop agent.

Two explicit model routes (corrected after user feedback — a local model was
NOT a user requirement):
  * cloud (default): the existing Free-RPA OpenAI-compatible AI config in
    %APPDATA%\\free-rpa\\ai-config.json. The configured model accepts images.
    A screenshot is sent there only for a user-triggered vision instruction.
    The API key is read from that file locally and never logged.
  * local (optional): loopback-only VLM via `_local_post`, which validates
    loopback, disables proxies and refuses redirects.
  * local voice (WAV → loopback ASR) is unchanged.
"""
from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from config import (
    LocalOnlyViolation,
    ensure_intranet_endpoint,
    ensure_local_endpoint,
    ensure_model_endpoint,
    is_loopback_url,
    network_mode,
    normalize_voice_route,
)


class ModelUnavailable(RuntimeError):
    pass


class ModelResponseError(RuntimeError):
    pass


class VoiceUnavailable(RuntimeError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise LocalOnlyViolation(f"已拒绝本地端点返回的 HTTP 重定向（{code} → {newurl}）；数据不能离开本机。")


def _opener() -> urllib.request.OpenerDirector:
    # ProxyHandler({}) disables env/system proxies for this opener; NoRedirect prevents bounce to the internet.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _local_post(url: str, data: bytes, headers: dict[str, str], timeout: float, *,
                label: str = "本地模型", allow_intranet: bool = False) -> tuple[int, bytes, str]:
    """POST to a loopback URL (or an intranet/private URL in intranet mode), without proxy/redirects."""
    guard = ensure_intranet_endpoint if allow_intranet else ensure_local_endpoint
    guard(url, label=label)
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with _opener().open(req, timeout=max(1.0, float(timeout or 30))) as resp:
            final_url = resp.geturl()
            guard(final_url, label=label)  # defense in depth
            return resp.status, resp.read(), final_url
    except LocalOnlyViolation:
        raise
    except urllib.error.HTTPError as exc:
        body = exc.read()[:600] if hasattr(exc, "read") else b""
        text = body.decode("utf-8", "replace").replace("\n", " ")[:300]
        raise ModelUnavailable(f"本地模型返回 HTTP {exc.code}（{label}）：{text or '无响应体'}") from exc
    except urllib.error.URLError as exc:
        reason = str(getattr(exc, "reason", exc))
        raise ModelUnavailable(
            f"无法连接{label}（{url}）：{reason[:180]}。本助手不会回退到云端模型；请确认本地模型服务已在本机启动。"
        ) from exc
    except TimeoutError as exc:
        raise ModelUnavailable(f"{label}请求超时（{timeout}s）：{url}") from exc
    except Exception as exc:  # noqa: BLE001
        raise ModelUnavailable(f"{label}请求失败：{type(exc).__name__}: {str(exc)[:160]}") from exc


def _post_cloud(url: str, data: bytes, headers: dict[str, str], timeout: float, *, label: str = "云端视觉模型") -> tuple[int, bytes, str]:
    """POST to the configured cloud AI endpoint (https/http). Never logs headers or API key."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ModelUnavailable(f"{label}地址不合法：{url}")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        # Use normal system networking for the user's configured cloud provider; refuse redirects.
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=max(5.0, float(timeout or 90))) as resp:
            return resp.status, resp.read(), resp.geturl()
    except LocalOnlyViolation:
        raise
    except urllib.error.HTTPError as exc:
        body = exc.read()[:600] if hasattr(exc, "read") else b""
        text = body.decode("utf-8", "replace").replace("\n", " ")[:300]
        hint = "（请检查 Free-RPA 的云端 AI 配置/Key/模型名）" if exc.code in (401, 403, 404) else ""
        raise ModelUnavailable(f"{label} HTTP {exc.code}{hint}：{text or '无响应体'}") from exc
    except urllib.error.URLError as exc:
        reason = str(getattr(exc, "reason", exc))
        raise ModelUnavailable(f"无法连接{label}（{parsed.scheme}://{parsed.hostname}{parsed.path}）：{reason[:180]}") from exc
    except TimeoutError as exc:
        raise ModelUnavailable(f"{label}请求超时（{timeout}s）") from exc
    except Exception as exc:  # noqa: BLE001
        raise ModelUnavailable(f"{label}请求失败：{type(exc).__name__}: {str(exc)[:160]}") from exc


def _cloud_target(cfg: dict[str, Any]) -> tuple[str, str, str, float, str]:
    """Read the existing Free-RPA AI config (never exposing the key).

    Returns (chat_completions_url, model, api_key, timeout_sec, ai_config_path).
    """
    import config as _config
    if network_mode(cfg) == "intranet":
        raise LocalOnlyViolation(
            "已开启内网模式：不会调用云端视觉模型。请把 model.route 设为 local 并使用本机/内网模型地址。"
        )
    model_cfg = cfg.get("model") or {}
    cloud = model_cfg.get("cloud") or {}
    path = cloud.get("ai_config_path") or os.environ.get("FREE_RPA_AI_CONFIG") or str(_config.APP_DIR / "ai-config.json")
    p = Path(path).expanduser()
    if not p.is_file():
        raise ModelUnavailable(f"未找到 Free-RPA 云端 AI 配置：{p}。请在 Free-RPA 设置里配置 AI，或把 model.route 设为 local 使用本机视觉模型。")
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise ModelUnavailable(f"云端 AI 配置解析失败（{p.name}）：{type(exc).__name__}") from exc
    base = str(data.get("baseUrl") or data.get("base_url") or "").strip().rstrip("/")
    key = str(data.get("apiKey") or data.get("api_key") or "").strip()
    model = str(cloud.get("model_override") or data.get("model") or "").strip()
    if not base or not key or not model:
        raise ModelUnavailable("云端 AI 配置不完整（需要 baseUrl、model、apiKey）；请在 Free-RPA 设置里补全，或切换到仅本地模型。")
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ModelUnavailable("云端 AI 配置的 baseUrl 不合法。")
    if base.endswith("/chat/completions"):
        url = base
    elif base.endswith("/v1"):
        url = base + "/chat/completions"
    else:
        url = base + "/v1/chat/completions"
    timeout = float(data.get("timeoutSec") or model_cfg.get("timeout_sec") or 90)
    return url, model, key, timeout, str(p)


# ---------------------------------------------------------------------------
# Vision
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = """你是运行在用户 Windows 电脑上的桌面操作助手。你会收到一句用户指令和一张当前屏幕截图；只输出一个 JSON 对象，不要 Markdown、不要代码块、不要额外解释。

坐标：使用 0..1000 归一化坐标，左上角 [0,0]，右下角 [1000,1000]；点击位置取目标中心。截图尺寸不是坐标范围。

可用动作（按顺序执行，最多 {max_actions} 个）：
- {{"action":"press","target":编号}}   点击 UIA 控件摘要里的 #编号 控件（最优先；不移动鼠标，执行前服务端复核该元素仍存在）
- {{"action":"settext","target":编号,"text":"要写入的完整文字"}}   向 #编号 输入控件写入（优先于 type；文本参数原样保留，不读密码值）
- {{"action":"click","x":0-1000,"y":0-1000,"button":"left"|"right","clicks":1|2,"verify":可选true/false}}
- {{"action":"scroll","direction":"down"|"up"|"left"|"right","amount":1-10,"x":可选,"y":可选}}
- {{"action":"type","text":"要输入的文字"}}
- {{"action":"key","keys":"enter|esc|tab|backspace|delete|space|up|down|left|right|home|end|pageup|pagedown"}}
- {{"action":"hotkey","keys":"ctrl+c 等常用组合（ctrl/alt/shift/win + 键；禁止 win+r、alt+f4 等）"}}
- {{"action":"open","app":"calc"|"notepad"|"charmap"|"explorer"|"mspaint"}}
- {{"action":"open_url","url":"https://..."}}   用户明确要求打开某个网站时用默认浏览器打开（仅 http/https）
- {{"action":"wait","ms":100-5000}}
- {{"action":"ask","text":"看不清/需要用户澄清时的问题（不执行任何操作）"}}
- {{"action":"done"}}

规则：
1. 只做用户要求的事；看不见/找不到目标时不要猜坐标，用 ask 说明原因。
2. 简单动作（滚动、打开白名单程序、输入、按键）可以用一个动作表达；不要做用户没要求的事。
3. 删除、格式化、支付、发送消息、关闭/锁定系统等高风险操作：**不要直接拒绝，也不要用 ask 代替操作计划**。请在 actions 里给出具体可执行的动作（例如先 settext 填入输入框，再按 enter 或 press「发送」按钮）；本机安全门会自动弹出确认框，只有用户明确点击「执行」后才会真正执行，用户拒绝则不会执行。只有看不清目标、信息不足或找不到目标时才用 ask 提问，并说明需要补充什么。
4. 输出格式：{{"say":"给用户的简短中文说明","actions":[...]}}；没有可执行动作时 actions 为空数组。
5. 点击默认由本机自动验收：点击后等待目标附近画面变化或前台窗口变化（最多约 1.5 秒）；没有变化会最多重试 5 次再报失败。若这次点击本来就不应立刻改变界面（例如只是聚焦输入框/选中文字），请在该动作里写 `"verify":false`。
6. 如果附带了「UIA 控件摘要」，target 只能引用摘要里真实存在的编号；能匹配时优先用 press/settext（比坐标更稳），摘要里没有合适控件才用坐标 click。禁止编造编号；绝不能猜密码框的值。
当前屏幕尺寸：{width}x{height}。"""


@dataclass
class VisionResponse:
    raw_text: str
    endpoint: str
    provider: str
    model: str
    elapsed_ms: int
    image_bytes: int
    image_sha256: str
    screenshot_width: int
    screenshot_height: int
    prompt_chars: int = 0
    route: str = "local"
    extra: dict[str, Any] = field(default_factory=dict)


def _vision_url(cfg: dict[str, Any]) -> tuple[str, str, str]:
    model_cfg = cfg.get("model") or {}
    provider = str(model_cfg.get("provider") or "ollama").strip().lower()
    base = ensure_model_endpoint(cfg, str(model_cfg.get("base_url") or ""), label="本地视觉模型")
    if provider == "ollama":
        url = base if base.endswith("/api/chat") else base + "/api/chat"
    elif provider in ("openai", "openai_compatible", "openai-compatible", "lmstudio", "llama.cpp", "llamacpp"):
        if base.endswith("/chat/completions"):
            url = base
        elif base.endswith("/v1"):
            url = base + "/chat/completions"
        else:
            url = base + "/v1/chat/completions"
    else:
        raise ModelUnavailable(f"不支持的本地模型 provider：{provider!r}（可用 ollama / openai_compatible）")
    return url, provider, str(model_cfg.get("model") or "")


def ask_vision(cfg: dict[str, Any], instruction: str, jpeg_bytes: bytes, width: int, height: int,
               uia_text: str = "", history_text: str = "") -> VisionResponse:
    """Send screenshot + instruction to the explicitly selected route (cloud default / local optional)."""
    model_cfg = cfg.get("model") or {}
    route = str(model_cfg.get("route") or "cloud").strip().lower()
    api_key = ""
    cloud_cfg_path = ""
    timeout = float(model_cfg.get("timeout_sec") or 90)
    if route == "local":
        url, provider, model = _vision_url(cfg)
        api_key = str(model_cfg.get("api_key") or "")
        if not model:
            raise ModelUnavailable("未配置本地视觉模型名称（model.model），例如 qwen3-vl:2b-instruct")
    else:
        route = "cloud"
        url, model, api_key, timeout, cloud_cfg_path = _cloud_target(cfg)
        provider = "openai_compatible"
        if not model:
            raise ModelUnavailable("云端 AI 配置缺少模型名称")
    b64 = base64.b64encode(jpeg_bytes).decode("ascii")
    data_url = "data:image/jpeg;base64," + b64
    max_actions = int(cfg.get("max_actions_per_batch") or 8)
    system_prompt = SYSTEM_PROMPT.format(max_actions=max_actions, width=width, height=height)
    history_block = ""
    if history_text:
        history_block = (
            "最近几轮对话（仅用于理解用户的承接指令，如『确认/继续/发给他』；"
            "不要重复已完成的操作）：\n" + str(history_text) + "\n\n"
        )
    if uia_text:
        user_text = (
            history_block + f"用户指令：{instruction}\n\n"
            f"当前前台窗口的 UIA 控件摘要（编号可引用；密码框不提供值）：\n{uia_text}\n\n"
            "优先用 press/settext 引用摘要编号；找不到合适控件才用坐标 click。请只输出 JSON。"
        )
    else:
        user_text = f"{history_block}用户指令：{instruction}\n请只输出 JSON。"
    prompt_chars = len(system_prompt) + len(user_text)
    if route == "local" and provider == "ollama":
        payload = {
            "model": model,
            "stream": False,
            "options": {"temperature": 0},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_text, "images": [b64]},
            ],
        }
    else:
        payload = {
            "model": model,
            "temperature": 0,
            "stream": False,
            # Reasoning-capable cloud models may spend most of the budget on
            # reasoning_content before the final JSON; 512 repeatedly yielded
            # E_MODEL_RESPONSE (no final action).  2048 lets the actual plan fit.
            "max_tokens": 2048,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": [
                    {"type": "text", "text": user_text},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ]},
            ],
        }
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key  # never logged; cloud key comes from ai-config.json

    t0 = time.time()
    payload_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    label = "云端视觉模型" if route == "cloud" else "本地视觉模型"
    if route == "cloud":
        status, body, final_url = _post_cloud(url, payload_bytes, headers, timeout, label=label)
    else:
        status, body, final_url = _local_post(url, payload_bytes, headers, timeout, label=label,
                                              allow_intranet=(network_mode(cfg) == "intranet"))
    elapsed_ms = int((time.time() - t0) * 1000)
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except Exception as exc:
        raise ModelResponseError(f"{label}返回不是 JSON（HTTP {status}）") from exc
    raw_text = ""
    if provider == "ollama":
        msg = data.get("message") or {}
        raw_text = msg.get("content") or ""
    else:
        choices = data.get("choices") or []
        if choices:
            msg = (choices[0] or {}).get("message") or {}
            content = msg.get("content")
            if isinstance(content, list):
                raw_text = "".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
            else:
                raw_text = str(content or "")
    raw_text = str(raw_text or "").strip()
    if not raw_text:
        # Some reasoning models may spend the whole max_tokens budget on reasoning_content.
        try:
            choices = data.get("choices") or []
            if choices and route == "cloud":
                msg = (choices[0] or {}).get("message") or {}
                rc = str(msg.get("reasoning_content") or "").strip()
                if rc:
                    raise ModelResponseError("云端模型没有输出最终 JSON（仅返回 reasoning/被截断）；请重试或换视觉模型。")
        except ModelResponseError:
            raise
        raise ModelResponseError(f"{label}返回为空（没有 choices/message.content）")
    return VisionResponse(
        raw_text=raw_text, endpoint=final_url, provider=provider, model=model,
        elapsed_ms=elapsed_ms, image_bytes=len(jpeg_bytes),
        image_sha256=hashlib.sha256(jpeg_bytes).hexdigest(),
        screenshot_width=width, screenshot_height=height, prompt_chars=prompt_chars,
        route=route,
        extra={"ai_config": cloud_cfg_path} if cloud_cfg_path else {},
    )


# ---------------------------------------------------------------------------
# Long-task planner (text-only; same configured cloud/local chat model)
# ---------------------------------------------------------------------------
TASK_PLANNER_PROMPT = """你是 Windows 桌面自动化任务拆解器。把用户的高层目标拆成少量、按顺序执行的短步骤；不要写代码、不要假装已经做过。
只输出一个 JSON 对象：{{"steps":[{{"title":"一句可执行的中文子目标","success":"可观察的完成标志"}}]}}
最多 {{max_steps}} 步；每步聚焦一个可验证的小结果，后续步骤可以依赖前步的结果。只给计划，不输出坐标、动作或 Markdown。"""


def _extract_json_object(raw: str) -> dict[str, Any]:
    s = str(raw or "").strip()
    if s.startswith("```"):
        lines = s.splitlines()
        if lines and lines[0].lstrip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        s = "\n".join(lines).strip()
    try:
        obj = json.loads(s)
    except Exception:
        i, j = s.find("{"), s.rfind("}")
        if i < 0 or j <= i:
            raise ModelResponseError("模型没有返回合法的任务 JSON")
        try:
            obj = json.loads(s[i:j + 1])
        except Exception as exc:
            raise ModelResponseError(f"任务 JSON 解析失败：{exc}") from exc
    if not isinstance(obj, dict):
        raise ModelResponseError("任务计划不是 JSON 对象")
    return obj


def ask_text_json(cfg: dict[str, Any], system_prompt: str, user_prompt: str, *,
                  max_tokens: int = 1200) -> str:
    """Ask the configured chat model (same route/key as vision) for a JSON reply."""
    model_cfg = cfg.get("model") or {}
    route = str(model_cfg.get("route") or "cloud").strip().lower()
    api_key = ""
    timeout = float(model_cfg.get("timeout_sec") or 90)
    if route == "local":
        url, provider, model = _vision_url(cfg)
        api_key = str(model_cfg.get("api_key") or "")
        if not model:
            raise ModelUnavailable("未配置本地模型名称（model.model）")
    else:
        route = "cloud"
        url, model, api_key, timeout, _path = _cloud_target(cfg)
        provider = "openai_compatible"
        if not model:
            raise ModelUnavailable("云端 AI 配置缺少模型名称")
    if provider == "ollama":
        payload = {
            "model": model, "stream": False, "options": {"temperature": 0},
            "messages": [{"role": "system", "content": system_prompt},
                         {"role": "user", "content": user_prompt}],
        }
    else:
        payload = {
            "model": model, "temperature": 0, "stream": False,
            "max_tokens": int(max_tokens),
            "messages": [{"role": "system", "content": system_prompt},
                         {"role": "user", "content": user_prompt}],
        }
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    label = "云端文本模型" if route == "cloud" else "本地文本模型"
    if route == "cloud":
        status, body, _final = _post_cloud(url, data, headers, timeout, label=label)
    else:
        status, body, _final = _local_post(url, data, headers, timeout, label=label,
                                           allow_intranet=(network_mode(cfg) == "intranet"))
    try:
        obj = json.loads(body.decode("utf-8", "replace"))
    except Exception as exc:
        raise ModelResponseError(f"{label}返回不是 JSON（HTTP {status}）") from exc
    if provider == "ollama":
        raw = str((obj.get("message") or {}).get("content") or "").strip()
    else:
        choices = obj.get("choices") or []
        msg = (choices[0] or {}).get("message") if choices else {}
        content = (msg or {}).get("content")
        if isinstance(content, list):
            raw = "".join(str(p.get("text", "")) for p in content if isinstance(p, dict)).strip()
        else:
            raw = str(content or "").strip()
    if not raw:
        raise ModelResponseError(f"{label}没有输出最终 JSON")
    return raw


def plan_task_steps(cfg: dict[str, Any], goal: str, max_steps: int = 12) -> dict[str, Any]:
    """Decompose a high-level goal into a small ordered, verifiable step list."""
    raw = ask_text_json(cfg, TASK_PLANNER_PROMPT.format(max_steps=max_steps),
                        f"用户目标：{goal}\n请只输出现成的步骤计划 JSON。",
                        max_tokens=1400)
    obj = _extract_json_object(raw)
    raw_steps = obj.get("steps")
    if not isinstance(raw_steps, list):
        raw_steps = obj.get("tasks") if isinstance(obj.get("tasks"), list) else []
    steps: list[dict[str, str]] = []
    for it in raw_steps:
        if isinstance(it, str):
            title, success = it.strip(), ""
        elif isinstance(it, dict):
            title = str(it.get("title") or it.get("step") or it.get("goal") or it.get("name") or "").strip()
            success = str(it.get("success") or it.get("done_when") or it.get("expected") or "").strip()
        else:
            continue
        if not title or len(steps) >= int(max_steps):
            continue
        steps.append({"title": title[:160], "success": success[:240]})
    if not steps:
        raise ModelResponseError("模型没有给出可执行的子步骤")
    return {"goal": str(obj.get("goal") or goal)[:500], "steps": steps}


# ---------------------------------------------------------------------------
# Voice (WAV file → cloud DashScope ASR, or loopback OpenAI-compatible ASR)
# ---------------------------------------------------------------------------
def _multipart(fields: dict[str, str], file_field: str, filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = "----FreeRpaAgentBoundary" + uuid.uuid4().hex
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))
    ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    header = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{filename}\"\r\n"
        f"Content-Type: {ctype}\r\n\r\n"
    ).encode("utf-8")
    parts.append(header + content + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


_DASHSCOPE_NATIVE_PATH = "/api/v1/services/aigc/multimodal-generation/generation"
_DASHSCOPE_HOSTS = {"dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com"}


def _voice_cloud_target(cfg: dict[str, Any]) -> tuple[str, str, str, float, str, str]:
    """Resolve the explicitly selected cloud ASR target without guessing a wrong API.

    Returns ``(url, model, api_key, timeout_sec, ai_config_path, protocol)``.
    ``protocol`` is:
      * ``dashscope_native`` — explicit voice.cloud.endpoint, or a DashScope
        official baseUrl (whose compatible-mode origin shares the native
        multimodal-generation endpoint used by qwen-audio-3.0-asr-flash);
      * ``openai_audio`` — any other gateway's baseUrl is treated as an
        OpenAI-compatible service and posted to ``/audio/transcriptions``.
        Never concatenate the DashScope native path onto a non-DashScope host
        (a local gateway returned HTTP 404 for that invented path).
    """
    import config as _config
    if network_mode(cfg) == "intranet":
        raise LocalOnlyViolation(
            "已开启内网模式：不会调用云端语音识别。请把语音识别切到本机离线 SAPI（voice.route=sapi）或本机 OpenAI 兼容 ASR（voice.route=local）。"
        )

    voice = cfg.get("voice") or {}
    cloud = voice.get("cloud") or {}
    model_cfg = cfg.get("model") or {}
    path = (
        cloud.get("ai_config_path")
        or (model_cfg.get("cloud") or {}).get("ai_config_path")
        or os.environ.get("FREE_RPA_AI_CONFIG")
        or str(_config.APP_DIR / "ai-config.json")
    )
    p = Path(path).expanduser()
    if not p.is_file():
        raise VoiceUnavailable(
            f"未找到 Free-RPA 云端 AI 配置：{p}。请先在 Free-RPA 设置里配置 AI，或把语音识别切到本机离线 SAPI（voice.route=sapi）。"
        )
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception as exc:  # noqa: BLE001
        raise VoiceUnavailable(f"云端 AI 配置解析失败（{p.name}）：{type(exc).__name__}") from exc
    base = str(data.get("baseUrl") or data.get("base_url") or "").strip().rstrip("/")
    key = str(data.get("apiKey") or data.get("api_key") or "").strip()
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise VoiceUnavailable("云端 AI 配置的 baseUrl 不合法。")
    model = str(cloud.get("model") or "qwen-audio-3.0-asr-flash").strip()
    if not key:
        raise VoiceUnavailable("云端 AI 配置缺少 apiKey，无法调用云端语音识别。")
    timeout = float(voice.get("timeout_sec") or data.get("timeoutSec") or 120)
    explicit = str(cloud.get("endpoint") or "").strip()
    if explicit:
        ep = urllib.parse.urlparse(explicit)
        if ep.scheme not in ("http", "https") or not ep.hostname:
            raise VoiceUnavailable("配置的 voice.cloud.endpoint 不合法。")
        return explicit, model, key, timeout, str(p), "dashscope_native"
    host = (parsed.hostname or "").strip().lower()
    if host in _DASHSCOPE_HOSTS or host.endswith(".dashscope.aliyuncs.com"):
        endpoint = f"{parsed.scheme}://{parsed.netloc}{_DASHSCOPE_NATIVE_PATH}"
        return endpoint, model, key, timeout, str(p), "dashscope_native"
    # Non-DashScope baseUrl (e.g. a local Magpie/OpenAI-compatible gateway):
    # post multipart audio to its OpenAI-compatible transcriptions route.
    b = base
    if b.endswith("/chat/completions"):
        b = b[:-len("/chat/completions")]
    if b.endswith("/v1"):
        endpoint = b + "/audio/transcriptions"
    else:
        endpoint = b + "/v1/audio/transcriptions"
    return endpoint, model, key, timeout, str(p), "openai_audio"


def _transcribe_wav_cloud(cfg: dict[str, Any], p: Path, content: bytes) -> dict[str, Any]:
    url, model, key, timeout, cfg_path, protocol = _voice_cloud_target(cfg)
    audio_format = p.suffix.lower().lstrip(".") or "wav"
    if protocol == "dashscope_native":
        mime = mimetypes.guess_type(p.name)[0] or f"audio/{audio_format}"
        data_uri = f"data:{mime};base64," + base64.b64encode(content).decode("ascii")
        parameters: dict[str, Any] = {"format": audio_format}
        if audio_format == "wav":
            try:
                with wave.open(str(p), "rb") as w:
                    sr = int(w.getframerate() or 0)
                if sr:
                    parameters["sample_rate"] = sr
            except Exception:
                pass
        payload = {
            "model": model,
            "input": {"messages": [{"role": "user", "content": [
                {"type": "input_audio", "input_audio": {"data": data_uri}},
            ]}]},
            "parameters": parameters,
        }
        headers = {"Content-Type": "application/json", "Accept": "application/json",
                   "Authorization": "Bearer " + key}  # never logged
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    else:
        # OpenAI-compatible gateways take multipart/form-data at /audio/transcriptions.
        body, ctype = _multipart({"model": model, "response_format": "json"}, "file", p.name, content)
        headers = {"Content-Type": ctype, "Accept": "application/json",
                   "Authorization": "Bearer " + key}  # never logged
    t0 = time.time()
    try:
        status, resp, final_url = _post_cloud(url, body, headers, timeout, label="云端语音识别")
    except ModelUnavailable as exc:
        raise VoiceUnavailable(str(exc)[:500]) from exc
    elapsed_ms = int((time.time() - t0) * 1000)
    try:
        data = json.loads(resp.decode("utf-8", "replace"))
    except Exception as exc:  # noqa: BLE001
        raise VoiceUnavailable(f"云端语音识别返回不是 JSON（HTTP {status}）") from exc
    text = str(data.get("text") or (data.get("output") or {}).get("text") or "").strip()
    if not text:
        err = str(data.get("message") or data.get("code") or "")[:200]
        raise VoiceUnavailable(f"云端语音识别没有返回文字{('：' + err) if err else '，请重试或改用文字指令。'}")
    usage = data.get("usage") or {}
    return {"text": text, "route": "cloud", "endpoint": final_url, "model": model,
            "elapsed_ms": elapsed_ms, "bytes": len(content),
            "duration": usage.get("duration") or usage.get("audio_duration") or None,
            "ai_config": cfg_path, "protocol": protocol}


def transcribe_wav(cfg: dict[str, Any], wav_path: str | os.PathLike) -> dict[str, Any]:
    """Transcribe a local WAV via the selected voice route.

    Default: ``sensevoice`` (local high-accuracy AI model, zero network/key/quota).
    ``sapi`` remains an explicit offline fallback; ``cloud`` and ``local``
    remain available and never silently fall back to each other or to cloud.
    """
    voice = cfg.get("voice") or {}
    if not voice.get("enabled"):
        raise VoiceUnavailable("语音输入未启用（voice.enabled=false）。")
    p = Path(wav_path).expanduser()
    if not p.is_file():
        raise VoiceUnavailable(f"语音文件不存在：{p}")
    content = p.read_bytes()
    if len(content) > 40 * 1024 * 1024:
        raise VoiceUnavailable("语音文件过大（>40MB），已拒绝。")
    voice_route = normalize_voice_route(voice.get("route"), "sensevoice")
    if voice_route == "sensevoice":
        try:
            from sensevoice_asr import SenseVoiceAsrError, transcribe_wav_sensevoice
            return transcribe_wav_sensevoice(str(p), cfg=cfg)
        except VoiceUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001
            raise VoiceUnavailable(f"本机高精度语音识别不可用：{str(exc)[:400]}") from exc
    if voice_route == "sapi":
        try:
            from sapi_asr import SapiAsrError, transcribe_wav_sapi
            timeout = max(5.0, min(120.0, float(voice.get("sapi_timeout_sec") or 30)))
            return transcribe_wav_sapi(str(p), timeout_sec=timeout)
        except VoiceUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001
            raise VoiceUnavailable(f"本机离线语音识别不可用：{str(exc)[:400]}") from exc
    if voice_route == "cloud":
        return _transcribe_wav_cloud(cfg, p, content)
    base = ensure_model_endpoint(cfg, str(voice.get("base_url") or ""), label="本地语音识别")
    if base.endswith("/audio/transcriptions"):
        url = base
    elif base.endswith("/v1"):
        url = base + "/audio/transcriptions"
    else:
        url = base + "/v1/audio/transcriptions"
    body, ctype = _multipart({"model": str(voice.get("model") or "whisper-1"), "response_format": "json"}, "file", p.name, content)
    headers = {"Content-Type": ctype, "Accept": "application/json"}
    t0 = time.time()
    status, resp, final_url = _local_post(url, body, headers, float(voice.get("timeout_sec") or 120), label="本地语音识别",
                                          allow_intranet=(network_mode(cfg) == "intranet"))
    elapsed_ms = int((time.time() - t0) * 1000)
    try:
        data = json.loads(resp.decode("utf-8", "replace"))
    except Exception as exc:
        raise VoiceUnavailable(f"本地语音识别返回不是 JSON（HTTP {status}）") from exc
    text = str(data.get("text") or "").strip()
    if not text:
        raise VoiceUnavailable("本地语音识别返回为空，请重试或改用文字指令。")
    return {"text": text, "route": "local", "endpoint": final_url, "elapsed_ms": elapsed_ms, "bytes": len(content)}
