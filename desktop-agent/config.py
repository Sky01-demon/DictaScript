"""Configuration for the DictaScript desktop agent.

Corrected 2026-12-17 after user feedback: the earlier build wrongly forced a
local model because "数据不能上云" was about ERP audit data. Now:
  * `model.route = "cloud"` (default): use the existing DictaScript OpenAI-compatible
    AI config (`%APPDATA%\\free-rpa\\ai-config.json`). The configured model
    `deepseek-v4.1-flash-1214` accepts image inputs. The current screenshot is
    sent to that configured model ONLY when the user sends a vision instruction;
    no background capture/upload; screenshots are not persisted by default;
    audit logs never contain image base64. The API key stays in ai-config.json
    and is never logged.
  * `model.route = "local"`: optional loopback-only local VLM route
    (127.0.0.1 / localhost / ::1) for users who explicitly want a local model.
  * Voice remains loopback-only; opening applications is an allowlist.
"""
from __future__ import annotations

import ipaddress
import json
import os
import socket
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

APP_DIR = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "free-rpa"
DEFAULT_CONFIG_PATH = Path(os.environ.get("DESKTOP_AGENT_CONFIG", str(APP_DIR / "desktop-agent.json")))
DEFAULT_DATA_DIR = Path(os.environ.get("DESKTOP_AGENT_DATA") or (Path.home() / "rpa-agent-data"))

DEFAULTS: dict[str, Any] = {
    # v3: voice defaults to the local SenseVoice small ASR model (much more
    # accurate than the legacy Windows SAPI recognizer, which remains available
    # as an explicit fallback).  Old implicit cloud/sapi defaults migrate once;
    # cloud/local choices saved by the r13 UI (v2 cloud) are preserved.
    "voice_route_version": 3,
    # Derived from model.route (local route => true); kept for backwards compatibility.
    "local_only": False,
    # internet: normal behaviour (cloud endpoints allowed when route=cloud).
    # intranet: 只允许本机/内网地址；云端视觉/语音调用一律拒绝；模型/语音只能走 local 路线。
    "network": {"mode": "internet"},
    "model": {
    "route": "cloud",                      # cloud (existing DictaScript AI config) | local (loopback VLM)
        "provider": "ollama",                 # ollama | openai_compatible (LM Studio / llama.cpp / vLLM 等)
        "base_url": "http://127.0.0.1:11434", # loopback only; non-local is rejected before any request
        "model": "qwen3-vl:2b-instruct",      # reference default from Opensky local benchmark
        "timeout_sec": 90,
        "api_key": "",                         # local endpoints normally need no key; never sent to non-local
        "cloud": {
            "ai_config_path": "",              # blank => %APPDATA%\free-rpa\ai-config.json
            "model_override": "",              # blank => model from ai-config.json
        },
    },
    "voice": {
        "enabled": True,                       # 麦克风按钮可用；不用就不会录音/联网
        "route": "sensevoice",                 # sensevoice = 本机 AI 高精度（SenseVoice，默认）| sapi = Windows 离线兜底 | cloud | local
        "auto_stop": True,                     # 说完静止约 silence_ms 自动结束并识别
        "review_before_send": False,            # 可选：转写先给用户修改，不直接当指令执行
        "silence_ms": 500,                     # 说完后的结束静音阈值（毫秒）r21: 0.65→0.50s；>=450 防句中停顿被切成两条指令
        "min_speech_ms": 250,                  # 有效语音至少这么久，过滤咳嗽/敲击声
        "no_speech_timeout_s": 10.0,           # 一直没说话则自动取消
        "continuous_idle_timeout_s": 0,        # 0 = 不因空闲退出；>0 只进入待机，仍保留持续对话模式
        "sensevoice_threads": 4,               # SenseVoice CPU 线程数
        "sensevoice_model_dir": "",             # 留空使用随包 models/sensevoice（开发可用 FREE_RPA_SENSEVOICE_DIR）
        "sensevoice_use_itn": True,             # r23: ITN normalises "f d e" -> "FDE"
        "input_device": "",                     # "" auto (WASAPI native-rate); or device index / name substring
        "cloud": {
            "model": "qwen-audio-3.0-asr-flash",
            "endpoint": "",                    # blank => DashScope 官方 baseUrl 推导原生 endpoint；其他 baseUrl 走 OpenAI 兼容 /audio/transcriptions
            "ai_config_path": "",              # blank => 沿用 model.cloud.ai_config_path / %APPDATA%\free-rpa\ai-config.json
            "base_url": "",                    # independent cloud ASR base URL; blank falls back to shared AI config
            "api_key": "",                     # independent cloud ASR key; never logged/returned
            "api_key_env": "DASHSCOPE_API_KEY",  # used when api_key blank
            "timeout_sec": 12,
            "language": "zh",
            "prompt": "",
        },
        "base_url": "http://127.0.0.1:8000",   # local OpenAI-compatible /v1/audio/transcriptions (e.g. whisper.cpp server)
        "model": "whisper-1",
        "timeout_sec": 120,
        "sapi_timeout_sec": 30,                # Windows SAPI inproc recognizer timeout
        "max_record_seconds": 20,              # 麦克风录音上限，超时由 UI 自动结束
        # r23: cloud text-model correction of the recognised transcript.
        # Default ON per supervision spec, but ONLY called after local fast/UIA
        # routing misses and before vision; only text is sent, never audio.
        "llm_correction": True,
        "llm_correction_timeout_s": 4.0,
        "smart_correction": False,             # deprecated alias kept for old configs
        "smart_correction_timeout_s": 4.0,
        "hotwords": [],                        # proper nouns / phrases to prefer during correction
        "asr_corrections": {},                 # explicit user substring map, e.g. {"示例甲":"示例乙"}; default empty
        "tts_enabled": False,                  # optional local SAPI speech feedback (off by default)
        "bubble_ttl_ms": 5200,                 # normal conversation bubbles fade after ~5s
        "bubble_position": "above",            # above | bottom
    },
    "confirm_vision": True,                   # vision-derived batches need explicit confirmation by default
    "auto_execute_fast": True,                # deterministic whitelisted fast commands execute immediately
    "max_actions_per_batch": 8,
    "takeover_pixels": 12,                    # mouse movement > N px while waiting for the model cancels the turn
    "stop_hotkey": "ctrl+alt+q",              # global emergency stop polled via GetAsyncKeyState
    "double_esc": True,                       # double-tap Esc within 1.2s also stops (polled in loops/confirm)
    "hotkeys": {
        "voice_toggle": "ctrl+alt+v",          # global hotkey: start/stop microphone recording (RegisterHotKey)
    },
    "screenshot": {
        "max_edge": 1280,
        "jpeg_quality": 82,
        "retain": False,                      # default: never persist screenshots
        "retain_max": 20,
    },
    # 容错策略：参考影刀「通用指令」的稳健点击/等待/循环上限思路，全部有界、可随时停止。
    #   - 操作前等待目标附近画面稳定（最多 pre_ready_timeout_ms）
    #   - 物理点击只发一次，未见反馈停下；旧配置的重试次数不再导致重复按键。
    #   - 打开白名单程序后轮询窗口出现（最多 open_window_timeout_ms），不再固定 sleep
    "tolerance": {
        "verify_clicks": True,
        "pre_ready_timeout_ms": 700,
        "ready_stable_ms": 180,
        "click_max_attempts": 1,
        "click_verify_timeout_ms": 1500,
        "click_verify_interval_ms": 140,
        "verify_radius_px": 150,
        "min_screen_change_ratio": 0.00025,
        "open_window_timeout_ms": 6000,
        "open_window_poll_ms": 180,
    },
    # r24: long-task safety budgets.  Default increased from 10 to 30 minutes;
    # human confirmation wait time is paused by TaskRunner and not charged.
    "task": {
        "max_steps": 12,
        "max_retries": 2,
        "max_seconds": 1800.0,
    },
    # r25: voice floating window edge snapping / optional auto-hide.
    "ui": {
        "edge_snap": True,
        "edge_auto_hide": False,
        "answer_font_size": 14,
    },
    "data_dir": str(DEFAULT_DATA_DIR),
    "safety": {
        "block_pointer": False,  # When true, disable coordinate presses/drags entirely.
        "pointer_mode": "independent",  # physical = ask each batch; physical_direct = explicit profile opt-in.
        "allowed_actions": ["click", "move", "scroll", "type", "key", "hotkey", "open", "open_url", "wait", "ask", "done",
                            "press", "settext", "draw", "screenshot", "window_close",
                            "drag", "window_transform"],
        "allowed_open_apps": ["calc", "notepad", "charmap", "explorer", "mspaint"],
        "blocked_hotkeys": ["win+r", "win+l", "win+x", "ctrl+alt+delete", "alt+f4", "ctrl+shift+esc", "win+s", "win+q"],
        "repeat_threshold": 3,                 # same side-effecting action累计 N times in one batch → stop
        "max_repeat_batches": 2,               # identical batch repeated N times inside repeat_window_sec → stop
        "repeat_window_sec": 60,
        "permanent_grant_enabled": False,     # r21: explicit opt-in only (old configs default closed)
        "permanent_grant_categories": [],     # e.g. ["send","close"]; payment/credential are ticked separately
    },
}


class LocalOnlyViolation(RuntimeError):
    """Raised when anything tries to use a non-loopback model / voice endpoint."""


class ConfigError(RuntimeError):
    pass


VOICE_ROUTE_ALIASES = {
    "sapi": "sapi", "local_sapi": "sapi", "offline": "sapi", "windows_sapi": "sapi",
    "cloud": "cloud", "dashscope": "cloud",
    "local": "local",
    "sensevoice": "sensevoice", "sense_voice": "sensevoice", "whisper": "sensevoice",
    "sherpa": "sensevoice", "local_ai": "sensevoice", "local_model": "sensevoice",
}


def normalize_voice_route(route: Any, default: str = "sensevoice") -> str:
    """Canonical voice route: sensevoice (local AI, default) / sapi / cloud / local."""
    raw = str(route or "").strip().lower()
    if raw in VOICE_ROUTE_ALIASES:
        return VOICE_ROUTE_ALIASES[raw]
    fallback = str(default or "sensevoice").strip().lower()
    return VOICE_ROUTE_ALIASES.get(fallback, "sensevoice")


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def default_config() -> dict[str, Any]:
    return json.loads(json.dumps(DEFAULTS))


def config_path_for(path: str | os.PathLike | None = None) -> Path:
    if path:
        return Path(path).expanduser()
    env = os.environ.get("DESKTOP_AGENT_CONFIG")
    return Path(env).expanduser() if env else DEFAULT_CONFIG_PATH


def load_config(path: str | os.PathLike | None = None) -> dict[str, Any]:
    cfg = default_config()
    p = config_path_for(path)
    raw: dict[str, Any] = {}
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                cfg = _deep_merge(cfg, raw)
        except Exception as exc:
            raise ConfigError(f"配置文件解析失败（{p}）：{exc}") from exc
    route = str((cfg.get("model") or {}).get("route") or "cloud").strip().lower()
    if route not in ("cloud", "local"):
        route = "cloud"
    cfg["model"]["route"] = route
    cfg["local_only"] = (route == "local")
    # Voice route policy v3: local SenseVoice is the default.  Older builds
    # implicitly persisted cloud (v1) or SAPI (r13 default); migrate those once
    # unless a custom native endpoint was set.  A deliberately chosen v2 cloud
    # / local route is preserved; any choice saved by v3 stays as chosen.
    raw_voice = raw.get("voice") if isinstance(raw.get("voice"), dict) else {}
    try:
        raw_version = int(raw.get("voice_route_version") or 0)
    except Exception:
        raw_version = 0
    voice_cfg = cfg.setdefault("voice", {})
    old_route = str(raw_voice.get("route") or "").strip().lower()
    old_cloud = raw_voice.get("cloud") if isinstance(raw_voice.get("cloud"), dict) else {}
    old_endpoint = str((old_cloud or {}).get("endpoint") or "").strip()
    if not old_endpoint and (
        (raw_version < 2 and old_route in ("", "cloud"))
        or (raw_version < 3 and old_route == "sapi")
    ):
        voice_cfg["route"] = "sensevoice"
    else:
        voice_cfg["route"] = normalize_voice_route(voice_cfg.get("route"), "sensevoice")
    cfg["voice_route_version"] = 3
    net = cfg.get("network") if isinstance(cfg.get("network"), dict) else {}
    net_mode = str(net.get("mode") or "internet").strip().lower()
    if net_mode in ("intranet", "lan", "offline", "local", "内网"):
        net_mode = "intranet"
    else:
        net_mode = "internet"
    cfg["network"] = {"mode": net_mode}
    # Optional env overrides (handy for tests / local experiments). All URLs are still validated loopback at use.
    if os.environ.get("DESKTOP_AGENT_MODEL_URL"):
        cfg["model"]["base_url"] = os.environ["DESKTOP_AGENT_MODEL_URL"]
    if os.environ.get("DESKTOP_AGENT_MODEL"):
        cfg["model"]["model"] = os.environ["DESKTOP_AGENT_MODEL"]
    if os.environ.get("DESKTOP_AGENT_PROVIDER"):
        cfg["model"]["provider"] = os.environ["DESKTOP_AGENT_PROVIDER"]
    if os.environ.get("DESKTOP_AGENT_MODEL_ROUTE"):
        r = os.environ["DESKTOP_AGENT_MODEL_ROUTE"].strip().lower()
        if r in ("cloud", "local"):
            cfg["model"]["route"] = r
            cfg["local_only"] = (r == "local")
    if os.environ.get("DESKTOP_AGENT_DATA"):
        cfg["data_dir"] = os.environ["DESKTOP_AGENT_DATA"]
    if os.environ.get("DESKTOP_AGENT_NETWORK_MODE"):
        nm = os.environ["DESKTOP_AGENT_NETWORK_MODE"].strip().lower()
        cfg["network"]["mode"] = "intranet" if nm in ("intranet", "lan", "offline", "内网") else "internet"
    # Legacy user configs (before 2026-12-24) list exactly the old 10 actions.
    # Add the two server-grounded UIA actions in memory so existing installs get them
    # without editing %APPDATA% files; a deliberately customised list is left untouched.
    safety = cfg.get("safety")
    if isinstance(safety, dict) and isinstance(safety.get("allowed_actions"), list):
        old = {"click", "move", "scroll", "type", "key", "hotkey", "open", "wait", "ask", "done"}
        acts = safety["allowed_actions"]
        legacy_known = old | {"press", "settext", "open_url"}
        if set(acts).issubset(legacy_known | {"draw", "screenshot", "window_close", "drag", "window_transform"}):
            # r23/r25: union ONLY these new safe low-risk capabilities. Never add
            # dangerous/command actions and never touch permanent grants.
            for _new_action in ("press", "settext", "open_url", "draw", "screenshot", "window_close",
                                "drag", "window_transform"):
                if _new_action not in acts:
                    acts.append(_new_action)
            safety["allowed_actions"] = acts
    cfg["data_dir"] = str(Path(cfg.get("data_dir") or DEFAULT_DATA_DIR).expanduser())
    cfg["config_path"] = str(p)
    return cfg


def save_config(cfg: dict[str, Any], path: str | os.PathLike | None = None) -> Path:
    """Write a local config file (no credentials required for local models)."""
    p = config_path_for(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    out = default_config()
    for k in ("model", "voice", "confirm_vision", "auto_execute_fast", "max_actions_per_batch",
              "takeover_pixels", "stop_hotkey", "screenshot", "tolerance", "task", "ui",
               "data_dir", "safety", "network", "hotkeys", "double_esc"):
        if k in cfg:
            out[k] = cfg[k]
    out["local_only"] = (str((out.get("model") or {}).get("route") or "cloud").lower() == "local")
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# Loopback-only validation
# ---------------------------------------------------------------------------
def _addr_is_loopback(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback
    except ValueError:
        return False


def is_loopback_url(url: str) -> bool:
    """True only for http(s) URLs whose host resolves exclusively to loopback IPs."""
    try:
        u = urlparse(str(url or "").strip())
    except Exception:
        return False
    if u.scheme not in ("http", "https"):
        return False
    host = (u.hostname or "").strip().lower()
    if not host:
        return False
    if host == "localhost":
        try:
            infos = socket.getaddrinfo(host, u.port or 80, proto=socket.IPPROTO_TCP)
        except Exception:
            return False
        if not infos:
            return False
        return all(_addr_is_loopback(str(info[4][0])) for info in infos)
    return _addr_is_loopback(host)


_INTRANET_NETS = [
    ipaddress.ip_network("127.0.0.0/8"), ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"), ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::1/128"), ipaddress.ip_network("fc00::/7"), ipaddress.ip_network("fe80::/10"),
]


def _addr_is_intranet(host: str) -> bool:
    """True for loopback / RFC1918 / CGNAT / link-local / ULA addresses; never for public IPs."""
    try:
        ip = ipaddress.ip_address(str(host).split("%")[0])
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None) is not None:
        ip = ip.ipv4_mapped
    if ip.is_unspecified or ip.is_multicast:
        return False
    return any(ip in net for net in _INTRANET_NETS)


def is_intranet_url(url: str) -> bool:
    """True only when an http(s) host resolves exclusively to loopback/private-network addresses."""
    try:
        u = urlparse(str(url or "").strip())
    except Exception:
        return False
    if u.scheme not in ("http", "https"):
        return False
    host = (u.hostname or "").strip().lower()
    if not host:
        return False
    try:
        ipaddress.ip_address(host.split("%")[0])
        literal = True
    except ValueError:
        literal = False
    if not literal:
        try:
            infos = socket.getaddrinfo(host, u.port or 80, proto=socket.IPPROTO_TCP)
        except Exception:
            return False
        if not infos:
            return False
        return all(_addr_is_intranet(str(info[4][0])) for info in infos)
    return _addr_is_intranet(host)


def network_mode(cfg: dict[str, Any] | None) -> str:
    net = (cfg or {}).get("network") or {}
    return "intranet" if str(net.get("mode") or "internet").strip().lower() == "intranet" else "internet"


def ensure_intranet_endpoint(url: str, *, label: str = "模型") -> str:
    """Intranet mode: allow loopback + private LAN addresses only (never public internet)."""
    raw = str(url or "").strip()
    if not raw:
        raise LocalOnlyViolation(f"未配置{label}地址；内网模式只允许本机/内网私有地址。")
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise LocalOnlyViolation(f"{label}地址格式无效：{raw!r}；只允许 http(s) 的本机/内网地址。")
    if not is_intranet_url(raw):
        raise LocalOnlyViolation(
            f"内网模式已拒绝公网地址：{raw}；只允许 127.0.0.1 / localhost / ::1 或 10.x / 172.16-31.x / 192.168.x 等内网地址。"
        )
    return raw.rstrip("/")


def ensure_model_endpoint(cfg: dict[str, Any], url: str, *, label: str = "模型") -> str:
    """Route-aware guard: intranet mode allows private LAN; internet mode stays loopback-only for local route."""
    if network_mode(cfg) == "intranet":
        return ensure_intranet_endpoint(url, label=label)
    return ensure_local_endpoint(url, label=label)


def ensure_local_endpoint(url: str, *, label: str = "模型") -> str:
    """Validate and return a normalized base URL. Raises LocalOnlyViolation for anything non-loopback."""
    raw = str(url or "").strip()
    if not raw:
        raise LocalOnlyViolation(f"未配置{label}地址；本助手只允许本机 loopback 地址（如 http://127.0.0.1:11434），已拒绝云端/空地址。")
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise LocalOnlyViolation(f"{label}地址格式无效：{raw!r}；只允许本机 loopback 地址。")
    if not is_loopback_url(raw):
        raise LocalOnlyViolation(
            f"已拒绝非本机{label}地址：{raw}；数据不能上云，本助手只允许 127.0.0.1 / localhost / ::1 的端点。"
        )
    return raw.rstrip("/")


def data_paths(cfg: dict[str, Any]) -> dict[str, Path]:
    root = Path(cfg.get("data_dir") or DEFAULT_DATA_DIR)
    return {
        "root": root,
        "audit": root / "audit.jsonl",
        "screenshots": root / "screenshots",
        "runs": root / "runs",
        "scripts": root / "scripts",
        "tasks": root / "tasks",
    }


def ensure_data_dirs(cfg: dict[str, Any]) -> dict[str, Path]:
    p = data_paths(cfg)
    p["root"].mkdir(parents=True, exist_ok=True)
    return p


def public_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Config copy with credential-shaped fields redacted at every depth."""
    secret_names = ("api_key", "apikey", "token", "access_token", "auth_token", "refresh_token",
                    "client_secret", "secret_key", "private_key", "password", "passwd",
                    "authorization", "credential")
    def redact(value: Any) -> Any:
        if isinstance(value, dict):
            out = {}
            for key, item in value.items():
                norm = str(key).strip().lower().replace("-", "_")
                if (isinstance(item, str) and item and any(
                        norm == n or norm.endswith("_" + n) or norm.endswith(n)
                        for n in secret_names)):
                    out[key] = "***"
                else:
                    out[key] = redact(item)
            return out
        if isinstance(value, list):
            return [redact(x) for x in value]
        return value
    out = json.loads(json.dumps(cfg))
    return redact(out)
