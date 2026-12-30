"""进程管理（启动程序 / 结束进程 / 进程列表）：与 Electron 版 process-powershell.ts 同语义。

用系统自带 Windows PowerShell 执行 Start-Process / Get-Process / Stop-Process，
对 .exe、文档、快捷方式（ShellExecute 语义）都能启动，和旧版 Electron 行为一致。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _powershell() -> str:
    sysroot = os.environ.get("SystemRoot", r"C:\Windows")
    exe = os.path.join(sysroot, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    if os.path.isfile(exe):
        return exe
    return shutil.which("powershell") or shutil.which("pwsh") or "powershell"


def _ps_quote(s: str) -> str:
    return "'" + str(s if s is not None else "").replace("'", "''") + "'"


def _decode(raw: bytes | None) -> str:
    if not raw:
        return ""
    for enc in ("utf-8", "gb18030", "mbcs"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace")


def _run_ps(script: str, timeout: int = 60) -> tuple[str, str, int]:
    try:
        proc = subprocess.run(
            [_powershell(), "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
        return _decode(proc.stdout), _decode(proc.stderr), int(proc.returncode)
    except subprocess.TimeoutExpired:
        return "", "PowerShell 执行超时", 1
    except Exception as exc:  # noqa: BLE001
        return "", str(exc), 1


def _split_args(args: str) -> list[str]:
    """与旧版一致按空白拆参数；支持引号包裹的整体参数与 JSON 数组。"""
    text = str(args or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(x) for x in parsed]
        except Exception:
            pass
    return [m.group(1) or m.group(2) or m.group(3) for m in re.finditer(r'"([^"]*)"|\'([^\']*)\'|(\S+)', text) if m.group(0)]


def start(file_path: str, args: str = "", work_dir: str = "", wait_for_exit: bool = False, window_style: str = "normal") -> dict:
    from .platform_utils import IS_MACOS, IS_WINDOWS
    file = str(file_path or "").strip()
    if not file:
        return {"success": False, "pid": None, "error": "缺少要启动的程序路径"}
    arg_list = _split_args(args)
    if not IS_WINDOWS:
        cwd = str(work_dir or "").strip() or None
        if cwd and not os.path.isdir(cwd):
            cwd = None
        try:
            is_app_or_doc = IS_MACOS and (
                file.endswith(".app")
                or file.startswith(("http://", "https://"))
                or (os.path.exists(file) and not os.access(file, os.X_OK))
            )
            if is_app_or_doc:
                cmd = ["open"]
                if wait_for_exit:
                    cmd.append("-W")
                if file.endswith(".app"):
                    cmd += ["-a", file]
                else:
                    cmd.append(file)
                if arg_list:
                    cmd += ["--args", *arg_list]
            else:
                cmd = [file, *arg_list]
            if wait_for_exit:
                proc = subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=290)
                return {"success": proc.returncode == 0, "pid": None, "exitCode": int(proc.returncode)}
            proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"success": True, "pid": int(proc.pid)}
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "pid": None, "error": str(exc)[:500]}
    parts = [f"$p = Start-Process -FilePath {_ps_quote(file)}"]
    if arg_list:
        parts.append("-ArgumentList @(" + ", ".join(_ps_quote(a) for a in arg_list) + ")")
    if str(work_dir or "").strip():
        parts.append(f"-WorkingDirectory {_ps_quote(str(work_dir).strip())}")
    style = str(window_style or "normal").lower()
    if style in ("hidden", "minimized", "maximized"):
        parts.append(f"-WindowStyle {style}")
    if wait_for_exit:
        parts.append("-Wait")
    parts.append("-PassThru")
    script = " ".join(parts) + '; Write-Output ("PID:" + $p.Id); if ($p.HasExited) { Write-Output ("EXIT:" + $p.ExitCode) }'
    out, err, code = _run_ps(script, timeout=290 if wait_for_exit else 60)
    m_pid = re.search(r"PID:(\d+)", out)
    m_exit = re.search(r"EXIT:(-?\d+)", out)
    if code != 0 and not m_pid:
        return {"success": False, "pid": None, "error": (err or out or "启动失败").strip()[:500]}
    res: dict = {"success": True, "pid": int(m_pid.group(1)) if m_pid else None}
    if m_exit:
        res["exitCode"] = int(m_exit.group(1))
    return res


def kill(target: str) -> dict:
    import signal
    from .platform_utils import IS_WINDOWS
    t = str(target or "").strip()
    if not t:
        return {"success": False, "killed": 0, "target": t, "error": "缺少要结束的进程（名称或 PID）"}
    if not IS_WINDOWS:
        if re.fullmatch(r"\d+", t):
            pid = int(t)
            try:
                os.kill(pid, signal.SIGTERM)
                return {"success": True, "killed": 1, "target": t}
            except ProcessLookupError:
                return {"success": False, "killed": 0, "target": t}
            except Exception as exc:  # noqa: BLE001
                return {"success": False, "killed": 0, "target": t, "error": str(exc)[:300]}
        name = re.sub(r"\.exe$", "", t, flags=re.I)
        try:
            pg = subprocess.run(["pgrep", "-f", name], capture_output=True, text=True, timeout=10)
            pids = [int(line.strip()) for line in (pg.stdout or "").splitlines() if line.strip().isdigit() and int(line.strip()) != os.getpid()]
            killed = 0
            for pid in pids:
                try:
                    os.kill(pid, signal.SIGTERM)
                    killed += 1
                except Exception:
                    pass
            return {"success": killed > 0, "killed": killed, "target": t}
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "killed": 0, "target": t, "error": str(exc)[:300]}
    if re.fullmatch(r"\d+", t):
        matcher = f"-Id {int(t)}"
    else:
        name = re.sub(r'\.exe$', '', t, flags=re.I)
        matcher = f"-Name {_ps_quote(name)}"
    script = (
        f"$targets = @(Get-Process {matcher} -ErrorAction SilentlyContinue); "
        "$n = $targets.Count; "
        "if ($n -gt 0) { $targets | Stop-Process -Force -ErrorAction SilentlyContinue }; "
        f"Write-Output (@{{killed = $n; target = {_ps_quote(t)}}} | ConvertTo-Json -Compress)"
    )
    out, err, code = _run_ps(script, timeout=30)
    try:
        line = [l for l in str(out).strip().splitlines() if l.strip()][-1]
        data = json.loads(line)
        n = int(data.get("killed") or 0)
        return {"success": n > 0, "killed": n, "target": t}
    except Exception:
        return {"success": False, "killed": 0, "target": t, "error": (err or out or "结束进程失败").strip()[:300]}


def list_processes(name_filter: str = "") -> dict:
    from .platform_utils import IS_WINDOWS
    f = str(name_filter or "").strip()
    if not IS_WINDOWS:
        try:
            proc = subprocess.run(["ps", "-axo", "pid=,rss=,comm="], capture_output=True, text=True, timeout=15)
            needle = re.sub(r"[*?]", "", f).lower()
            procs: list[dict] = []
            for line in (proc.stdout or "").splitlines():
                parts = line.strip().split(None, 2)
                if len(parts) < 3 or not parts[0].isdigit():
                    continue
                pid = int(parts[0])
                rss_kb = int(parts[1]) if parts[1].isdigit() else 0
                comm = os.path.basename(parts[2].strip())
                if needle and needle not in comm.lower():
                    continue
                procs.append({
                    "ProcessName": comm,
                    "Id": pid,
                    "memMB": round(rss_kb / 1024.0, 1),
                    "MainWindowTitle": "",
                })
                if len(procs) >= 200:
                    break
            return {"success": True, "processes": procs}
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "processes": [], "error": str(exc)[:300]}
    where = ""
    if f:
        where = f" | Where-Object {{ $_.ProcessName -like {_ps_quote('*' + re.sub(r'[*?]', '', f) + '*')} }}"
    script = (
        "$list = @(Get-Process" + where + " | Select-Object -First 200 ProcessName, Id, "
        '@{n = "memMB"; e = { [math]::Round($_.WorkingSet64 / 1MB, 1) }}, MainWindowTitle); '
        "Write-Output ($list | ConvertTo-Json -Compress -Depth 3)"
    )
    out, err, code = _run_ps(script, timeout=30)
    try:
        text = str(out).strip()
        if not text:
            return {"success": True, "processes": []}
        data = json.loads(text)
        if isinstance(data, dict):
            data = [data]
        procs = [p for p in data if isinstance(p, dict) and p.get("ProcessName")]
        return {"success": True, "processes": procs}
    except Exception:
        return {"success": False, "processes": [], "error": (err or out or "获取进程列表失败").strip()[:300]}
