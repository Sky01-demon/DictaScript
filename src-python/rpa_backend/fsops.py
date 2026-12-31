"""文件/目录操作与文件读写（供 Tauri 版主编辑器替代 Electron IPC 的 fs:* / file-* 通道）。

返回结构与旧版 Electron IPC 保持一致（fsExists/fsCopy/... 的字段名），前端兼容层与既有执行器无需改动。
"""
from __future__ import annotations

import base64
import ctypes
import fnmatch
import ntpath
import os
import shutil
import stat
from datetime import datetime


def _iso_mtime(path: str) -> str:
    try:
        return datetime.fromtimestamp(os.path.getmtime(path)).astimezone().isoformat()
    except Exception:
        return ""


def exists(path: str) -> dict:
    try:
        st = os.stat(path)
        return {
            "exists": True,
            "isFile": os.path.isfile(path),
            "isDir": os.path.isdir(path),
            "size": int(st.st_size),
            "mtime": _iso_mtime(path),
        }
    except Exception:
        return {"exists": False, "isFile": False, "isDir": False, "size": 0, "mtime": ""}


def read_file(path: str, encoding: str = "utf-8") -> str:
    enc = str(encoding or "utf-8").lower()
    if enc == "base64":
        with open(path, "rb") as f:
            return base64.b64encode(f.read()).decode("ascii")
    with open(path, "rb") as fh:
        raw = fh.read()
    if enc in ("gbk", "gb2312", "gb18030"):
        for candidate in ("gb18030", "gbk"):
            try:
                return raw.decode(candidate).lstrip("\ufeff")
            except Exception:
                continue
        return raw.decode("utf-8", errors="replace").lstrip("\ufeff")
    # Excel「CSV UTF-8」会带 BOM；不回传 U+FEFF，否则首列表头会变成「\ufeff姓名」
    return raw.decode("utf-8", errors="replace").lstrip("\ufeff")


def write_file(path: str, content: str, encoding: str = "utf-8", mode: str = "overwrite") -> dict:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    enc = str(encoding or "utf-8").strip().lower().replace("_", "-")
    if enc == "base64":
        data = base64.b64decode(content or "")
    else:
        text = str(content or "")
        if enc in ("utf-8", "utf8"):
            data = text.encode("utf-8")
        elif enc in ("utf-8-sig", "utf8-sig"):
            data = text.encode("utf-8-sig")
        elif enc in ("gbk", "gb2312"):
            # 面板叫 GBK；显式按 GBK 写，读端用 gb18030 兼容回退
            data = text.encode("gbk")
        elif enc == "gb18030":
            data = text.encode("gb18030")
        else:
            data = text.encode(enc)
    with open(path, "ab" if mode == "append" else "wb") as f:
        f.write(data)
    return {"success": True, "bytes": len(data)}


def _real_for_missing(abs_path: str) -> str:
    """目标还不存在时：从最近的已存在父目录解析真实路径，再接回剩余名称。"""
    tail: list[str] = []
    cur = abs_path
    while True:
        try:
            os.stat(cur)
        except FileNotFoundError as exc:
            if os.path.lexists(cur):
                raise OSError(f"路径包含无法解析的链接: {cur}") from exc
            parent, name = os.path.split(cur)
            if parent == cur:
                raise OSError(f"找不到可用的父目录: {cur}") from exc
            tail.append(name)
            cur = parent
            continue
        real_cur = os.path.realpath(cur, strict=True)
        return os.path.normcase(os.path.join(real_cur, *reversed(tail))) if tail else os.path.normcase(real_cur)


def _inspect_path(value: str) -> dict:
    """每个路径只 stat/realpath 一次；异常保留在 error 中，绝不静默当作安全路径放行。"""
    raw = str(value or "")
    abs_raw = os.path.abspath(raw)
    info = {
        "abs": os.path.normcase(abs_raw),
        "display": abs_raw,
        "real": "",
        "exists": False,
        "is_dir": False,
        "identity": None,
        "error": None,
    }
    if not raw:
        info["error"] = "路径为空"
        return info
    try:
        try:
            st = os.stat(abs_raw)
        except FileNotFoundError as exc:
            if os.path.lexists(abs_raw):
                info["error"] = f"路径包含无法解析的链接: {abs_raw}"
                return info
            info["real"] = _real_for_missing(abs_raw)
            return info
        info["exists"] = True
        info["is_dir"] = stat.S_ISDIR(st.st_mode)
        ino = int(getattr(st, "st_ino", 0) or 0)
        info["identity"] = (st.st_dev, ino) if ino else None
        info["real"] = os.path.normcase(os.path.realpath(abs_raw, strict=True))
        return info
    except Exception as exc:
        info["error"] = str(exc) or exc.__class__.__name__
        return info


def _is_strict_ancestor(parent: str, child: str) -> bool:
    if not parent or not child:
        return False
    try:
        rel = os.path.relpath(child, parent)
    except ValueError:  # 不同盘符/卷：没有包含关系
        return False
    if rel in ("", ".") or os.path.isabs(rel):
        return False
    parts = rel.split(os.sep)
    return bool(parts) and parts[0] != ".."


def _same_info(a: dict, b: dict) -> bool:
    if a["identity"] and b["identity"] and a["identity"] == b["identity"]:
        return True
    if a["abs"] == b["abs"]:
        return True
    return bool(a["real"] and b["real"] and a["real"] == b["real"])


def _validate_infos(src_info: dict, tgt_info: dict) -> str | None:
    if src_info["error"] or tgt_info["error"]:
        return f"无法安全校验路径关系，已取消操作：{src_info['error'] or tgt_info['error']}"
    if _same_info(src_info, tgt_info):
        return f"源路径与目标路径相同，已取消操作：{src_info['display']}"
    # 同时检查规范化绝对路径（保留目录项/联接所在位置）和真实路径（解析链接指向）。
    if tgt_info["is_dir"] and (
        _is_strict_ancestor(tgt_info["abs"], src_info["abs"])
        or _is_strict_ancestor(tgt_info["real"], src_info["real"])
    ):
        return f"目标目录包含源路径，覆盖会删除源内容，已取消操作：{tgt_info['display']}"
    if src_info["is_dir"] and (
        _is_strict_ancestor(src_info["abs"], tgt_info["abs"])
        or _is_strict_ancestor(src_info["real"], tgt_info["real"])
    ):
        return f"目标路径位于源目录内部，已取消操作：{tgt_info['display']}"
    return None


def validate_fs_transfer(source: str, target: str) -> str | None:
    """复制/移动前的关系校验：拒绝同一路径/等价路径、目录嵌套与覆盖包含源的目标。"""
    src = str(source or "")
    tgt = str(target or "")
    if not src or not tgt:
        return None
    return _validate_infos(_inspect_path(src), _inspect_path(tgt))


def copy(source: str, target: str, overwrite: bool = True) -> dict:
    try:
        src_text = str(source or "")
        tgt_text = str(target or "")
        if not src_text:
            return {"success": False, "error": f"源不存在: {source}"}
        if not tgt_text:
            return {"success": False, "error": "目标路径为空，已取消操作"}
        src_info = _inspect_path(src_text)
        if src_info["error"]:
            return {"success": False, "error": f"无法安全校验源路径，已取消操作：{src_info['error']}"}
        if not src_info["exists"]:
            return {"success": False, "error": f"源不存在: {source}"}
        tgt_info = _inspect_path(tgt_text)
        if tgt_info["error"]:
            return {"success": False, "error": f"无法安全校验目标路径，已取消操作：{tgt_info['error']}"}
        if tgt_info["exists"] and not overwrite:
            return {"success": False, "error": f"目标已存在: {target}"}
        # 任何 mkdir/删除/写入之前先挡住同路径、目录嵌套和会删掉源的目标；失败时不触碰原内容。
        invalid = _validate_infos(src_info, tgt_info)
        if invalid:
            return {"success": False, "error": invalid}
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
        if src_info["is_dir"]:
            if tgt_info["exists"] and overwrite:
                shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(source, target, dirs_exist_ok=True)
        else:
            shutil.copyfile(source, target)
        return {"success": True, "path": target}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def move(source: str, target: str, overwrite: bool = True) -> dict:
    try:
        src_text = str(source or "")
        tgt_text = str(target or "")
        if not src_text:
            return {"success": False, "error": f"源不存在: {source}"}
        if not tgt_text:
            return {"success": False, "error": "目标路径为空，已取消操作"}
        src_info = _inspect_path(src_text)
        if src_info["error"]:
            return {"success": False, "error": f"无法安全校验源路径，已取消操作：{src_info['error']}"}
        if not src_info["exists"]:
            return {"success": False, "error": f"源不存在: {source}"}
        tgt_info = _inspect_path(tgt_text)
        if tgt_info["error"]:
            return {"success": False, "error": f"无法安全校验目标路径，已取消操作：{tgt_info['error']}"}
        if tgt_info["exists"] and not overwrite:
            return {"success": False, "error": f"目标已存在: {target}"}
        # 校验放在删除旧目标之前：目标等于源/包含源时直接拒绝，源和目标内容都保持原样。
        invalid = _validate_infos(src_info, tgt_info)
        if invalid:
            return {"success": False, "error": invalid}
        if tgt_info["exists"]:
            if tgt_info["is_dir"]:
                shutil.rmtree(target, ignore_errors=True)
            else:
                os.remove(target)
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
        try:
            shutil.move(source, target)
        except Exception:
            if src_info["is_dir"]:
                shutil.copytree(source, target, dirs_exist_ok=True)
                shutil.rmtree(source, ignore_errors=True)
            else:
                shutil.copyfile(source, target)
                os.remove(source)
        return {"success": True, "path": target}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def _move_to_recycle_bin(path: str) -> tuple[bool, str]:
    """把单个文件/文件夹交给 Windows Shell 移入回收站（不落永久删除兜底）。

    SHFileOperationW + FOF_ALLOWUNDO 是 Explorer 的经典回收站入口；不放 FOF_NOERRORUI
    会弹系统对话框，所以静默 + 不确认。调用失败就返回错误，调用方不得偷偷改成永久删除。
    """
    if os.name != "nt":
        return False, "回收站仅支持 Windows；当前系统不能安全地执行该删除"
    try:
        from ctypes import wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [
                ("hwnd", wintypes.HWND),
                ("wFunc", wintypes.UINT),
                ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR),
                ("fFlags", ctypes.c_ushort),
                ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", wintypes.LPCWSTR),
            ]

        full = os.path.abspath(path)
        src = ctypes.create_unicode_buffer(full + "\0")  # pFrom 需要双 NUL 结尾
        op = SHFILEOPSTRUCTW()
        op.hwnd = None
        op.wFunc = 3  # FO_DELETE
        op.pFrom = ctypes.cast(src, wintypes.LPCWSTR)
        op.pTo = None
        op.fFlags = 0x0040 | 0x0010 | 0x0004 | 0x0400  # ALLOWUNDO | NOCONFIRMATION | SILENT | NOERRORUI
        op.fAnyOperationsAborted = False
        fn = ctypes.windll.shell32.SHFileOperationW
        fn.argtypes = [ctypes.POINTER(SHFILEOPSTRUCTW)]
        fn.restype = ctypes.c_int
        rc = fn(ctypes.byref(op))
        if op.fAnyOperationsAborted:
            return False, "移到回收站的操作被中止"
        if rc != 0:
            return False, f"移到回收站失败（Shell 错误码 0x{rc & 0xFFFFFFFF:X}）"
        if os.path.exists(full):
            return False, "Shell 返回成功但文件仍在原处，未按回收站处理"
        return True, ""
    except Exception as exc:
        return False, f"移到回收站失败: {exc}"


def delete(path: str, use_trash: bool = False) -> dict:
    try:
        if not os.path.exists(path):
            return {"success": False, "error": f"不存在: {path}", "missing": True}
        is_dir = os.path.isdir(path)
        if use_trash:
            ok, error = _move_to_recycle_bin(path)
            if not ok:
                # 用户勾了「放进回收站」，失败就是失败；绝不能静默降级成永久删除
                return {"success": False, "error": error, "isDir": is_dir}
            return {"success": True, "isDir": is_dir, "trashed": True}
        if is_dir:
            shutil.rmtree(path)
        else:
            os.remove(path)
        return {"success": True, "isDir": is_dir, "trashed": False}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def mkdir(path: str, recursive: bool = True) -> dict:
    try:
        existed = os.path.isdir(path)
        os.makedirs(path, exist_ok=bool(recursive))
        return {"success": True, "path": path, **({"existed": True} if existed else {})}
    except FileExistsError:
        return {"success": True, "path": path, "existed": True}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def _name_matcher(pattern: str):
    parts = [p.strip() for p in str(pattern or "").replace(";", ",").split(",") if p.strip()]
    if not parts:
        return lambda name: True
    def match(name: str) -> bool:
        lower = name.lower()
        for p in parts:
            pl = p.lower()
            if fnmatch.fnmatch(lower, pl):
                return True
            # 扩展名简写（txt / .txt / *.txt）
            if pl.lstrip("*.") == pl.lstrip(".") and lower.endswith("." + pl.lstrip("*.")):
                return True
        return False
    return match


def list_dir(path: str, filter_pattern: str = "", recursive: bool = False) -> dict:
    if not os.path.isdir(path):
        return {"success": False, "files": [], "dirs": [], "error": f"目录不存在: {path}"}
    matched = _name_matcher(filter_pattern)
    files: list[str] = []
    dirs: list[str] = []

    def walk(cur: str, depth: int) -> None:
        try:
            entries = list(os.scandir(cur))
        except Exception:
            return
        for e in entries:
            full = os.path.join(cur, e.name)
            try:
                if e.is_dir():
                    dirs.append(full)
                    if recursive and depth < 12:
                        walk(full, depth + 1)
                elif matched(e.name):
                    files.append(full)
            except Exception:
                continue

    walk(path, 0)
    return {"success": True, "files": files, "dirs": dirs}


def path_op(operation: str, path1: str = "", path2: str = "") -> dict:
    a = str(path1 or "")
    b = str(path2 or "")
    try:
        op = str(operation or "join")
        if op == "join":
            return {"result": ntpath.join(a, b)}
        if op == "dirname":
            return {"result": ntpath.dirname(a)}
        if op == "basename":
            return {"result": ntpath.basename(a)}
        if op == "extname":
            return {"result": ntpath.splitext(a)[1]}
        if op == "absolute":
            return {"result": os.path.abspath(a)}
        if op == "relative":
            # 与 Node path.relative(a, b) 语义一致：从 a 到 b 的相对路径
            return {"result": ntpath.relpath(b, a) if b else a}
        if op == "normalize":
            return {"result": ntpath.normpath(a)}
        return {"result": a, "error": f"未知路径操作: {op}"}
    except Exception as exc:
        return {"result": a, "error": str(exc)}
