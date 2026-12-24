"""Safety gate for desktop-agent actions (pure, unit-testable, no Windows imports).

Design goals (Freefall / OpenSky ideas, rewritten for Free-RPA):
  * high-risk work is NEVER silently auto-executed, even with auto_confirm;
  * loops of identical side-effecting actions are stopped (in-batch and across batches);
  * does not store typed text (signatures are sha256 only; categories/reasons are short).
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any

# Categories exposed to UI/audit.
CATEGORY_LABELS = {
    "send": "发送/提交",
    "delete": "删除/清空",
    "payment": "支付/购买/转账",
    "save_write": "保存/写入/覆盖文件",
    "close": "关闭/退出",
    "credential": "凭据/密码",
    "command": "执行命令/脚本",
    "install": "安装/卸载",
    "input": "文字输入",
    "coordinate_click": "未识别落点的坐标点击",
}

# Permanent grants are an explicit user opt-in (never part of auto_confirm).
# The two most dangerous categories are deliberately excluded from the simple
# "allow this plan" action; users may tick them separately in settings.
GRANT_EXCLUDED_BY_DEFAULT = ("payment", "credential")
GRANTABLE_CATEGORIES = tuple(c for c in CATEGORY_LABELS if c != "input")

_INSTRUCTION_PATTERNS: dict[str, list[str]] = {
    "send": ["发送", "发出", "提交", "发布", "发邮件", "回帖", "回复邮件", "send", "submit", "publish", "post message"],
    "delete": ["删除", "删掉", "移除", "清空", "格式化", "抹掉", "delete", "remove", "erase", "format disk"],
    "payment": ["支付", "付款", "购买", "下单", "转账", "充值", "结账", "确认订单", "pay", "purchase", "buy now", "checkout", "transfer money"],
    "save_write": ["保存", "覆盖", "另存", "写入文件", "改文件", "修改文件", "save file", "overwrite", "save as"],
    "close": ["关闭窗口", "关掉窗口", "关闭程序", "退出程序", "退出应用", "退出窗口", "关闭应用", "close window", "quit app", "exit app"],
    "credential": ["密码", "凭据", "密钥", "口令", "验证码", "password", "passphrase", "api key", "secret key", "token"],
    "command": ["运行命令", "执行命令", "命令行", "终端里", "运行脚本", "powershell", "cmd.exe", "run command", "execute command"],
    "install": ["安装程序", "卸载", "安装软件", "uninstall", "install program"],
}

# Element names / labels that indicate high-risk buttons. Kept specific on purpose:
# ordinary Save-like buttons only become high-risk with save_write context.
_CONTROL_PATTERNS: dict[str, list[str]] = {
    "send": ["发送", "提交", "发布", "send", "submit", "publish"],
    "delete": ["删除", "清空", "移除", "delete", "remove", "clear all", "格式化"],
    "payment": ["支付", "付款", "购买", "下单", "转账", "确认订单", "pay", "purchase", "buy now", "checkout", "transfer"],
    "save_write": ["保存", "另存", "覆盖", "save", "overwrite"],
    "close": ["关闭", "退出", "结束", "close", "exit", "quit"],
    "install": ["安装", "卸载", "install", "uninstall"],
}

_SIDE_EFFECT = {"click", "press", "settext", "type", "hotkey", "key", "open", "open_url", "scroll"}


@dataclass
class GateDecision:
    requires_confirmation: bool = False
    categories: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    blocked: bool = False
    block_reason: str = ""
    block_code: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "requires_confirmation": self.requires_confirmation,
            "categories": list(self.categories),
            "reasons": list(self.reasons),
            "blocked": self.blocked,
            "block_reason": self.block_reason,
            "block_code": self.block_code,
        }


def _clean_text(text: Any) -> str:
    """NFKC + drop Unicode format chars (zero-width etc.) so 删\\u200b除 == 删除."""
    s = unicodedata.normalize("NFKC", str(text or ""))
    return "".join(ch for ch in s if unicodedata.category(ch) not in ("Cf", "Cc"))


def _matches(text: str, words: list[str]) -> bool:
    low = _clean_text(text).lower()
    return any(w.lower() in low for w in words)


def _hotkey_category(keys: str):
    k = re.sub(r"\s+", "", str(keys or "").lower())
    k = k.replace("control", "ctrl").replace("windows", "win")
    parts = [p for p in k.split("+") if p]
    if k in ("enter", "return"):
        return "send"
    if k in ("delete", "del", "backspace"):
        return "delete"
    if k in ("alt+f4", "ctrl+w", "ctrl+f4", "ctrl+q"):
        return "close"
    if k in ("ctrl+s", "ctrl+shift+s"):
        return "save_write"
    if k in ("win+r", "ctrl+shift+esc", "win+x", "ctrl+alt+delete", "alt+f4"):
        return "command"
    if "ctrl" in parts and parts[-1] in (";",):
        return "command"
    return ""


def _normalise_text(text: str) -> str:
    # 指令里的引号内容属于数据，不是意图。去掉成对引号片段后再做关键词判断，
    # 否则 "输入文字 请勿发送" 会被误判为“发送”。
    t = _clean_text(text)
    t = re.sub(r"「[^」]*」|\"[^\"]*\"|'[^']*'|“[^”]*”|‘[^’]*’", " ", t)
    return t


def classify(instruction: str, actions: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """Return (categories, reasons) for an already validated action batch."""
    cats: list[str] = []
    reasons: list[str] = []

    def add(cat: str, why: str):
        if cat and cat not in cats:
            cats.append(cat)
        if why and why not in reasons:
            reasons.append(why)

    intent_text = _normalise_text(instruction)
    for cat, words in _INSTRUCTION_PATTERNS.items():
        if _matches(intent_text, words):
            add(cat, f"指令含高风险意图：{CATEGORY_LABELS.get(cat, cat)}")

    typed_before = False
    for a in actions or []:
        name = str(a.get("action") or "")
        label = str(a.get("target_label") or "")
        if name == "click" and not label:
            # 坐标点击没有可核对的控件名：必须确认（agent 会在确认前用只读
            # UIA at_point 探测并写入 target_label，探测失败才会走到这里）。
            add("coordinate_click", "坐标点击没有可核对的目标控件名（探测失败/无 UIA 元素）")
        if name == "press" or name == "click":
            for cat, words in _CONTROL_PATTERNS.items():
                if _matches(label, words):
                    add(cat, f"目标控件「{label[:40]}」属于{CATEGORY_LABELS.get(cat, cat)}")
        elif name == "settext":
            typed_before = True
            if a.get("sensitive"):
                add("credential", "目标是密码框（不读取其值，但写入必须确认）")
        elif name == "type":
            typed_before = True
            if a.get("sensitive"):
                add("credential", "输入发生在密码框")
        if name in ("type", "settext"):
            t = str(a.get("text") or "")
            # 换行/回车/控制字符可能触发发送、提交或执行命令（Freefall LINE_BREAKS 原则）。
            if re.search(r"[\r\n\x0b\x0c\x1c-\x1e\x85\u2028\u2029]", t) or any(ord(ch) < 32 and ch != "\t" for ch in t):
                add("send", f"{name} 文本含换行/控制字符，可能触发发送、提交或执行")
        elif name in ("hotkey", "key"):
            keys = str(a.get("keys") or "")
            kk = re.sub(r"\s+", "", keys.lower()).replace("control", "ctrl").replace("return", "enter")
            if kk == "enter" or kk.endswith("+enter"):
                # Enter 永远可能提交/发送（焦点可能在发送/删除确认按钮、终端里）；
                # 无论是否刚输入过文本，一律强制确认。
                add("send", f"按键 {keys} 可能触发发送/提交")
            else:
                cat = _hotkey_category(keys)
                if cat and cat != "send":
                    add(cat, f"快捷键 {keys} 属于{CATEGORY_LABELS.get(cat, cat)}")
        elif name == "open":
            app = str(a.get("app") or "")
            if app not in ("calc", "notepad", "charmap", "explorer", "mspaint"):
                add("command", f"打开非普通应用：{app}")

    # typed text that looks like a secret is a credential action even without keyword.
    for a in actions or []:
        if a.get("action") in ("type", "settext"):
            t = str(a.get("text") or "")
            if re.search(r"(?i)(password|passwd|pwd|api[_-]?key|secret|token)\s*[:=：]", t) or _matches(t[:80], ["你的密码是", "我的密码是"]):
                add("credential", "输入内容形态像凭据/密钥")
    return cats, reasons


def action_signature(a: dict[str, Any]) -> str:
    """Stable signature that never embeds typed text in clear."""
    name = str(a.get("action") or "")
    core: dict[str, Any] = {"a": name}
    for k in ("direction", "amount", "keys", "app", "url", "x", "y", "button", "clicks", "ms", "target"):
        if k in a:
            core[k] = a[k]
    if "text" in a:
        core["text_sha256"] = hashlib.sha256(str(a.get("text") or "").encode("utf-8")).hexdigest()
        core["text_len"] = len(str(a.get("text") or ""))
    # target descriptor may differ by sibling index; target_label keeps semantic label
    if a.get("target_label"):
        core["label"] = a["target_label"]
    return hashlib.sha256(json.dumps(core, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:24]


def batch_signature(actions: list[dict[str, Any]]) -> str:
    return hashlib.sha256("|".join(action_signature(a) for a in actions or []).encode()).hexdigest()[:24]


def assess(instruction: str, actions: list[dict[str, Any]], cfg: dict[str, Any] | None = None) -> GateDecision:
    """Assess risk + in-batch repetition. Does not look at cross-batch history."""
    safety = ((cfg or {}).get("safety") or {}) if isinstance(cfg, dict) else {}
    gate_enabled = safety.get("enabled", True) is not False
    d = GateDecision()
    if not gate_enabled:
        return d
    cats, reasons = classify(instruction, actions)
    d.categories = cats
    d.reasons = reasons
    # "input" is not high risk by itself (normal text entry stays fast);
    # every other detected category requires an explicit confirmation.
    d.requires_confirmation = any(c != "input" for c in cats)

    try:
        threshold = max(2, int(safety.get("repeat_threshold") or 3))
    except Exception:
        threshold = 3
    counts: dict[str, int] = {}
    for a in actions or []:
        if a.get("action") not in _SIDE_EFFECT:
            continue
        sig = action_signature(a)
        counts[sig] = counts.get(sig, 0) + 1
        if counts[sig] >= threshold:
            d.blocked = True
            d.block_code = "E_REPEAT_LOOP"
            d.block_reason = f"同一动作在本批内累计出现 {counts[sig]} 次（阈值 {threshold}），疑似循环/连点，已停止"
            break
    return d


def permanent_grant_state(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """Return the explicit per-user grant config (never enabled by default)."""
    safety = (cfg or {}).get("safety") if isinstance(cfg, dict) else {}
    safety = safety if isinstance(safety, dict) else {}
    cats: list[str] = []
    raw = safety.get("permanent_grant_categories")
    if isinstance(raw, list):
        for c in raw:
            c = str(c or "")
            if c in GRANTABLE_CATEGORIES and c not in cats:
                cats.append(c)
    return {"enabled": bool(safety.get("permanent_grant_enabled", False)),
            "categories": sorted(cats),
            "excluded_by_default": list(GRANT_EXCLUDED_BY_DEFAULT),
            "grantable": list(GRANTABLE_CATEGORIES)}


def permanent_grant_allows(cfg: dict[str, Any] | None, categories: list[str] | None) -> bool:
    """True only if master switch on + every high-risk category in this plan is granted."""
    st = permanent_grant_state(cfg)
    if not st["enabled"]:
        return False
    needed = {str(c) for c in (categories or []) if c and c != "input"}
    if not needed:
        return False
    return needed <= set(st["categories"])


def session_repeat_blocked(history: list[tuple[float, str]], batch_sig: str, cfg: dict[str, Any] | None = None,
                           now: float | None = None) -> tuple[bool, str]:
    """Cross-batch loop guard. history = [(timestamp, batch_signature), ...]. Pure."""
    safety = ((cfg or {}).get("safety") or {}) if isinstance(cfg, dict) else {}
    if safety.get("enabled", True) is False:
        return False, ""
    try:
        max_same = max(1, int(safety.get("max_repeat_batches") or 2))
        window = max(1.0, float(safety.get("repeat_window_sec") or 60))
    except Exception:
        max_same, window = 2, 60.0
    t = time.time() if now is None else now
    recent = [sig for ts, sig in history if t - ts <= window and sig == batch_sig]
    if len(recent) >= max_same:
        return True, f"同一批动作在 {int(window)} 秒内已执行 {len(recent)} 次（上限 {max_same}），疑似重复提交/循环，已停止；请稍后人工确认再操作"
    return False, ""


def prune_history(history: list[tuple[float, str]], window_sec: float = 300.0, now: float | None = None) -> list[tuple[float, str]]:
    t = time.time() if now is None else now
    return [(ts, sig) for ts, sig in history if t - ts <= max(window_sec, 1.0)]
