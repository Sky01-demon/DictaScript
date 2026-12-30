"""为 AI 生成流程提供「目标网页实时快照」。

背景：AI 凭记忆猜选择器（例如百度的 #kw/#su）在改版后的页面经常不存在或不可见；
生成前用无头浏览器打开指令里的网址，抓取当前可见的输入框/按钮/链接与正文摘要，
把真实 DOM 结构喂给模型，能显著提高真实网页任务的成功率。

注意：
- 只做只读页面观察；不提交表单、不点击、不登录；
- 需要登录/验证码的页面可能只看到登录页或风控页，此时如实把快照交给模型；
- 仅探测指令里出现的 http(s) URL（最多 2 个）。
"""
from __future__ import annotations

import glob
import ipaddress
import os
import re
import socket
from typing import Any
from urllib.parse import urlparse

_URL_RE = re.compile(r"https?://[^\s<>\"'，。；、）)】]+", re.I)


def _public_target(url: str) -> tuple[bool, str]:
    """Only allow public HTTP(S) targets for model-triggered page probes.

    Blocks loopback, RFC1918, link-local, CGNAT and other non-global addresses
    (both literal IPs and DNS answers) so a prompt cannot make the backend read
    local admin panels or cloud metadata and send the snapshot to a model.
    """
    try:
        p = urlparse(str(url or "").strip())
        if p.scheme not in ("http", "https") or not p.hostname:
            return False, "仅支持 http/https 公网网址"
        if p.username or p.password:
            return False, "网址不允许包含用户名或密码"
        host = p.hostname.rstrip(".").lower()
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".home.arpa")):
            return False, "不允许访问本机或内网主机"
        try:
            infos = socket.getaddrinfo(host, p.port or (443 if p.scheme == "https" else 80),
                                       type=socket.SOCK_STREAM)
        except Exception:
            return False, "无法解析目标主机"
        if not infos:
            return False, "无法解析目标主机"
        for info in infos:
            try:
                ip = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
            except ValueError:
                return False, "目标地址不合法"
            if not ip.is_global or ip.is_multicast:
                return False, "不允许访问本机、内网或保留地址"
        return True, ""
    except Exception:
        return False, "URL 不合法"


def extract_urls(text: str, limit: int = 2) -> list[str]:
    """从自然语言指令里提取 http(s) URL（去掉尾部标点，去重，限制数量）。"""
    out: list[str] = []
    for m in _URL_RE.finditer(str(text or "")):
        url = m.group(0).rstrip(".,;:!?，。；：！？）)]】>")
        if not url:
            continue
        try:
            p = urlparse(url)
            if p.scheme not in ("http", "https") or not p.netloc:
                continue
        except Exception:
            continue
        if url not in out:
            out.append(url)
        if len(out) >= max(1, int(limit)):
            break
    return out


def _browser_executable() -> str:
    """复用 browser.py 的解析规则：环境变量 > Playwright 缓存 Chromium > 系统 Edge/Chrome。"""
    try:
        from . import browser as bmod

        override = os.environ.get("RPA_BROWSER_EXECUTABLE") or os.environ.get("RPA_BROWSER_PATH")
        if override and os.path.isfile(override):
            return override
        exe = bmod._cached_chromium()
        if exe:
            return exe
        sysb = bmod._system_browsers()
        if sysb.get("edge"):
            return sysb["edge"]
        if sysb.get("chrome"):
            return sysb["chrome"]
    except Exception:
        pass
    hits = []
    from .platform_utils import IS_MACOS, get_local_data_root
    local = get_local_data_root()
    roots = [os.path.join(local, "ms-playwright"), os.path.join(os.path.expanduser("~"), ".cache", "ms-playwright")]
    if IS_MACOS:
        roots.append(os.path.join(os.path.expanduser("~"), "Library", "Caches", "ms-playwright"))
    for root in roots:
        hits += glob.glob(os.path.join(root, "chromium-*", "chrome-win64", "chrome.exe"))
        hits += glob.glob(os.path.join(root, "chromium-*", "chrome-win", "chrome.exe"))
        if IS_MACOS:
            hits += glob.glob(os.path.join(root, "chromium-*", "chrome-mac*", "Chromium.app", "Contents", "MacOS", "Chromium"))
    hits.sort(reverse=True)
    return hits[0] if hits else ""


_SNAPSHOT_JS = r"""() => {
  const clean = (s) => String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
  const visible = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 2 && r.height > 2 && s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0' && r.bottom > 0 && r.top < innerHeight;
  };
  const cssEscape = (v) => String(v).replace(/\\/g, '\\\\').replace(/"/g, '\\"');
  const uniq = (sel) => { try { return document.querySelectorAll(sel).length === 1; } catch (e) { return false; } };
  const cssFor = (el) => {
    const tag = el.tagName.toLowerCase();
    if (el.id && /^[A-Za-z_][\w-]*$/.test(el.id) && uniq('#' + el.id)) return '#' + el.id;
    const name = el.getAttribute('name');
    if (name && uniq(tag + '[name="' + cssEscape(name) + '"]')) return tag + '[name="' + cssEscape(name) + '"]';
    const ph = el.getAttribute('placeholder');
    if (ph && uniq(tag + '[placeholder="' + cssEscape(ph) + '"]')) return tag + '[placeholder="' + cssEscape(ph) + '"]';
    return null;
  };
  const inputs = [];
  for (const el of Array.from(document.querySelectorAll('input, textarea, select, [contenteditable="true"]')).filter(visible)) {
    const tag = el.tagName.toLowerCase();
    const type = el.getAttribute('type') || (tag === 'textarea' ? 'textarea' : tag);
    if (tag === 'input' && type === 'hidden') continue;
    inputs.push({
      tag, type, id: el.id || '', name: el.getAttribute('name') || '',
      placeholder: clean(el.getAttribute('placeholder')).slice(0, 60),
      aria: clean(el.getAttribute('aria-label')).slice(0, 40),
      text: clean(el.innerText || (el.value && type !== 'password' ? el.value : '') || el.getAttribute('title')).slice(0, 40),
      css: cssFor(el),
    });
    if (inputs.length >= 20) break;
  }
  const primary = [];
  const links = [];
  for (const el of Array.from(document.querySelectorAll('button, [role="button"], input[type="submit"], [onclick]'))) {
    if (!visible(el)) continue;
    const text = clean(el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('title')).slice(0, 40);
    if (!text) continue;
    primary.push({tag: el.tagName.toLowerCase(), text, id: el.id || '', css: cssFor(el)});
    if (primary.length >= 25) break;
  }
  for (const el of Array.from(document.querySelectorAll('a[href]'))) {
    if (!visible(el)) continue;
    const text = clean(el.innerText || el.getAttribute('aria-label') || el.getAttribute('title')).slice(0, 40);
    if (!text) continue;
    let href = ''; try { href = el.getAttribute('href') || ''; } catch (e) {}
    links.push({tag: 'a', text, id: el.id || '', css: cssFor(el), href: href.slice(0, 90)});
    if (links.length >= 30) break;
  }
  const heads = Array.from(document.querySelectorAll('h1,h2,h3')).filter(visible).slice(0, 8).map(e => clean(e.innerText).slice(0, 60)).filter(Boolean);
  const active = document.activeElement ? (document.activeElement.tagName || '') : '';
  return {
    url: location.href, title: document.title || '', text: clean(document.body.innerText).slice(0, 450),
    inputs, primary, links, heads, active,
  };
}"""


def format_snapshot(info: dict, max_chars: int = 6500) -> str:
    """把探测结果格式化为紧凑的、可直接放进提示词的中文快照。"""
    lines: list[str] = []
    lines.append(f"[网页实时快照] url={info.get('url', '')} | title={info.get('title', '')}")
    lines.append("可见输入控件（优先用 css 选择器；没有 css 的可用 selectorType=text + 可见文本/占位符）:")
    for x in (info.get("inputs") or [])[:20]:
        bits = [f"<{x.get('tag')}>", f"type={x.get('type', '')}"]
        if x.get("id"):
            bits.append(f"id={x.get('id')!r}")
        if x.get("name"):
            bits.append(f"name={x.get('name')!r}")
        if x.get("placeholder"):
            bits.append(f"placeholder={x.get('placeholder')!r}")
        if x.get("aria"):
            bits.append(f"aria-label={x.get('aria')!r}")
        bits.append(f"css={x.get('css')!r}" if x.get("css") else "css=null")
        lines.append("- " + " ".join(bits))
    if not info.get("inputs"):
        lines.append("- （没有可见输入框）")
    lines.append("可见按钮（优先使用，css 选择器可直接填 selectorType=css）:")
    for x in (info.get("primary") or [])[:20]:
        bits = [f"<{x.get('tag')}>", f"text={x.get('text')!r}"]
        if x.get("id"):
            bits.append(f"id={x.get('id')!r}")
        bits.append(f"css={x.get('css')!r}" if x.get("css") else "css=null")
        lines.append("- " + " ".join(bits))
    if not info.get("primary"):
        lines.append("- （没有可见按钮；若是搜索框，可考虑输入后按回车/提交表单）")
    lines.append("可见链接（前 20，必要时可用 css 或 text 选择器）:")
    for x in (info.get("links") or [])[:20]:
        bits = [f"text={x.get('text')!r}"]
        bits.append(f"css={x.get('css')!r}" if x.get("css") else "css=null")
        if x.get("href"):
            bits.append(f"href={x.get('href')!r}")
        lines.append("- " + " ".join(bits))
    if info.get("heads"):
        lines.append("标题/小标题: " + " | ".join(info["heads"]))
    if info.get("text"):
        lines.append("正文摘要（不可当控件选择器）: " + info["text"][:350])
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[: max_chars - 20] + "\n…（快照过长已截断）"
    return text


def probe_page(url: str, timeout_ms: int = 25000, wait_ms: int = 1400, max_chars: int = 6500) -> dict:
    """用无头 Chromium 只读打开 url 并返回页面快照；失败返回 {ok: False, error}。

    只做观察（goto + 读取 DOM），不点击、不填表、不提交。
    """
    result: dict[str, Any] = {"ok": False, "url": url}
    safe, reason = _public_target(url)
    if not safe:
        result["error"] = reason
        return result
    exe = _browser_executable()
    if not exe:
        result["error"] = "找不到可用的 Chromium/Edge/Chrome（无法获取网页快照）"
        return result
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=exe, headless=True)
            try:
                ctx = browser.new_context(viewport={"width": 1440, "height": 1000}, locale="zh-CN")
                page = ctx.new_page()
                def _guard(route):
                    target = route.request.url
                    if target.startswith(("data:", "blob:")):
                        route.continue_()
                        return
                    ok, _ = _public_target(target)
                    route.continue_() if ok else route.abort()
                page.route("**/*", _guard)
                page.goto(url, wait_until="domcontentloaded", timeout=int(timeout_ms))
                try:
                    page.wait_for_timeout(int(wait_ms))
                except Exception:
                    pass
                info = page.evaluate(_SNAPSHOT_JS)
                final_url = str(info.get("url") or url)
                final_ok, final_reason = _public_target(final_url)
                if not final_ok:
                    result["error"] = "页面跳转到不允许的目标：" + final_reason
                    return result
                result.update({
                    "ok": True,
                    "url": final_url,
                    "title": str(info.get("title") or ""),
                    "snapshot": format_snapshot(info, max_chars=max_chars),
                    "counts": {"inputs": len(info.get("inputs") or []), "buttons": len(info.get("primary") or []), "links": len(info.get("links") or [])},
                })
                return result
            finally:
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {str(exc).splitlines()[0][:240] if str(exc) else ''}"
        return result
