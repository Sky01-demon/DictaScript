"""数据库自动化：连接 / 执行 SQL / 断开（Python 实现，替代 Electron db-manager.ts）。

支持 mysql / postgres / mssql / sqlite：
- sqlite 用标准库 sqlite3（零依赖，release 可直接用）；
- mysql 用 pymysql、postgres 用 pg8000、mssql 用 python-tds —— 三个都是纯 Python 驱动，
  Nuitka 打包无需编译原生扩展；未安装时给出「驱动未安装」的明确报错。
统一语义与旧版一致：参数占位符写 `?`（sqlite 原生；其余自动翻译成 `%s`）；
SELECT 返回 {rows, rowCount}，非查询返回 {rowCount, affected}。
"""
from __future__ import annotations

import base64
import datetime as _dt
import decimal
import os
import re
import sqlite3
import threading
from typing import Any

_SUPPORTED = ("mysql", "postgres", "mssql", "sqlite")

_conns: dict[str, dict] = {}
_next_handle = 1
_lock = threading.RLock()


class DbError(Exception):
    def __init__(self, code: str, message: str, data: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


_PG_DOLLAR_TAG = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$")


def translate_placeholders(db_type: str, sql_text: str) -> str:
    """把统一占位符 `?` 翻成驱动写法（跳过字符串、注释、美元引用与 JSON 多字符运算符里的问号）。"""
    t = str(db_type or "sqlite").lower()
    if t == "sqlite":
        return str(sql_text or "")
    out: list[str] = []
    quote: str | None = None
    s = str(sql_text or "")
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if quote is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(s[i + 1])
                i += 2
                continue
            if ch == quote:
                if i + 1 < n and s[i + 1] == quote:
                    out.append(s[i + 1])
                    i += 2
                    continue
                quote = None
        else:
            if ch in ("'", '"', "`"):
                quote = ch
                out.append(ch)
            elif ch == "-" and i + 1 < n and s[i + 1] == "-":
                end = s.find("\n", i + 2)
                if end == -1:
                    out.append(s[i:])
                    i = n
                    continue
                out.append(s[i:end])
                i = end
                continue
            elif ch == "/" and i + 1 < n and s[i + 1] == "*":
                end = s.find("*/", i + 2)
                if end == -1:
                    out.append(s[i:])
                    i = n
                    continue
                out.append(s[i:end + 2])
                i = end + 2
                continue
            elif t == "postgres" and ch == "$":
                m = _PG_DOLLAR_TAG.match(s, i)
                if m:
                    tag = m.group(0)
                    close = s.find(tag, m.end())
                    stop = n if close == -1 else close + len(tag)
                    out.append(s[i:stop])
                    i = stop
                    continue
                out.append(ch)
            elif ch == "?" and i + 1 < n and s[i + 1] in ("|", "&"):
                out.append(s[i:i + 2])
                i += 2
                continue
            elif ch == "?":
                out.append("%s")
            else:
                out.append(ch)
        i += 1
    return "".join(out)


def is_query_sql(sql_text: str) -> bool:
    return bool(re.match(r"^\s*(select|with|show|pragma|describe|desc|explain)\b", str(sql_text or ""), re.I))


def _jsonable(v: Any) -> Any:
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, decimal.Decimal):
        return str(v)
    if isinstance(v, (_dt.datetime, _dt.date, _dt.time)):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray, memoryview)):
        raw = bytes(v)
        try:
            return raw.decode("utf-8")
        except Exception:
            return "base64:" + base64.b64encode(raw).decode("ascii")
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    return str(v)


def _connect_sqlite(cfg: dict, timeout: int):
    path = str(cfg.get("filePath") or "").strip().strip('"')
    if not path:
        raise DbError("invalid_args", "SQLite 需要填写数据库文件路径")
    file = os.path.abspath(path)
    parent = os.path.dirname(file)
    if parent:
        os.makedirs(parent, exist_ok=True)
    try:
        conn = sqlite3.connect(file, timeout=timeout, check_same_thread=False)
        return conn
    except Exception as exc:  # noqa: BLE001
        raise DbError("db_connect_failed", f"SQLite 打开失败（{file}）：{exc}")


def _connect_mysql(cfg: dict, timeout: int):
    try:
        import pymysql  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise DbError("driver_missing", f"数据库驱动 pymysql 未安装：{exc}")
    try:
        return pymysql.connect(
            host=str(cfg.get("host") or "127.0.0.1"),
            port=int(cfg.get("port") or 3306),
            user=str(cfg.get("user") or ""),
            password=str(cfg.get("password") or ""),
            database=str(cfg.get("database") or "") or None,
            connect_timeout=timeout,
            charset="utf8mb4",
            autocommit=True,
        )
    except Exception as exc:  # noqa: BLE001
        raise DbError("db_connect_failed", f"MySQL 连接失败：{exc}")


def _connect_postgres(cfg: dict, timeout: int):
    try:
        from pg8000 import dbapi as pgdb  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise DbError("driver_missing", f"数据库驱动 pg8000 未安装：{exc}")
    try:
        return pgdb.connect(
            user=str(cfg.get("user") or ""),
            password=str(cfg.get("password") or ""),
            host=str(cfg.get("host") or "127.0.0.1"),
            port=int(cfg.get("port") or 5432),
            database=str(cfg.get("database") or "") or None,
            timeout=timeout,
        )
    except Exception as exc:  # noqa: BLE001
        raise DbError("db_connect_failed", f"PostgreSQL 连接失败：{exc}")


def _connect_mssql(cfg: dict, timeout: int):
    try:
        import pytds  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise DbError("driver_missing", f"数据库驱动 python-tds 未安装：{exc}")
    try:
        return pytds.connect(
            server=str(cfg.get("host") or "127.0.0.1"),
            port=int(cfg.get("port") or 1433),
            user=str(cfg.get("user") or ""),
            password=str(cfg.get("password") or ""),
            database=str(cfg.get("database") or "") or None,
            login_timeout=timeout,
            timeout=max(timeout, 30),
            autocommit=True,
        )
    except Exception as exc:  # noqa: BLE001
        raise DbError("db_connect_failed", f"SQL Server 连接失败：{exc}")


def connect(cfg: dict | None = None) -> dict:
    global _next_handle
    cfg = cfg or {}
    db_type = str(cfg.get("type") or "").lower()
    if db_type not in _SUPPORTED:
        raise DbError("invalid_args", f"不支持的数据库类型：{cfg.get('type')}（可选 mysql / postgres / mssql / sqlite）")
    try:
        timeout = max(1, min(300, int(float(cfg.get("timeoutSec") or 15))))
    except Exception:
        timeout = 15
    if db_type == "sqlite":
        conn = _connect_sqlite(cfg, timeout)
    elif db_type == "mysql":
        conn = _connect_mysql(cfg, timeout)
    elif db_type == "postgres":
        conn = _connect_postgres(cfg, timeout)
    else:
        conn = _connect_mssql(cfg, timeout)
    with _lock:
        handle = f"db_{_next_handle}"
        _next_handle += 1
        _conns[handle] = {"type": db_type, "conn": conn}
    return {"handle": handle}


def _entry(handle: str) -> dict:
    h = str(handle or "").strip()
    entry = _conns.get(h)
    if entry is None:
        raise DbError("db_not_found", f"数据库连接不存在或已关闭（{h}）：请先执行「连接数据库」")
    return entry


def query(handle: str, sql_text: str, params: list | None = None) -> dict:
    sql = str(sql_text or "")
    values = list(params or [])
    with _lock:
        entry = _entry(handle)
        db_type = entry["type"]
        conn = entry["conn"]
        text = translate_placeholders(db_type, sql)
        try:
            cur = conn.cursor()
            try:
                if values:
                    cur.execute(text, tuple(values))
                else:
                    cur.execute(text)
                desc = cur.description
                if desc is not None:
                    cols = [str(d[0]) for d in desc]
                    raw_rows = cur.fetchall() or []
                    rows = []
                    for r in raw_rows:
                        if isinstance(r, dict):
                            rows.append({str(k): _jsonable(v) for k, v in r.items()})
                        else:
                            rows.append({cols[i] if i < len(cols) else str(i): _jsonable(v) for i, v in enumerate(r)})
                    result = {"rows": rows, "rowCount": len(rows)}
                else:
                    affected = cur.rowcount if isinstance(cur.rowcount, int) and cur.rowcount >= 0 else 0
                    result = {"rowCount": affected, "affected": affected}
                # sqlite / pg8000 默认手动事务：含 RETURNING 的写语句也会带结果集，必须同样提交
                if db_type in ("sqlite", "postgres"):
                    conn.commit()
                return result
            finally:
                try:
                    cur.close()
                except Exception:
                    pass
        except DbError:
            raise
        except Exception as exc:  # noqa: BLE001
            try:
                conn.rollback()
            except Exception:
                pass
            raise DbError("db_query_failed", f"执行 SQL 失败：{exc}")


def close(handle: str) -> dict:
    h = str(handle or "").strip()
    with _lock:
        entry = _conns.pop(h, None)
    if entry is None:
        return {"success": False}
    try:
        entry["conn"].close()
    except Exception:
        pass
    return {"success": True}


def status() -> dict:
    with _lock:
        return {"connections": [{"handle": h, "type": e["type"]} for h, e in _conns.items()], "count": len(_conns)}
