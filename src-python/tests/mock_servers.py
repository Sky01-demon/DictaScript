"""本地 mock SMTP / IMAP 服务器（只用于测试与真机协议验证，不参与发布）。

支持本仓库 mailops.py 用到的最小命令集：
- SMTP: EHLO/HELO、MAIL FROM、RCPT TO、DATA、QUIT（不宣告 AUTH，客户端跳过登录）
- IMAP: CAPABILITY、LOGIN、SELECT、UID SEARCH（ALL / UNSEEN / SINCE 忽略）、UID FETCH（HEADER / 全文）、LOGOUT
"""
from __future__ import annotations

import email.policy
import re
import socket
import threading
from email.message import EmailMessage
from email.utils import formatdate, make_msgid


def make_mail(uid: int, subject: str, from_addr: str, to_addr: str, body: str = "正文", seen: bool = False, attachments: list[tuple[str, bytes]] | None = None):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_addr
    msg["To"] = to_addr
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="mock.local")
    msg.set_content(body)
    for name, data in attachments or []:
        msg.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    raw = msg.as_bytes(policy=email.policy.SMTP)
    return {"uid": int(uid), "flags": ["\\Seen"] if seen else [], "raw": raw}


def _readline(conn: socket.socket, buf: bytearray) -> bytes | None:
    while b"\n" not in buf:
        try:
            chunk = conn.recv(65536)
        except OSError:
            return None
        if not chunk:
            return None
        buf.extend(chunk)
    idx = buf.index(b"\n") + 1
    line = bytes(buf[:idx])
    del buf[:idx]
    return line


class MockSMTPServer:
    def __init__(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(5)
        self.messages: list[dict] = []
        self._stop = False
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._stop = True
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2)

    def _serve(self):
        while not self._stop:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            try:
                self._handle(conn)
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def _handle(self, conn: socket.socket):
        conn.sendall(b"220 mock-smtp ESMTP ready\r\n")
        buf = bytearray()
        mail_from = ""
        rcpts: list[str] = []
        in_data = False
        data_lines: list[bytes] = []
        while True:
            line = _readline(conn, buf)
            if line is None:
                return
            if in_data:
                if line == b".\r\n" or line == b".\n":
                    raw = b"".join(data_lines)
                    self.messages.append({"from": mail_from, "to": list(rcpts), "data": raw})
                    mail_from, rcpts, data_lines = "", [], []
                    in_data = False
                    conn.sendall(b"250 OK queued\r\n")
                else:
                    if line.startswith(b".."):
                        line = line[1:]
                    data_lines.append(line)
                continue
            text = line.decode("utf-8", "replace").strip()
            upper = text.upper()
            if upper.startswith("EHLO") or upper.startswith("HELO"):
                conn.sendall(b"250-mock-smtp\r\n250 SIZE 10485760\r\n")
            elif upper.startswith("MAIL FROM:"):
                mail_from = text.split(":", 1)[1].strip().strip("<>")
                conn.sendall(b"250 OK\r\n")
            elif upper.startswith("RCPT TO:"):
                rcpts.append(text.split(":", 1)[1].strip().strip("<>"))
                conn.sendall(b"250 OK\r\n")
            elif upper == "DATA":
                in_data = True
                conn.sendall(b"354 End data with <CR><LF>.<CR><LF>\r\n")
            elif upper.startswith("RSET"):
                mail_from, rcpts, data_lines = "", [], []
                conn.sendall(b"250 OK\r\n")
            elif upper.startswith("QUIT"):
                conn.sendall(b"221 Bye\r\n")
                return
            elif upper.startswith("NOOP"):
                conn.sendall(b"250 OK\r\n")
            else:
                conn.sendall(b"250 OK\r\n")


class MockIMAPServer:
    def __init__(self, messages: list[dict] | None = None) -> None:
        self.messages = sorted(messages or [], key=lambda m: m["uid"])
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(5)
        self._stop = False
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._stop = True
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2)

    def _serve(self):
        while not self._stop:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            try:
                self._handle(conn)
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    @staticmethod
    def _headers_only(raw: bytes) -> bytes:
        for sep in (b"\r\n\r\n", b"\n\n"):
            idx = raw.find(sep)
            if idx >= 0:
                return raw[: idx + len(sep)]
        return raw

    def _search(self, args: list[str]) -> list[dict]:
        tokens = [a.upper() for a in args]
        result = list(self.messages)
        if "UNSEEN" in tokens:
            result = [m for m in result if "\\Seen" not in m["flags"]]
        # SINCE 只做宽松处理：mock 邮件都很新，不需要过滤
        return result

    def _handle(self, conn: socket.socket):
        conn.sendall(b"* OK [CAPABILITY IMAP4rev1] Mock IMAP ready\r\n")
        buf = bytearray()
        while True:
            line = _readline(conn, buf)
            if line is None:
                return
            text = line.decode("utf-8", "replace").strip()
            if not text:
                continue
            parts = text.split(" ", 2)
            tag = parts[0]
            cmd = parts[1].upper() if len(parts) > 1 else ""
            rest = parts[2] if len(parts) > 2 else ""
            if cmd == "CAPABILITY":
                conn.sendall(b"* CAPABILITY IMAP4rev1\r\n" + tag.encode() + b" OK CAPABILITY completed\r\n")
            elif cmd == "LOGIN":
                conn.sendall(tag.encode() + b" OK LOGIN completed\r\n")
            elif cmd in ("SELECT", "EXAMINE"):
                n = len(self.messages)
                conn.sendall(
                    f"* {n} EXISTS\r\n* 0 RECENT\r\n* OK [UIDVALIDITY 1] UIDs valid\r\n".encode()
                    + tag.encode() + b" OK [READ-ONLY] SELECT completed\r\n"
                )
            elif cmd == "UID":
                sub = rest.split(" ", 1)
                subcmd = sub[0].upper() if sub else ""
                tail = sub[1] if len(sub) > 1 else ""
                if subcmd == "SEARCH":
                    args = [a for a in tail.split() if a]
                    found = self._search(args)
                    uids = " ".join(str(m["uid"]) for m in found)
                    conn.sendall(f"* SEARCH {uids}\r\n".encode() + tag.encode() + b" OK SEARCH completed\r\n")
                elif subcmd == "FETCH":
                    m_uid = re.match(r"(\d+)\s+(.*)", tail, re.S)
                    if not m_uid:
                        conn.sendall(tag.encode() + b" BAD FETCH\r\n")
                        continue
                    uid = int(m_uid.group(1))
                    spec = m_uid.group(2).strip()
                    msg = next((m for m in self.messages if m["uid"] == uid), None)
                    if msg is None:
                        conn.sendall(tag.encode() + b" OK FETCH completed\r\n")
                        continue
                    header_only = ("HEADER" in spec.upper()) and ("BODY.PEEK[]" not in spec.upper()) and ("BODY[]" not in spec.upper())
                    payload = self._headers_only(msg["raw"]) if header_only else msg["raw"]
                    flag_text = " ".join(msg["flags"])
                    key = "BODY[HEADER]" if header_only else "BODY[]"
                    head = f"* 1 FETCH (UID {uid} FLAGS ({flag_text}) {key} {{{len(payload)}}}\r\n".encode()
                    conn.sendall(head + payload + b")\r\n" + tag.encode() + b" OK FETCH completed\r\n")
                else:
                    conn.sendall(tag.encode() + b" BAD unknown UID command\r\n")
            elif cmd == "LOGOUT":
                conn.sendall(b"* BYE Mock IMAP closing\r\n" + tag.encode() + b" OK LOGOUT completed\r\n")
                return
            elif cmd in ("NOOP", "CLOSE", "CHECK"):
                conn.sendall(tag.encode() + b" OK\r\n")
            else:
                conn.sendall(tag.encode() + b" BAD unknown command\r\n")
