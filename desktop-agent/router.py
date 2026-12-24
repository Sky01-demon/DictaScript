"""Fast local command router — mirrors Opensky's two-tier idea.

Simple deterministic commands (scroll / open allowlisted app / type / key /
common hotkeys / wait) are handled entirely on-device: **no screenshot, no
vision model**.  Only requests that genuinely need to see the screen fall
through to the local VLM route.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from actions import ActionPlanError, OPEN_APPS, validate_action

# target aliases for app opening; values are canonical keys of OPEN_APPS
_APP_WORDS: dict[str, str] = {
    "计算器": "calc", "calculator": "calc", "calc": "calc",
    "记事本": "notepad", "notepad": "notepad",
    "字符映射表": "charmap", "字符映射": "charmap", "charmap": "charmap",
    "资源管理器": "explorer", "文件资源管理器": "explorer", "explorer": "explorer",
    "画图": "mspaint", "mspaint": "mspaint", "paint": "mspaint",
}
_HOTKEY_WORDS = {
    "复制": "ctrl+c", "粘贴": "ctrl+v", "全选": "ctrl+a", "保存": "ctrl+s", "撤销": "ctrl+z",
    "重做": "ctrl+y", "查找": "ctrl+f", "剪切": "ctrl+x", "显示桌面": "win+d",
    "copy": "ctrl+c", "paste": "ctrl+v", "select all": "ctrl+a", "save": "ctrl+s",
    "undo": "ctrl+z", "redo": "ctrl+y", "find": "ctrl+f", "cut": "ctrl+x", "show desktop": "win+d",
}
_SCROLL_WORDS = {
    "up": ["向上滚动", "往上滚动", "向上滚", "往上滚", "向上翻", "scroll up", "page up"],
    "down": ["向下滚动", "往下滚动", "向下滚", "往下滚", "向下翻", "scroll down", "page down"],
    "left": ["向左滚动", "往左滚动", "scroll left"],
    "right": ["向右滚动", "往右滚动", "scroll right"],
}
_KEY_WORDS = {
    "回车": "enter", "enter": "enter", "return": "enter",
    "esc": "esc", "escape": "esc", "取消键": "esc",
    "tab": "tab", "制表键": "tab", "退格": "backspace", "backspace": "backspace",
    "删除键": "delete", "delete": "delete", "空格": "space", "space": "space",
    "上": "up", "下": "down", "左": "left", "右": "right",
    "home": "home", "end": "end", "pageup": "pageup", "pagedown": "pagedown",
}
_STOP_WORDS = {"停止", "停", "取消", "stop", "cancel", "停一下", "别动了", "停下",
               "别动", "别发了", "不要动", "不要发了", "不用了", "暂停"}
_CONTINUOUS_EXIT_PHRASES = ("退出对话", "退出持续对话", "退出连续对话", "退出持续模式",
                             "停止聆听", "停止倾听", "结束持续对话", "结束聆听",
                             "关闭持续对话", "关闭持续模式", "停止连续聆听")
_WEBSITE_ALIASES: dict[str, str] = {
    "哔哩哔哩": "https://www.bilibili.com/", "哔哩": "https://www.bilibili.com/",
    "b站": "https://www.bilibili.com/", "bilibili": "https://www.bilibili.com/",
    "百度": "https://www.baidu.com/", "百度一下": "https://www.baidu.com/", "baidu": "https://www.baidu.com/",
    "知乎": "https://www.zhihu.com/", "zhihu": "https://www.zhihu.com/",
    "淘宝": "https://www.taobao.com/", "淘宝网": "https://www.taobao.com/", "taobao": "https://www.taobao.com/",
    "天猫": "https://www.tmall.com/", "tmall": "https://www.tmall.com/",
    "京东": "https://www.jd.com/", "京东商城": "https://www.jd.com/", "jd": "https://www.jd.com/",
    "微博": "https://weibo.com/", "weibo": "https://weibo.com/",
    "抖音": "https://www.douyin.com/", "douyin": "https://www.douyin.com/",
    "小红书": "https://www.xiaohongshu.com/", "xiaohongshu": "https://www.xiaohongshu.com/",
    "豆瓣": "https://www.douban.com/", "douban": "https://www.douban.com/",
    "腾讯视频": "https://v.qq.com/", "爱奇艺": "https://www.iqiyi.com/",
    "优酷": "https://www.youku.com/", "网易": "https://www.163.com/",
    "新浪": "https://www.sina.com.cn/", "搜狐": "https://www.sohu.com/",
    "必应": "https://www.bing.com/", "bing": "https://www.bing.com/",
    "谷歌": "https://www.google.com/", "google": "https://www.google.com/",
    "github": "https://github.com/", "deepseek": "https://chat.deepseek.com/",
    "拼多多": "https://www.pinduoduo.com/", "美团": "https://www.meituan.com/",
    "百度贴吧": "https://tieba.baidu.com/", "贴吧": "https://tieba.baidu.com/",
}
_WEBSITE_POLITE = ("现在请你", "现在请", "请你帮我", "请你", "请帮我", "帮我", "给我", "请", "麻烦你", "麻烦",
                    "你可以帮我", "你可以", "你能帮我", "你能", "能不能", "能否", "可以", "我想", "我要", "帮忙")
_WEBSITE_BROWSER = ("在浏览器中", "在浏览器里", "在浏览器", "用浏览器")
_WEBSITE_VERBS = ("打开", "访问", "浏览", "进入", "去", "open", "visit", "launch", "start")
_DOMAIN_RE = re.compile(r"^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}(?::\d+)?(?:[/?#].*)?$", re.I)


def _strip_leading_tokens(s: str, tokens: tuple[str, ...]) -> str:
    changed = True
    while changed and s:
        changed = False
        for tok in tokens:
            if s.casefold().startswith(tok.casefold()):
                s = s[len(tok):].lstrip()
                changed = True
                break
    return s


def parse_website_command(text: str) -> dict[str, str] | None:
    """Return {'url': ...} for an explicit 'open website' command; None otherwise.

    Deterministic local route: known site aliases (e.g. 哔哩哔哩/B站/bilibili)
    or explicit http(s)/domain targets are opened in the default browser without
    screenshot or model. Unknown app names still fall through to the normal
    route so existing behaviour is unchanged.
    """
    s = _clean(text)
    if not s:
        return None
    for _ in range(3):
        before = s
        s = _strip_leading_tokens(s, _WEBSITE_POLITE)
        for pref in _WEBSITE_BROWSER:
            if s.casefold().startswith(pref.casefold()):
                s = s[len(pref):].lstrip()
                break
        if s == before:
            break
    s = _strip_leading_tokens(s, _WEBSITE_POLITE)
    verb = next((v for v in _WEBSITE_VERBS if s.casefold().startswith(v.casefold())), "")
    if not verb:
        return None
    rest = s[len(verb):].lstrip()
    if rest.startswith("一下"):
        rest = rest[2:].lstrip()
    for pref in ("网站", "网页", "网址"):
        if rest.startswith(pref):
            rest = rest[len(pref):].lstrip()
            break
    rest = rest.strip().strip("「」“”\"'‘’<>《》 ")
    rest = re.sub(r"[。.!！?？,，]+$", "", rest).strip()
    changed = True
    while changed and rest:
        changed = False
        for suf in ("网站", "网页", "网页版", "官网", "首页", "主页", "页面", "网址", "吧", "啊", "呀", "谢谢", "一下", "看看"):
            if rest.endswith(suf) and len(rest) > len(suf):
                rest = rest[:-len(suf)].rstrip()
                changed = True
                break
        if changed:
            continue
        if rest.endswith("的") and len(rest) > 1:
            rest = rest[:-1].rstrip()
            changed = True
    if not rest:
        return None
    key = rest.replace(" ", "").casefold()
    if key in _WEBSITE_ALIASES:
        return {"url": _WEBSITE_ALIASES[key], "label": rest}
    low = rest.casefold()
    if low.startswith(("http://", "https://")):
        candidate = rest
    elif low.startswith("www.") or _DOMAIN_RE.match(rest):
        candidate = "https://" + rest
    else:
        return None
    if any(ch.isspace() for ch in candidate):
        return None
    try:
        p = urlsplit(candidate)
    except Exception:
        return None
    if p.scheme.lower() not in ("http", "https") or not p.hostname:
        return None
    return {"url": candidate, "label": rest}


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip()).strip("。.!！?？ ")


def is_stop_command(text: str) -> bool:
    return _clean(text).lower() in _STOP_WORDS


def is_continuous_exit_command(text: str) -> bool:
    """Local zero-model exit phrase for the continuous conversation mode."""
    t = re.sub(r"[\s，。.!！?？、]+", "", _clean(text)).lower()
    return bool(t) and any(k in t for k in _CONTINUOUS_EXIT_PHRASES)


_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000}
_CN_NUM_CHARS = "零〇一二两三四五六七八九十百千万"
_NUM_PAT = r"(\d+|[" + _CN_NUM_CHARS + r"]+)"


def _cn_or_int(s: str | None) -> int | None:
    """Parse ASCII digits or Chinese numerals (e.g. 二百/两/十五)."""
    if not s:
        return None
    text = str(s).strip()
    if text.isdigit():
        return int(text)
    total = 0
    section = 0
    number = 0
    seen = False
    for ch in text:
        if ch in _CN_DIGITS:
            number = _CN_DIGITS[ch]
            seen = True
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            seen = True
            if unit == 10000:
                section = (section + number) * unit
                total += section
                section = 0
                number = 0
            else:
                if number == 0:
                    number = 1
                section += number * unit
                number = 0
        else:
            return None
    return (total + section + number) if seen else None


def _parse_number(s: str | None, default: int) -> int:
    n = _cn_or_int(s)
    if n is None:
        return default
    return max(1, min(10, n))


def route_fast(text: str, cfg: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Return {'route':'fast','say':...,'actions':[...]} or None if vision is needed."""
    t = _clean(text)
    if not t:
        return None
    low = t.lower()

    def build(say: str, raw_actions: list[dict[str, Any]]) -> dict[str, Any] | None:
        try:
            actions = [validate_action(a, cfg or {}) for a in raw_actions]
        except ActionPlanError:
            return None
        return {"route": "fast", "say": say, "actions": actions}

    # 1) scroll: "向下滚动 3 格" / "scroll down 3" / "滚动到底"? only explicit patterns
    for direction, words in _SCROLL_WORDS.items():
        for w in words:
            pat = r"^(?:请|麻烦)?\s*" + re.escape(w) + r"(?:\s*" + _NUM_PAT + r")?(?:\s*(?:格|次|行|下))?\s*$"
            m = re.match(pat, low, flags=re.I)
            if m:
                amount = _parse_number(m.group(1), 3)
                return build(f"本地快捷指令：{direction}滚动 {amount} 格（未调用模型/截图）", [{"action": "scroll", "direction": direction, "amount": amount}])
    m = re.match(r"^(?:请)?(?:滚动|scroll)\s*" + _NUM_PAT + r"\s*(?:格|次|行)?$", low)
    if m:
        amount = _parse_number(m.group(1), 3)
        return build(f"本地快捷指令：向下滚动 {amount} 格（未调用模型/截图）", [{"action": "scroll", "direction": "down", "amount": amount}])

    # 2) open allowlisted app: "打开计算器" / "open calculator"
    # 1.5) explicit website opening (must be checked before the app whitelist):
    site = parse_website_command(t)
    if site:
        return build(f"本地快捷指令：打开网站 {site['url']}（默认浏览器，未调用模型/截图）",
                     [{"action": "open_url", "url": site["url"]}])
    m = re.match(r"^(?:请|麻烦)?\s*(?:打开|启动|开一下|open|launch|start)\s*(.+)$", t, flags=re.I)
    if m:
        target = _clean(m.group(1)).lower()
        # strip polite suffix / quotes
        target = target.strip("「」\"' ")
        app = _APP_WORDS.get(target)
        if app:
            return build(f"本地快捷指令：打开 {app}（未调用模型/截图）", [{"action": "open", "app": app}])
        # Unknown app → do NOT silently call a model that cannot open arbitrary apps; let caller explain.
        return None

    # 3) type text: "输入文字：xxx" / "type: xxx" / "输入 xxx"
    m = re.match(r"^(?:请)?(?:输入文字|输入文本|打字|输入|type)\s*[:：]?\s*(.+)$", t, flags=re.I)
    if m:
        content = m.group(1)
        # Avoid swallowing vision requests like "输入框在哪里"
        if content and len(content) <= 2000 and not re.match(r"^(框|栏|处|在哪|位置)", content):
            return build(f"本地快捷指令：输入 {len(content)} 个字符（未调用模型/截图）", [{"action": "type", "text": content}])

    # 4) single key: "按回车" / "按 Esc" / "press enter"
    m = re.match(r"^(?:请)?(?:按下?|按一下|press)\s*([a-z\u4e00-\u9fff]+)\s*$", low, flags=re.I)
    if m and m.group(1) in _KEY_WORDS:
        return build(f"本地快捷指令：按键 {_KEY_WORDS[m.group(1)]}（未调用模型/截图）", [{"action": "key", "keys": _KEY_WORDS[m.group(1)]}])

    # 5) named hotkeys / words: "复制" / "显示桌面" / "按 Ctrl+C" / "press ctrl+c"
    if low in _HOTKEY_WORDS:
        hk = _HOTKEY_WORDS[low]
        return build(f"本地快捷指令：快捷键 {hk}（未调用模型/截图）", [{"action": "hotkey", "keys": hk}])
    m = re.match(r"^(?:请)?(?:按下?|按一下|press)\s*((?:ctrl|alt|shift|win|cmd)\s*\+\s*[a-z0-9]+(?:\s*\+\s*[a-z0-9]+)?)$", low, flags=re.I)
    if m:
        hk = m.group(1).replace(" ", "")
        return build(f"本地快捷指令：快捷键 {hk}（未调用模型/截图）", [{"action": "hotkey", "keys": hk}])

    # 6) wait: "等待 1 秒" / "wait 500ms"
    m = re.match(r"^(?:请)?(?:等待|等一下|wait)\s*" + _NUM_PAT + r"\s*(毫秒|ms|秒|s)$", low)
    if m:
        n = _cn_or_int(m.group(1))
        if n is None:
            return None
        ms = n if m.group(2) in ("毫秒", "ms") else n * 1000
        ms = max(100, min(5000, ms))
        return build(f"本地快捷指令：等待 {ms} ms（未调用模型/截图）", [{"action": "wait", "ms": ms}])

    return None
