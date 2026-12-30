"""AI 能力：OpenAI 兼容接口的对话、连接测试、自然语言生成流程。

不依赖第三方 HTTP 库，用标准库 urllib 实现；配置保存在本机用户数据目录的 ai-config.json，
API Key 也可用环境变量 RPA_AI_API_KEY / OPENAI_API_KEY / DEEPSEEK_API_KEY 提供。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any, Optional

_DEFAULTS = {
    "baseUrl": "https://api.deepseek.com/v1",
    "model": "deepseek-chat",
    "temperature": 0.2,
    "timeoutSec": 60,
}
_ALLOWED = {"baseUrl", "model", "temperature", "timeoutSec", "apiKey"}


class AiError(Exception):
    def __init__(self, code: str, message: str, data: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def config_path() -> str:
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(appdata, "free-rpa", "ai-config.json")


def _read_file() -> dict:
    path = config_path()
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _env_api_key() -> str:
    for name in ("RPA_AI_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        v = os.environ.get(name, "").strip()
        if v:
            return v
    return ""


def load_config() -> dict:
    cfg = dict(_DEFAULTS)
    cfg["apiKey"] = ""
    raw = _read_file()
    for k in _ALLOWED:
        if k in raw and raw[k] is not None:
            cfg[k] = raw[k]
    if os.environ.get("RPA_AI_BASE_URL"):
        cfg["baseUrl"] = os.environ["RPA_AI_BASE_URL"]
    if os.environ.get("RPA_AI_MODEL"):
        cfg["model"] = os.environ["RPA_AI_MODEL"]
    if not str(cfg.get("apiKey") or "").strip():
        cfg["apiKey"] = _env_api_key()
    return cfg


def _mask(key: str) -> str:
    k = str(key or "")
    if not k:
        return ""
    if len(k) <= 8:
        return "*" * len(k)
    return k[:4] + "*" * (len(k) - 8) + k[-4:]


def public_config() -> dict:
    cfg = load_config()
    return {
        "baseUrl": cfg.get("baseUrl", _DEFAULTS["baseUrl"]),
        "model": cfg.get("model", _DEFAULTS["model"]),
        "temperature": cfg.get("temperature", _DEFAULTS["temperature"]),
        "timeoutSec": cfg.get("timeoutSec", _DEFAULTS["timeoutSec"]),
        "hasKey": bool(str(cfg.get("apiKey") or "").strip()),
        "apiKeyMasked": _mask(str(cfg.get("apiKey") or "")),
        "configPath": config_path(),
    }


def set_config(patch: dict) -> dict:
    if not isinstance(patch, dict):
        raise AiError("invalid_args", "config 必须是对象")
    raw = _read_file()
    for k, v in patch.items():
        if k not in _ALLOWED:
            continue
        if k == "apiKey":
            raw["apiKey"] = "" if v is None else str(v)
        elif k == "temperature":
            raw["temperature"] = max(0.0, min(2.0, float(v)))
        elif k == "timeoutSec":
            raw["timeoutSec"] = max(5, min(600, int(float(v))))
        elif k in ("baseUrl", "model"):
            raw[k] = str(v or "").strip()
    path = config_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(raw, f, ensure_ascii=False, indent=2)
    return public_config()


def _endpoint(base_url: str) -> str:
    base = str(base_url or "").strip().rstrip("/")
    if not base:
        base = _DEFAULTS["baseUrl"]
    if base.endswith("/chat/completions"):
        return base
    if base.endswith("/v1"):
        return base + "/chat/completions"
    return base + "/v1/chat/completions"


def _models_endpoint(base_url: str) -> str:
    """由聊天地址推出同一服务的 OpenAI 兼容模型列表地址（GET /models）。"""
    base = str(base_url or "").strip().rstrip("/")
    if not base:
        base = _DEFAULTS["baseUrl"]
    if base.endswith("/chat/completions"):
        base = base[:-len("/chat/completions")]
    if base.endswith("/models"):
        return base
    if base.endswith("/v1"):
        return base + "/models"
    return base + "/v1/models"


def list_models(base_url: str = "", api_key: str = "") -> dict:
    """读取当前 OpenAI 兼容接口可用的模型 ID，让设置页用下拉框而不是让用户猜。

    - 不传 base_url：使用已保存配置（含已保存的 Key/环境变量 Key）。
    - 传与已保存值不同的 base_url 时，必须同时传该新服务的 api_key，
      避免把已保存的 Key 错发给一个尚未确认的新网址。
    - 返回值只有 id 列表/数量/耗时，不含 Key、不写日志。
    """
    cfg = load_config()
    saved_base = str(cfg.get("baseUrl") or "").strip().rstrip("/")
    draft_base = str(base_url or "").strip().rstrip("/")
    base = draft_base or saved_base or _DEFAULTS["baseUrl"]
    provided_key = str(api_key or "").strip()
    saved_key = str(cfg.get("apiKey") or "").strip()
    if provided_key:
        key = provided_key
    elif draft_base and draft_base != saved_base:
        raise AiError("api_key_required_for_new_base", "更换 Base URL 后，请先填写新服务的 API Key，再获取模型列表")
    else:
        key = saved_key
    if not key:
        raise AiError("no_api_key", "尚未配置 API Key，无法读取模型列表；可先填写 Key 并保存，或手动输入模型 ID")
    if not base.lower().startswith(("http://", "https://")):
        raise AiError("ai_bad_url", "Base URL 需以 http:// 或 https:// 开头")
    url = _models_endpoint(base)
    started = time.time()
    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
            "User-Agent": "DictaScript/0.9",
        },
    )
    try:
        try:
            timeout = max(3.0, min(30.0, float(cfg.get("timeoutSec", 20))))
        except Exception:
            timeout = 20.0
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        if key:
            detail = detail.replace(key, "***")
        hint = "（请检查 API Key 是否正确）" if exc.code in (401, 403) else ""
        raise AiError("ai_models_http_error", f"读取模型列表失败：HTTP {exc.code}{hint} {detail or exc.reason}".strip(), {"status": exc.code})
    except urllib.error.URLError as exc:
        raise AiError("ai_models_network_error", f"无法连接模型列表接口：{exc.reason}", {"url": url})
    except Exception as exc:
        raise AiError("ai_models_request_failed", f"读取模型列表失败：{exc}", {"url": url})
    try:
        data = json.loads(body)
    except Exception:
        raise AiError("ai_models_bad_response", f"模型列表接口返回的不是 JSON：{body[:160]}", {"url": url})
    raw_items: Any = []
    if isinstance(data, list):
        raw_items = data
    elif isinstance(data, dict):
        for field in ("data", "models", "result"):
            candidate = data.get(field)
            if isinstance(candidate, list):
                raw_items = candidate
                break
            if isinstance(candidate, dict) and isinstance(candidate.get("data"), list):
                raw_items = candidate["data"]
                break
    ids: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        if isinstance(item, dict):
            mid = item.get("id") or item.get("name") or item.get("model")
        else:
            mid = item
        mid = str(mid or "").strip()
        if mid and mid not in seen:
            seen.add(mid)
            ids.append(mid)
    if raw_items and not ids:
        raise AiError("ai_models_bad_response", "模型列表接口返回了数据，但没有找到模型 id")
    ids.sort(key=str.lower)
    return {"models": ids, "count": len(ids), "elapsedMs": int((time.time() - started) * 1000)}


def _post(url: str, api_key: str, payload: dict, timeout: float) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "User-Agent": "DictaScript/0.9",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:1200]
        except Exception:
            pass
        raise AiError("ai_http_error", f"AI 接口返回 HTTP {exc.code}：{detail or exc.reason}", {"status": exc.code, "body": detail})
    except urllib.error.URLError as exc:
        raise AiError("ai_network_error", f"无法连接 AI 接口：{exc.reason}", {"url": url})
    except Exception as exc:
        raise AiError("ai_request_failed", f"AI 请求失败：{exc}", {"url": url})
    try:
        return json.loads(body)
    except Exception:
        raise AiError("ai_bad_response", f"AI 接口返回的不是 JSON：{body[:300]}", {"url": url})


def chat(
    prompt: str,
    system: str = "",
    history: Optional[list[dict]] = None,
    temperature: Optional[float] = None,
    timeout_sec: Optional[int] = None,
    max_tokens: Optional[int] = None,
    response_format: Optional[dict] = None,
) -> dict:
    cfg = load_config()
    api_key = str(cfg.get("apiKey") or "").strip()
    if not api_key:
        raise AiError(
            "no_api_key",
            "尚未配置 AI API Key：请到「AI」页填写（或设置环境变量 RPA_AI_API_KEY / OPENAI_API_KEY / DEEPSEEK_API_KEY）",
        )
    messages: list[dict] = []
    if system:
        messages.append({"role": "system", "content": str(system)})
    for item in history or []:
        if isinstance(item, dict) and item.get("role") in ("user", "assistant", "system") and item.get("content") is not None:
            messages.append({"role": item["role"], "content": str(item["content"])})
    messages.append({"role": "user", "content": str(prompt)})

    payload: dict[str, Any] = {
        "model": cfg.get("model", _DEFAULTS["model"]),
        "messages": messages,
        "stream": False,
    }
    temp = cfg.get("temperature", _DEFAULTS["temperature"]) if temperature is None else temperature
    try:
        payload["temperature"] = max(0.0, min(2.0, float(temp)))
    except Exception:
        pass
    if max_tokens is not None:
        payload["max_tokens"] = max(1, int(max_tokens))
    if response_format is not None:
        payload["response_format"] = response_format
    timeout = float(timeout_sec if timeout_sec is not None else cfg.get("timeoutSec", _DEFAULTS["timeoutSec"]))
    timeout = max(3.0, min(600.0, timeout))

    started = time.time()
    data = _post(_endpoint(str(cfg.get("baseUrl") or "")), api_key, payload, timeout)
    try:
        choice = (data.get("choices") or [])[0]
        content = (choice.get("message") or {}).get("content") or ""
        finish = choice.get("finish_reason")
    except Exception:
        raise AiError("ai_bad_response", f"AI 返回结构异常：{str(data)[:300]}")
    return {
        "content": content,
        "model": data.get("model", payload["model"]),
        "usage": data.get("usage") or {},
        "finishReason": finish,
        "elapsedMs": int((time.time() - started) * 1000),
    }


def test_connection() -> dict:
    started = time.time()
    try:
        res = chat("请只回复：OK", system="你是连接测试助手，只回复 OK。", max_tokens=8, timeout_sec=20)
        return {"ok": True, "model": res["model"], "reply": res["content"][:80], "elapsedMs": int((time.time() - started) * 1000)}
    except AiError as exc:
        return {"ok": False, "error": exc.message, "code": exc.code, "elapsedMs": int((time.time() - started) * 1000)}


_SYSTEM_PROMPT = """你是 DictaScript 的流程设计助手。请把用户的自然语言需求转成一条可执行的 DictaScript 流程 JSON。

输出要求：只输出一个 JSON 对象（不要 Markdown 代码块、不要解释），结构如下：
{
  "name": "流程名称",
  "description": "一句话说明",
  "variables": [{"name": "变量名", "type": "string|number|boolean|object|array|page|element", "defaultValue": "默认值"}],
  "nodes": [
    {"id": "start", "type": "startEnd", "position": {"x": 400, "y": 40}, "data": {"label": "开始", "activityType": "start", "config": {}, "outputs": {}}},
    {"id": "n1", "type": "base", "position": {"x": 400, "y": 160}, "data": {"label": "步骤说明", "activityType": "活动类型", "config": {"字段": "值"}, "outputs": {}}},
    {"id": "end", "type": "startEnd", "position": {"x": 400, "y": 400}, "data": {"label": "结束", "activityType": "flow.end", "config": {}, "outputs": {}}}
  ],
  "edges": [
    {"id": "e1", "source": "start", "target": "n1", "sourceHandle": "default", "type": "smoothstep", "animated": true},
    {"id": "e2", "source": "n1", "target": "end", "sourceHandle": "default", "type": "smoothstep", "animated": true}
  ]
}

规则：
1. 节点 id 用 n1、n2…（开始固定 start，结束固定 end 或用 flow.end 节点）。
2. 所有 activityType/config 字段必须来自下面提供的「可用组件清单」，不要编造组件或字段；配置里的变量引用写 {{变量名}}。
3. 分支出口 sourceHandle：
   - flow.condition：true / false（若支持 continue 也可用）
   - flow.for / flow.while / flow.forEach：loop / done
   - flow.try：try / catch / finally
   - flow.retry：try / done / catch
   - 普通节点与开始节点：default
4. 每个非结束节点都要有出边；每个节点（除开始）都要有入边；分支的每个出口都要接入对应流程。
5. 节点坐标只需大致纵向排开（x 400，y 每步 +120），分支目标可横向错开。
6. 不要输出任何注释、Markdown 或额外文本。
7. **单位与默认值**：参数清单里的「标签」含单位（例如 超时(毫秒) 与 超时(秒) 不同）。严格按单位填数字：毫秒字段填 30000 表示 30 秒，秒字段填 30 表示 30 秒；不要给秒字段填 30000，也不要给毫秒字段填 30。不确定单位或不需要改默认行为时，**省略该可选字段**，让组件用默认值，不要凭空猜一个值。
8. **变量契约**：`{{变量}}` 只能引用 (a) workflow.variables 中声明的变量；(b) 前面节点通过 resultVariable / variableName 等参数写入的变量；(c) data.setVariable 写入的变量。一次性的文本、路径、网址请直接写字符串字面量，**不要编造 `{{inputText}}`、`{{notepadTitle}}` 这类没有来源的占位符**。注意不少组件的「结果变量」保存的是整个结果对象（如 python.run 存 {stdout, stderr, exitCode, result, success}），要取纯文本请用 `{{变量.stdout}}`，要取解析结果用 `{{变量.result}}`，不要假设它等于单个数字。
9. **浏览器任务**：如果提供了「网页实时快照」，只能使用快照里真实存在的可见控件/选择器（可填 selectorType=css + css 值，或 selectorType=text + 文本）；不要用记忆中的旧版页面结构（例如百度的 #kw/#su 现在不可见）。没有快照时使用更稳健的选择器，并在节点说明里提醒用户核对。若快照没有提交按钮：搜索框可尝试 `browser.executeJs` 提交表单（如 `document.querySelector('form').submit()`，必要时给它 resultVariable），不要用 desktop.hotkey 去按回车（浏览器不在前台时不可靠）。搜索后的结果页是动态页面，尽量用 `browser.executeJs` 从当前页提取通用结构（例如 `Array.from(document.querySelectorAll('#b_results h2 a')).map(a=>a.innerText.trim())`）并存入 resultVariable，再用 system.log 输出；不要编造旧版结果页 CSS。 点击搜索/链接后可能在新标签页打开结果：点击后要用 browser.getPage（variableName 复用 page，filter 填结果页特征，如 s.taobao.com/search）重新获取页面对象，后续节点使用新的 {{page}}；不要用旧首页判断 searchOk 误报被拦截。若 browser.click 被浮层或多匹配卡住，可用 browser.executeJs 定位可见按钮文本并点击兜底；点击后仍用 executeJs 验证状态。商品名取商品链接 innerText 的第一行；价格只在同一个商品链接的文本里匹配（淘宝价格常有换行 ¥ / 2018 / .76，用正则匹配 ¥ 和可选的小数（数字、小数点可能被换行分开）并去掉空白），不要在包含多个商品的祖先容器里取第一个金额。 页面出现订阅/红包/促销等普通 DOM 浮层时，先用 browser.closePopups（keywords 可留默认，不会点订阅/开心收下/确定），再继续搜索；不要以为只有 alert 弹窗。滑块、点选、拼图、数英文等验证码不要自动破解：检测到后用 system.log 说明并用 dialog.confirm 等用户手动完成（或循环等待，留取消出口）再重试。 若网页快照中已有搜索按钮，优先用 browser.click（selectorType=text，按快照的可见文本）点击真实按钮，再用单独的 browser.executeJs 读取状态；不要用 JS 的 .click() 代替可见按钮（可能被反爬忽略）。搜索/点击后必须在 executeJs 返回 location.href、title 和 needLogin/searchOk 等状态：检测正文/URL 中的“访问被拒绝、安全验证、滑块验证、验证码、扫码登录、密码登录、请稍后再试、网络繁忙、登录后”等，遇到任一就判失败（截图 + system.log 说明原因）。**如果点击后 URL 仍是首页、没有进入搜索结果页，即使首页仍有推荐/猜你喜欢商品链接，也必须 searchOk=false，不能把它们当搜索结果。** 只有 searchOk=true 且 items.length>0 才写结果文件；失败或 count=0 时不要写、不要覆盖已有结果。
10. **桌面软件任务**：窗口标题会随系统语言/版本变化（例如英文系统记事本窗口标题是 Notepad 而不是「记事本」）。启动程序后优先用 `window.control {target:"process", processName:"notepad.exe"}` 按进程名定位（可加 windowTitle 进一步筛选），其次 `target:"active"`；不要假设中文标题必然存在。输入文本用 literal（如 `desktop.keyboard {text:"你好 DictaScript"}`），不要写没有来源的 `{{inputText}}`；拿不准元素时不要编造点击/输入步骤。
11. **登录/验证要暂停等用户，不要直接失败**：如果页面需要登录、验证码或人工确认，不要编造绕过、不要只截图+日志就结束。在条件分支里插入 `dialog.confirm`（标题/内容说明请用户在已打开的浏览器窗口里自行登录/完成验证，完成后点确定；resultVariable 设一个变量，如 userReady），用户点确定后重新读取当前页或重试搜索，再判断是否成功；用户点取消则 system.log 说明并结束。可放在 flow.while 循环里重复“提示→确认→再检测”，但必须有取消出口。不要让用户把密码/验证码填进确认对话框。如果首页快照显示“亲，请登录/请登录后”等匿名或登录提示，先弹 dialog.confirm 让用户登录，再开始搜索。只有确认登录成功后才继续抓取；登录/验证检测失败仍用 browser.screenshot 和 system.log。现有组件无法可靠完成时才如实说明限制。
12. **修复失败流程**：若用户提供了「当前流程」与失败日志（修复请求），请基于当前流程做**最小必要修改**：定位失败的那个节点/原因，保留其余节点与功能，输出完整流程 JSON，不要无故重建整个流程。如果失败是页面改版导致选择器失效，优先参考「网页实时快照」改用真实可见控件，或用 browser.executeJs 做通用提取；如果失败是登录/验证码/权限/人工确认，不要编造绕过步骤，改成安全的兜底与明确提示。
"""


def _activity_catalog(activities: list[dict]) -> str:
    lines = []
    for a in activities or []:
        if not isinstance(a, dict):
            continue
        atype = a.get("type") or ""
        if not atype:
            continue
        props = []
        for p in a.get("properties") or []:
            if not isinstance(p, dict):
                continue
            name = p.get("name") or ""
            ptype = p.get("type") or "string"
            bits = [f"{name}{'*' if p.get('required') else ''}"]
            label = str(p.get("label") or "").strip()
            if label:
                bits.append(f"「{label[:44]}」")
            bits.append(f":{ptype}")
            opts = p.get("options")
            if isinstance(opts, list) and opts:
                vals = [str(o.get("value")) for o in opts if isinstance(o, dict)][:16]
                bits.append("选项[" + "/".join(vals) + "]")
            if "defaultValue" in p and p.get("defaultValue") is not None and p.get("defaultValue") != "":
                dv = p.get("defaultValue")
                if isinstance(dv, str):
                    dvs = dv
                else:
                    try:
                        dvs = json.dumps(dv, ensure_ascii=False)
                    except Exception:
                        dvs = str(dv)
                bits.append("默认=" + dvs[:44])
            desc = str(p.get("description") or p.get("placeholder") or "").replace("\n", " ").strip()
            if desc:
                bits.append("说明=" + desc[:70])
            props.append(" ".join(bits))
        outs = []
        for o in a.get("outputs") or []:
            if isinstance(o, dict) and o.get("name"):
                ol = str(o.get("label") or "")
                outs.append(str(o.get("name")) + (f"({ol})" if ol else ""))
        desc = str(a.get("description") or "").replace("\n", " ")[:100]
        lines.append(f"- {atype} | {a.get('label','')} | {desc} | 参数: {'; '.join(props)} | 输出: {', '.join(outs)}")
    return "\n".join(lines)


def _extract_json(text: str) -> dict:
    s = str(text or "").strip()
    if s.startswith("```"):
        s = s.strip("`")
        if s.lower().startswith("json"):
            s = s[4:]
        s = s.strip()
    try:
        data = json.loads(s)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    start = s.find("{")
    end = s.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(s[start : end + 1])
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    raise AiError("ai_invalid_flow", f"AI 没有返回合法 JSON 流程：{s[:300]}")


def _probe_instruction_pages(instruction: str, current_workflow: Optional[dict] = None) -> list[dict]:
    """探测指令（以及待修复的当前流程）里出现的 http(s) 页面结构（只读；最多 2 个 URL；失败不影响生成）。"""
    try:
        from . import page_probe

        urls = page_probe.extract_urls(instruction, limit=2)
        if current_workflow:
            try:
                wf_text = json.dumps(current_workflow, ensure_ascii=False)
                for u in page_probe.extract_urls(wf_text, limit=2):
                    if u not in urls and len(urls) < 2:
                        urls.append(u)
            except Exception:
                pass
    except Exception:
        return []
    out: list[dict] = []
    for url in urls:
        try:
            res = page_probe.probe_page(url)
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "url": url, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        if res.get("ok") and res.get("snapshot"):
            out.append({"url": str(res.get("url") or url), "ok": True, "title": str(res.get("title") or ""), "snapshot": str(res.get("snapshot") or ""), "counts": res.get("counts") or {}})
        else:
            out.append({"url": url, "ok": False, "error": str(res.get("error") or "未知错误")[:240]})
    return out


def generate_workflow(
    instruction: str,
    activities: Optional[list[dict]] = None,
    current_workflow: Optional[dict] = None,
    inspect_page: bool = True,
) -> dict:
    instruction = str(instruction or "").strip()
    if not instruction:
        raise AiError("invalid_args", "请描述你想要的流程")
    catalog = _activity_catalog(activities or [])
    parts = [_SYSTEM_PROMPT]
    default_out = os.path.join(os.path.expanduser("~"), "Desktop", "DictaScript")
    parts.append("默认输出目录（用户未指定保存位置时使用绝对路径写到这里，不要写相对路径以免落到程序安装目录）：" + default_out)
    if catalog:
        parts.append("可用组件清单：\n" + catalog)
    if current_workflow:
        try:
            parts.append("当前流程（可在它基础上修改；如用户要求新建则忽略）：\n" + json.dumps(current_workflow, ensure_ascii=False)[:6000])
        except Exception:
            pass
    probed: list[dict] = _probe_instruction_pages(instruction, current_workflow) if inspect_page else []
    snapshots = [p for p in probed if p.get("ok")]
    if snapshots:
        parts.append(
            "目标网页实时快照（生成前用无头浏览器只读打开指令里的 URL 获得；未点击/未提交；只反映打开瞬间的页面，不含搜索后的动态结果页）：\n"
            + "\n\n".join(p["snapshot"] for p in snapshots)
        )
    failed = [p for p in probed if not p.get("ok")]
    if failed:
        parts.append(
            "注意：以下网址未能自动查看页面结构："
            + "；".join(f"{p.get('url')}（{p.get('error')}）" for p in failed)
            + "。生成时请使用稳健选择器，并在节点/日志中提醒用户核对实际页面。"
        )
    system = "\n\n".join(parts)
    def _is_truncated(r: dict) -> bool:
        fr = r.get("finishReason")
        # OpenAI-compatible servers normally use "length"; the current
        # DeepSeek endpoint returns numeric enum 6 for "length".
        if str(fr).lower() in ("length", "max_tokens", "max_output_tokens", "6"):
            return True
        usage = r.get("usage") or {}
        try:
            return int(usage.get("completion_tokens") or 0) >= int(r.get("_max_tokens") or 0) > 0
        except Exception:
            return False

    # Reasoning models spend part of max_tokens on hidden reasoning. 4096 was
    # exhausted before the JSON object was closed (finishReason=6, content
    # only 965 chars). Use a larger answer budget and retry once if cut off.
    flow = None
    last_res = None
    for budget in (8192, 16384):
        res = chat(instruction, system=system, temperature=0.1, timeout_sec=120,
                   max_tokens=budget, response_format={"type": "json_object"})
        res["_max_tokens"] = budget
        last_res = res
        if _is_truncated(res):
            if budget == 16384:
                raise AiError("ai_output_truncated", "AI 输出被截断：达到 max_tokens 上限，未能生成完整流程 JSON。可减少需求范围后重试。", {
                    "finishReason": res.get("finishReason"), "usage": res.get("usage") or {},
                    "contentPreview": str(res.get("content") or "")[:500],
                })
            continue
        try:
            flow = _extract_json(res["content"])
            break
        except AiError:
            if budget == 8192 and not (res.get("usage") or {}).get("completion_tokens"):
                continue
            raise
    if flow is None:
        raise AiError("ai_invalid_flow", "AI 没有返回可用的流程 JSON")
    res = last_res or res
    if not isinstance(flow.get("nodes"), list) or not isinstance(flow.get("edges"), list):
        raise AiError("ai_invalid_flow", "AI 返回的流程缺少 nodes / edges 数组", {"raw": res["content"][:800]})
    if not flow.get("name"):
        flow["name"] = "AI 生成的流程"
    flow.setdefault("description", "")
    flow.setdefault("variables", [])
    return {
        "flow": flow,
        "raw": res["content"],
        "model": res.get("model"),
        "usage": res.get("usage") or {},
        "elapsedMs": res.get("elapsedMs", 0),
        "pageSnapshots": [
            {"url": p.get("url"), "ok": bool(p.get("ok")), "title": p.get("title", ""), "counts": p.get("counts") or {}, "error": p.get("error", "")}
            for p in probed
        ],
    }
