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
    file = str(file_path or "").strip()
    if not file:
        return {"success": False, "pid": None, "error": "缺少要启动的程序路径"}
    arg_list = _split_args(args)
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
    t = str(target or "").strip()
    if not t:
        return {"success": False, "killed": 0, "target": t, "error": "缺少要结束的进程（名称或 PID）"}
    if re.fullmatch(r"\d+", t):
        matcher = f"-Id {int(t)}"
    else:
        matcher = f"-Name {_ps_quote(re.sub(r'\.exe$', '', t, flags=re.I))}"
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
    f = str(name_filter or "").strip()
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
