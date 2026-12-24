"""邮件自动化：SMTP 发送 / IMAP 收取 / 附件下载（纯 Python 标准库）。

与 Electron 版 electron/mail-manager.ts 同语义、同返回字段：
- send → { messageId, accepted, rejected }
- receive → { messages: [{uid, subject, from, to, date, seen, attachments:[{name,size}]}], count }
- attachments → { files, count }

实现取舍：
- 不引入第三方邮件库，release 运行时就少两个大依赖；
- IMAP 支持 UNSEEN / SINCE 走服务端搜索，主题/发件人关键字在客户端过滤——
  这样中文关键字不依赖 IMAP 服务器的 CHARSET 支持，行为更稳定（最多扫描 200 封）；
- 收取时先取 HEADER 过滤、命中后再取全文解析附件，避免把整个邮箱都下载下来。
"""
from __future__ import annotations

import base64
import email
import imaplib
import mimetypes
import os
import re
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import formatdate, getaddresses, make_msgid, parsedate_to_datetime


class MailError(Exception):
    def __init__(self, code: str, message: str, data=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def _split_paths(raw) -> list[str]:
    return [s.strip().strip('"') for s in re.split(r"[;\n\r]+", str(raw or "")) if s.strip()]


def _split_addrs(raw) -> list[str]:
    return [s.strip() for s in re.split(r"[;,\n\r]+", str(raw or "")) if s.strip()]


def _decode_header_text(value) -> str:
    try:
        return str(make_header(decode_header(str(value or ""))))
    except Exception:
        return str(value or "")


def _addr_list(header_value) -> str:
    out: list[str] = []
    try:
        for name, addr in getaddresses([str(header_value or "")]):
            nm = _decode_header_text(name).strip()
            addr = str(addr or "").strip()
            if nm and addr:
                out.append(f"{nm} <{addr}>")
            elif addr:
                out.append(addr)
            elif nm:
                out.append(nm)
    except Exception:
        pass
    return ", ".join(out)


def _date_iso(value) -> str:
    try:
        dt = parsedate_to_datetime(str(value or ""))
        if dt is None:
            return ""
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    except Exception:
        return ""


def _mailbox_arg(folder: str) -> str:
    f = str(folder or "INBOX")
    if re.fullmatch(r"[A-Za-z0-9._/\-]+", f):
        return f
    return '"' + f.replace("\\", "\\\\").replace('"', '\\"') + '"'


# ==================== SMTP 发送 ====================
def _smtp_connect(host: str, port: int, secure: bool, timeout: int):
    ctx = ssl.create_default_context()
    if secure:
        return smtplib.SMTP_SSL(host, port, timeout=timeout, context=ctx)
    srv = smtplib.SMTP(host, port, timeout=timeout)
    srv.ehlo_or_helo_if_needed()
    feats = srv.esmtp_features or {}
    if "starttls" in feats:
        srv.starttls(context=ctx)
        srv.ehlo()
    return srv


def send_mail(opts: dict | None = None) -> dict:
    opts = opts or {}
    host = str(opts.get("host") or "").strip()
    user = str(opts.get("user") or "").strip()
    password = str(opts.get("password") or "")
    if not host or not user or not password:
        raise MailError("invalid_args", "SMTP 参数不完整：需要 服务器地址 / 账号 / 密码或授权码")
    to_addrs = _split_addrs(opts.get("to"))
    if not to_addrs:
        raise MailError("invalid_args", "缺少收件人（to）")
    cc_addrs = _split_addrs(opts.get("cc"))
    bcc_addrs = _split_addrs(opts.get("bcc"))
    try:
        port = int(opts.get("port") or 0) or (587 if opts.get("secure") is False else 465)
    except Exception:
        port = 465
    secure = (port == 465) if opts.get("secure") is None else bool(opts.get("secure"))
    try:
        timeout = max(5, int(float(opts.get("timeoutSec") or 30)))
    except Exception:
        timeout = 30
    from_addr = str(opts.get("from") or user).strip()
    subject = str(opts.get("subject") or "")
    text = opts.get("text")
    html = opts.get("html")

    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = ", ".join(to_addrs)
    if cc_addrs:
        msg["Cc"] = ", ".join(cc_addrs)
    if bcc_addrs:
        msg["Bcc"] = ", ".join(bcc_addrs)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid()

    if html is not None and (text is None or str(text) == ""):
        msg.set_content(str(html), subtype="html")
    else:
        msg.set_content(str(text if text is not None else ""))
        if html is not None:
            msg.add_alternative(str(html), subtype="html")

    for path in _split_paths(opts.get("attachments")):
        if not os.path.isfile(path):
            raise MailError("attachment_missing", f"附件不存在：{path}")
        ctype, _enc = mimetypes.guess_type(path)
        maintype, subtype = ((ctype or "application/octet-stream").split("/", 1) + ["octet-stream"])[:2]
        with open(path, "rb") as fh:
            data = fh.read()
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=os.path.basename(path))

    recipients = to_addrs + cc_addrs + bcc_addrs
    server = None
    try:
        server = _smtp_connect(host, port, secure, timeout)
        feats = server.esmtp_features or {}
        if feats.get("auth") or "auth" in feats:
            try:
                server.login(user, password)
            except smtplib.SMTPAuthenticationError as exc:
                raise MailError("smtp_auth_failed", f"SMTP 登录失败：{exc.smtp_error or exc}")
        refused = server.send_message(msg, from_addr=from_addr, to_addrs=recipients) or {}
        accepted = [r for r in recipients if r not in refused]
        rejected = [str(k) for k in refused.keys()]
        return {"messageId": str(msg["Message-ID"]), "accepted": accepted, "rejected": rejected}
    except MailError:
        raise
    except (smtplib.SMTPException, OSError, ssl.SSLError) as exc:
        raise MailError("smtp_failed", f"SMTP 发送失败：{exc}")
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:
                try:
                    server.close()
                except Exception:
                    pass


# ==================== IMAP 收取 / 附件 ====================
def _imap_connect(opts: dict):
    host = str(opts.get("host") or "").strip()
    user = str(opts.get("user") or "").strip()
    password = str(opts.get("password") or "")
    if not host or not user or not password:
        raise MailError("invalid_args", "IMAP 参数不完整：需要 服务器地址 / 账号 / 密码或授权码")
    try:
        port = int(opts.get("port") or 0) or (143 if opts.get("secure") is False else 993)
    except Exception:
        port = 993
    secure = (port == 993) if opts.get("secure") is None else bool(opts.get("secure"))
    try:
        timeout = max(5, int(float(opts.get("timeoutSec") or 30)))
    except Exception:
        timeout = 30
    ctx = ssl.create_default_context()
    try:
        if secure:
            imap = imaplib.IMAP4_SSL(host, port, timeout=timeout, ssl_context=ctx)
        else:
            imap = imaplib.IMAP4(host, port, timeout=timeout)
            try:
                caps = " ".join(c.decode("ascii", "ignore") if isinstance(c, bytes) else str(c) for c in (imap.capabilities or ()))
                if "STARTTLS" in caps.upper():
                    imap.starttls(ssl_context=ctx)
            except Exception:
                pass
        try:
            imap.login(user, password)
        except imaplib.IMAP4.error as exc:
            raise MailError("imap_auth_failed", f"IMAP 登录失败：{exc}")
        return imap
    except MailError:
        raise
    except (imaplib.IMAP4.error, OSError, ssl.SSLError) as exc:
        raise MailError("imap_failed", f"IMAP 连接失败：{exc}")


def _imap_close(imap) -> None:
    if imap is None:
        return
    try:
        imap.logout()
    except Exception:
        try:
            imap.close()
        except Exception:
            pass


def _imap_select(imap, folder: str) -> None:
    try:
        typ, data = imap.select(_mailbox_arg(folder), readonly=True)
    except imaplib.IMAP4.error as exc:
        raise MailError("imap_select_failed", f"打开邮件文件夹失败（{folder}）：{exc}")
    if typ != "OK":
        detail = b" ".join(x for x in (data or []) if isinstance(x, bytes)).decode("utf-8", "replace")
        raise MailError("imap_select_failed", f"打开邮件文件夹失败（{folder}）：{detail or typ}")


def _imap_search_uids(imap, criteria: list[str]) -> list[int]:
    try:
        if criteria:
            typ, data = imap.uid("SEARCH", None, *criteria)
        else:
            typ, data = imap.uid("SEARCH", None, "ALL")
    except imaplib.IMAP4.error as exc:
        raise MailError("imap_search_failed", f"IMAP 搜索失败：{exc}")
    if typ != "OK":
        return []
    raw = b" ".join(x for x in (data or []) if isinstance(x, bytes))
    return [int(x) for x in raw.split() if x.isdigit()]


def _fetch_one(imap, uid: int, header_only: bool) -> dict | None:
    spec = "(BODY.PEEK[HEADER] FLAGS UID)" if header_only else "(BODY.PEEK[] FLAGS UID)"
    try:
        typ, data = imap.uid("FETCH", str(uid), spec)
    except imaplib.IMAP4.error as exc:
        raise MailError("imap_fetch_failed", f"读取邮件失败（uid={uid}）：{exc}")
    if typ != "OK" or not data:
        return None
    raw = b""
    flags: set[str] = set()
    uid_out = uid
    for item in data:
        meta = ""
        if isinstance(item, tuple):
            head, body = item[0], item[1]
            meta = head.decode("utf-8", "replace") if isinstance(head, bytes) else str(head)
            if isinstance(body, bytes):
                raw += body
            elif isinstance(body, str):
                raw += body.encode("utf-8", "replace")
        elif isinstance(item, bytes):
            meta = item.decode("utf-8", "replace")
        else:
            meta = str(item)
        flags.update(re.findall(r"\\[A-Za-z]+", meta))
        m = re.search(r"\bUID\s+(\d+)", meta)
        if m:
            uid_out = int(m.group(1))
    if not raw:
        return None
    return {"raw": raw, "flags": flags, "uid": uid_out}


def _parse_attachments(msg) -> list[dict]:
    out: list[dict] = []
    try:
        for part in msg.walk():
            if part.is_multipart():
                continue
            fn = part.get_filename()
            if not fn:
                continue
            name = _decode_header_text(fn)
            try:
                size = len(part.get_payload(decode=True) or b"")
            except Exception:
                size = 0
            out.append({"name": name, "size": size})
    except Exception:
        pass
    return out


def receive_mail(opts: dict | None = None) -> dict:
    opts = opts or {}
    folder = str(opts.get("folder") or "INBOX")
    try:
        limit = min(50, max(1, int(float(opts.get("limit") or 10))))
    except Exception:
        limit = 10
    try:
        since_days = max(0, int(float(opts.get("sinceDays") or 0)))
    except Exception:
        since_days = 0
    unread_only = opts.get("unreadOnly") is True
    subj_filter = str(opts.get("subjectContains") or "").strip().lower()
    from_filter = str(opts.get("fromContains") or "").strip().lower()

    criteria: list[str] = []
    if unread_only:
        criteria.append("UNSEEN")
    if since_days > 0:
        since = datetime.now() - timedelta(days=since_days)
        criteria += ["SINCE", since.strftime("%d-%b-%Y")]

    imap = _imap_connect(opts)
    try:
        _imap_select(imap, folder)
        uids = sorted(set(_imap_search_uids(imap, criteria)))
        messages: list[dict] = []
        scanned = 0
        for uid in reversed(uids):
            if len(messages) >= limit or scanned >= 200:
                break
            scanned += 1
            hdr = _fetch_one(imap, uid, header_only=True)
            if not hdr:
                continue
            msg = email.message_from_bytes(hdr["raw"])
            subject = _decode_header_text(msg.get("Subject")) or "(无主题)"
            from_s = _addr_list(msg.get("From"))
            to_s = _addr_list(msg.get("To"))
            if subj_filter and subj_filter not in subject.lower():
                continue
            if from_filter and from_filter not in from_s.lower():
                continue
            attachments: list[dict] = []
            full = _fetch_one(imap, uid, header_only=False)
            if full:
                attachments = _parse_attachments(email.message_from_bytes(full["raw"]))
                hdr["flags"] = hdr["flags"] | full["flags"]
            messages.append({
                "uid": int(hdr["uid"]),
                "subject": subject,
                "from": from_s,
                "to": to_s,
                "date": _date_iso(msg.get("Date")),
                "seen": "\\Seen" in hdr["flags"],
                "attachments": attachments,
            })
        messages.sort(key=lambda m: m["uid"], reverse=True)
        return {"messages": messages, "count": len(messages)}
    finally:
        _imap_close(imap)


def _safe_filename(name: str, fallback: str) -> str:
    base = os.path.basename(str(name or "").replace("\\", "/"))
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip().strip(".")
    return base or fallback


def download_attachments(opts: dict | None = None) -> dict:
    opts = opts or {}
    save_dir = str(opts.get("saveDir") or "").strip()
    if not save_dir:
        raise MailError("invalid_args", "缺少附件保存目录")
    folder = str(opts.get("folder") or "INBOX")
    try:
        target_uid = int(float(opts.get("uid") or 0))
    except Exception:
        target_uid = 0
    subj_filter = str(opts.get("subjectContains") or "").strip().lower()
    os.makedirs(save_dir, exist_ok=True)

    imap = _imap_connect(opts)
    try:
        _imap_select(imap, folder)
        if not target_uid:
            uids = sorted(set(_imap_search_uids(imap, [])), reverse=True)
            scanned = 0
            for uid in uids:
                if scanned >= 200:
                    break
                scanned += 1
                hdr = _fetch_one(imap, uid, header_only=True)
                if not hdr:
                    continue
                msg = email.message_from_bytes(hdr["raw"])
                subject = _decode_header_text(msg.get("Subject"))
                if subj_filter and subj_filter not in subject.lower():
                    continue
                target_uid = uid
                break
            if not target_uid:
                raise MailError("mail_not_found", f"没找到匹配的邮件（主题包含「{opts.get('subjectContains') or '任意'}」）")
        full = _fetch_one(imap, target_uid, header_only=False)
        if not full:
            raise MailError("mail_not_found", f"邮件 {target_uid} 不存在或已删除")
        msg = email.message_from_bytes(full["raw"])
        files: list[str] = []
        used: set[str] = set()
        idx = 0
        for part in msg.walk():
            if part.is_multipart():
                continue
            fn = part.get_filename()
            if not fn:
                continue
            idx += 1
            name = _safe_filename(_decode_header_text(fn), f"attachment_{idx}")
            final = name
            n = 2
            stem, ext = os.path.splitext(name)
            while final.lower() in used:
                final = f"{stem}_{n}{ext}"
                n += 1
            used.add(final.lower())
            data = part.get_payload(decode=True) or b""
            out = os.path.join(save_dir, final)
            with open(out, "wb") as fh:
                fh.write(data)
            files.append(out)
        return {"files": files, "count": len(files)}
    finally:
        _imap_close(imap)
