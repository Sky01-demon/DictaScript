"""文件/目录操作与文件读写（供 Tauri 版主编辑器使用的 fs:* / file-* 通道）。

返回结构保持现有桌面桥接的字段名（fsExists/fsCopy/...），前端兼容层与既有执行器无需改动。
"""
from __future__ import annotations

import base64
import ctypes
import fnmatch
import ntpath
import os
import shutil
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


def _commit_overwrite(tmp: str, target: str, original: os.stat_result | None) -> None:
    if original is None:
        os.replace(tmp, target)
    elif os.name == "nt":
        # 已有文件用 ReplaceFileW 合并原文件的 ACL 和命名流，不忽略合并错误。
        from ctypes import wintypes
        replace = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
        replace.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                            wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID]
        replace.restype = wintypes.BOOL
        if not replace(target, tmp, None, 0, None, None):
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        os.replace(tmp, target)


def _atomic_overwrite(path: str, data: bytes) -> None:
    import stat
    import tempfile

    if not path:
        raise ValueError("文件路径为空")
    parent = os.path.dirname(path) or "."
    os.makedirs(parent, exist_ok=True)
    try:
        # 使用文件系统解析父目录，不能把链接后的 .. 当作纯字符串消除。
        target = os.path.realpath(path, strict=True)
        original = os.stat(target)
    except FileNotFoundError:
        if os.path.lexists(path):
            raise OSError("目标链接失效，已取消写入")
        target = os.path.join(os.path.realpath(parent, strict=True), os.path.basename(path))
        original = None
    if original is not None:
        if not stat.S_ISREG(original.st_mode):
            raise OSError("覆盖目标必须是普通文件")
        if original.st_nlink > 1:
            raise OSError("目标有多个硬链接，原子替换会断开链接，已取消写入")
        if not original.st_mode & 0o222 or not os.access(target, os.W_OK):
            raise PermissionError("文件只读或不可写")

    fd, tmp = tempfile.mkstemp(prefix=".dicta-write-", suffix=".tmp", dir=os.path.dirname(target))
    try:
        try:
            view = memoryview(data)
            while view:
                n = os.write(fd, view)
                if n <= 0:
                    raise OSError("写入未完成")
                view = view[n:]
            if original is not None and os.name != "nt":
                current = os.fstat(fd)
                if (current.st_uid, current.st_gid) != (original.st_uid, original.st_gid):
                    os.fchown(fd, original.st_uid, original.st_gid)
                os.fchmod(fd, original.st_mode & 0o777)
            os.fsync(fd)
        finally:
            os.close(fd)
        _commit_overwrite(tmp, target, original)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def write_file(path: str, content: str, encoding: str = "utf-8", mode: str = "overwrite") -> dict:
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
    if mode == "append":
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "ab") as f:
            f.write(data)
    else:
        _atomic_overwrite(path, data)
    return {"success": True, "bytes": len(data)}


def _transfer_path(path: str) -> str:
    """解析已有路径前缀，保留尚未创建的目标后缀；失效链接不能当作新文件。"""
    missing = []
    cur = os.path.join(os.getcwd(), path) if not os.path.isabs(path) else path
    while True:
        try:
            resolved = os.path.realpath(cur, strict=True)
        except FileNotFoundError:
            parent, name = os.path.split(cur)
            if parent == cur or os.path.lexists(cur) or name == '..':
                raise
            missing.append(name)
            cur = parent
        else:
            return os.path.normpath(os.path.join(resolved, *reversed(missing)))


def _contains_path(directory: str, child: str, resolved: str) -> bool:
    """同时检查路径中的目录项和真实父目录，兼容大小写不敏感卷与联接。"""
    folder = os.stat(directory)
    for path in {os.path.abspath(child), resolved}:
        parent = os.path.dirname(path)
        while True:
            try:
                ancestor = os.stat(parent)
            except FileNotFoundError:
                pass  # 目标的中间目录可能尚不存在
            else:
                if folder.st_ino and os.path.samestat(folder, ancestor):
                    return True
                if os.path.normcase(parent) == os.path.normcase(os.path.abspath(directory)):
                    return True
            if parent == os.path.dirname(parent):
                break
            parent = os.path.dirname(parent)
    return False


def _check_transfer(source: str, target: str, overwrite: bool) -> None:
    if not source or not os.path.exists(source):
        raise ValueError(f"源不存在: {source}")
    if not target:
        raise ValueError("目标路径为空，已取消操作")
    exists_target = os.path.exists(target)
    if exists_target and not overwrite:
        raise ValueError(f"目标已存在: {target}")
    src, dst = _transfer_path(source), _transfer_path(target)
    if os.path.normcase(src) == os.path.normcase(dst) or (
        exists_target and os.stat(source).st_ino and os.path.samefile(source, target)
    ):
        raise ValueError("源路径与目标路径相同，已取消操作")
    if os.path.isdir(target) and _contains_path(target, source, src):
        raise ValueError("目标目录包含源路径，已取消操作")
    if os.path.isdir(source) and _contains_path(source, target, dst):
        raise ValueError("目标路径位于源目录内部，已取消操作")


def copy(source: str, target: str, overwrite: bool = True) -> dict:
    try:
        _check_transfer(source, target, overwrite)
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
        if os.path.isdir(source):
            if os.path.exists(target) and overwrite:
                shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(source, target, dirs_exist_ok=True)
        else:
            shutil.copyfile(source, target)
        return {"success": True, "path": target}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def move(source: str, target: str, overwrite: bool = True) -> dict:
    try:
        _check_transfer(source, target, overwrite)
        if os.path.exists(target):
            if os.path.isdir(target):
                shutil.rmtree(target, ignore_errors=True)
            else:
                os.remove(target)
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
        try:
            shutil.move(source, target)
        except Exception:
            if os.path.isdir(source):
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
        import time as _time
        from .platform_utils import IS_MACOS, escape_applescript_string, run_osascript
        if IS_MACOS:
            abs_target = os.path.abspath(path)
            escaped = escape_applescript_string(abs_target)
            rc, _, err = run_osascript(f'tell application "Finder" to delete POSIX file "{escaped}"', timeout=15)
            if rc == 0 and not os.path.exists(abs_target):
                return True, ""
            try:
                trash_dir = os.path.join(os.path.expanduser("~"), ".Trash")
                os.makedirs(trash_dir, exist_ok=True)
                base_name = os.path.basename(abs_target.rstrip(os.sep))
                dest = os.path.join(trash_dir, base_name)
                if os.path.exists(dest):
                    stem, ext = os.path.splitext(base_name)
                    dest = os.path.join(trash_dir, f"{stem}_{int(_time.time())}{ext}")
                shutil.move(abs_target, dest)
                return True, ""
            except Exception as exc:  # noqa: BLE001
                return False, f"移入 macOS 废纸篓失败：{exc or err}"
        return False, "回收站仅支持 Windows 与 macOS；当前系统不能安全地执行该删除"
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
        # Windows 保持 ntpath 语义；macOS/Linux 用本机 os.path（POSIX 分隔符）。
        import sys as _sys
        _p = ntpath if _sys.platform == "win32" else os.path
        if op == "join":
            return {"result": _p.join(a, b)}
        if op == "dirname":
            return {"result": _p.dirname(a)}
        if op == "basename":
            return {"result": _p.basename(a)}
        if op == "extname":
            return {"result": _p.splitext(a)[1]}
        if op == "absolute":
            return {"result": os.path.abspath(a)}
        if op == "relative":
            # 与 Node path.relative(a, b) 语义一致：从 a 到 b 的相对路径
            return {"result": _p.relpath(b, a) if b else a}
        if op == "normalize":
            return {"result": _p.normpath(a)}
        return {"result": a, "error": f"未知路径操作: {op}"}
    except Exception as exc:
        return {"result": a, "error": str(exc)}
