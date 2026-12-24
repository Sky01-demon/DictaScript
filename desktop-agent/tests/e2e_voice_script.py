# -*- coding: utf-8 -*-
"""Real-window E2E: voice-style instructions → recorded steps → compiled workflow.json + replay.py → replay.

Run with the project venv python (needs pythonnet/WinForms + uiautomation):
    python desktop-agent/tests/e2e_voice_script.py --workdir <dir> --result <result.json>
Creates/destroys only its own WinForms fixture windows and temp files.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REPO = ROOT.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(REPO / "src-python") not in sys.path:
    sys.path.insert(0, str(REPO / "src-python"))

FIXTURE = HERE / "fixtures" / "winforms_fixture.py"

from agent import DesktopAgent, RunHooks  # noqa: E402
import config  # noqa: E402
from rpa_backend import windows  # noqa: E402


class Runner:
    def __init__(self, workdir: Path):
        self.work = workdir
        self.work.mkdir(parents=True, exist_ok=True)
        self.out = self.work / "out.jsonl"
        for p in (self.out,):
            try:
                p.unlink()
            except FileNotFoundError:
                pass
        self.checks: list[dict] = []
        self.fixture: subprocess.Popen | None = None
        self.ready = self.work / "ready.json"
        self.title = "Lead-Voice-E2E-" + time.strftime("%H%M%S")
        self.logs: list[str] = []

    def check(self, name: str, cond: bool, **detail):
        self.checks.append({"name": name, "ok": bool(cond), **detail})
        print(("PASS " if cond else "FAIL ") + name, flush=True)
        return bool(cond)

    def log(self, *a):
        self.logs.append(" ".join(str(x) for x in a))
        print(*a, flush=True)

    # ---- fixture control -------------------------------------------------
    def start_fixture(self, mode="normal", title=None, x=140, y=120, shift_via_mode=False):
        try:
            self.ready.unlink()
        except FileNotFoundError:
            pass
        title = title or self.title
        stderr_path = self.work / f"fixture-{mode}-{int(time.time() * 1000)}.log"
        fh = open(stderr_path, "wb")
        proc = subprocess.Popen(
            [sys.executable, str(FIXTURE), "--out", str(self.out), "--ready", str(self.ready),
             "--title", title, "--x", str(x), "--y", str(y), "--mode", mode],
            stdout=subprocess.DEVNULL, stderr=fh, close_fds=True)
        self.fixture = proc
        deadline = time.time() + 25
        while time.time() < deadline and not self.ready.is_file():
            if proc.poll() is not None:
                break
            time.sleep(0.15)
        if not self.ready.is_file():
            err = stderr_path.read_text(encoding="utf-8", errors="replace")[-800:] if stderr_path.is_file() else ""
            raise RuntimeError(f"fixture did not become ready (mode={mode}): {err}")
        info = json.loads(self.ready.read_text(encoding="utf-8"))
        time.sleep(0.6)
        try:
            windows.activate(int(info["hwnd"]))
        except Exception:
            pass
        time.sleep(0.3)
        return int(info["hwnd"]), title

    def stop_fixture(self):
        if self.fixture is None:
            return
        try:
            self.fixture.terminate()
            self.fixture.wait(timeout=5)
        except Exception:
            try:
                self.fixture.kill()
            except Exception:
                pass
        self.fixture = None
        time.sleep(0.6)

    def out_records(self):
        if not self.out.is_file():
            return []
        return [json.loads(x) for x in self.out.read_text(encoding="utf-8").splitlines() if x.strip()]

    def run_replay(self, replay: Path, params: dict[str, str], tag: str, timeout=90):
        cmd = [sys.executable, str(replay), "--log-file", str(self.work / f"replay-{tag}.log")]
        for k, v in params.items():
            cmd.append("--" + k.replace("_", "-") + "=" + v)
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        self.logs.append(f"[replay {tag}] rc={r.returncode}\nSTDERR:\n{r.stderr}\nSTDOUT:\n{r.stdout}")
        return r


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", default="")
    ap.add_argument("--result", default="")
    args = ap.parse_args(argv)
    if args.workdir:
        work = Path(args.workdir)
        if work.exists():
            shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True, exist_ok=True)
    else:
        import tempfile
        work = Path(tempfile.mkdtemp(prefix="voice-e2e-"))
    run = Runner(work)
    result = {"ok": False, "workdir": str(work), "checks": run.checks, "title": run.title}
    try:
        _run(run, result)
    except Exception as exc:  # noqa: BLE001
        result["exception"] = f"{type(exc).__name__}: {exc}"
        result["traceback"] = traceback.format_exc()
        print(result["traceback"], file=sys.stderr, flush=True)
    finally:
        run.stop_fixture()
    result["checks"] = run.checks
    result["ok"] = bool(run.checks) and all(c["ok"] for c in run.checks)
    result["passed"] = sum(1 for c in run.checks if c["ok"])
    result["failed"] = sum(1 for c in run.checks if not c["ok"])
    result["logs"] = run.logs
    result_path = Path(args.result) if args.result else work / "result.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(("ALL PASS" if result["ok"] else "FAILED") + f": {result['passed']} pass / {result['failed']} fail -> {result_path}", flush=True)
    return 0 if result["ok"] else 1


def _run(run: Runner, result: dict) -> None:
    cfg = config.default_config()
    cfg["data_dir"] = str(run.work / "data")
    cfg["auto_execute_fast"] = True
    cfg["confirm_vision"] = True
    cfg.pop("config_path", None)
    confirms = []
    statuses = []

    def confirm(payload):
        confirms.append({"say": payload.get("say"), "gate": payload.get("gate"),
                         "descriptions": payload.get("descriptions")})
        return True

    def status(text, kind="info"):
        statuses.append([kind, text])

    agent = DesktopAgent(cfg, hooks=RunHooks(confirm=confirm, status=status))

    # --- 1. real fixture, record a fast typing step + a local UIA click step ----
    hwnd, title = run.start_fixture("normal", x=140, y=120)
    result["first_hwnd"] = hwnd
    from rpa_backend import uia

    f = uia.focused()
    fi = f.get("info") or {}
    run.check("focused element is txtContent before recording",
              str(fi.get("automationId") or "") == "txtContent", focused={"controlType": fi.get("controlType"), "automationId": fi.get("automationId")})

    rs = agent.record_start("真实 UI 录制脚本 E2E")
    run.check("record_start ok", bool(rs.get("ok")), session=rs.get("session"))
    text1 = '第一份内容 "引号" 🚀 {{not_var}} O\'Reilly\\path'
    r1 = agent.run("输入文字 " + text1, auto_confirm=True)
    run.check("run1 route fast ok", bool(r1.get("ok")) and r1.get("route") == "fast" and r1.get("executed") == 1,
              route=r1.get("route"), error=r1.get("error"), executed=r1.get("executed"))
    r2 = agent.run("点击 保存并记录", auto_confirm=True)
    run.check("run2 route uia ok", bool(r2.get("ok")) and r2.get("route") == "uia" and r2.get("executed") == 1,
              route=r2.get("route"), error=r2.get("error"), detail=r2.get("say"))
    run.check("high-risk save click required explicit confirmation (auto_confirm did not bypass)",
              len(confirms) == 1 and bool((confirms[0].get("gate") or {}).get("requires_confirmation")),
              confirms=len(confirms), gate=(confirms[0].get("gate") if confirms else None))
    recs = run.out_records()
    run.check("recorded run produced 1 output record with exact text",
              len(recs) == 1 and recs[0].get("content") == text1, records=len(recs),
              got_prefix=(recs[-1].get("content", "")[:40] if recs else ""))

    out = agent.record_stop()
    result["compile"] = {k: out.get(k) for k in ("ok", "id", "dir", "artifacts", "parameters", "fragile", "warnings", "counts", "error")}
    run.check("record_stop compiled ok", bool(out.get("ok")), error=out.get("error"))
    if not out.get("ok"):
        return
    run.check("no fragile steps in element-anchored recording", out.get("fragile") == [], fragile=out.get("fragile"))
    run.check("one parameter text_1", [p["name"] for p in out.get("parameters", [])] == ["text_1"], params=out.get("parameters"))
    wf = json.loads(Path(out["artifacts"]["workflow"]).read_text(encoding="utf-8"))
    types = [n["data"]["activityType"] for n in wf["nodes"]]
    result["workflow_types"] = types
    run.check("workflow nodes = start, wait, setValue, wait, click, end",
              types == ["start", "uia.wait", "uia.setValue", "uia.wait", "uia.click", "flow.end"], types=types)
    run.check("workflow has 2 strict desktop elements and 1 variable",
              len(wf.get("elements", [])) == 2 and len(wf.get("variables", [])) == 1
              and all(e["desktop"].get("strict") is True for e in wf["elements"]))
    setcfg = wf["nodes"][2]["data"]["config"]
    run.check("setValue uses placeholder + failOnError", setcfg.get("text") == "{{text_1}}" and setcfg.get("failOnError") is True)

    rec = json.loads(Path(out["artifacts"]["recording"]).read_text(encoding="utf-8"))
    result["recording_steps"] = rec.get("steps")
    a0 = (rec["steps"][0].get("anchor") or {}).get("descriptor") or {}
    run.check("recorded type anchor is txtContent automationId",
              (a0.get("path") or [{}])[-1].get("automationId") == "txtContent", anchor_tail=(a0.get("path") or [{}])[-1])

    replay = Path(out["artifacts"]["replay"])

    # --- 2. move window + rename title (same hwnd): replay with a new parameter twice + another ---
    windows.move_resize(hwnd, 430, 230, 720, 440)
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.SetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    u32.SetWindowTextW.restype = ctypes.c_int
    u32.SetWindowTextW(hwnd, title + "-renamed")
    time.sleep(0.6)
    winfo = windows.get_window_info(hwnd)
    run.check("window moved and title changed on same hwnd", winfo.get("title") == title + "-renamed", title=winfo.get("title"))

    text2 = '第二份内容 🌟 包含 "双引号" 和 O\'Reilly\n第二行 {{safe}}'
    r = run.run_replay(replay, {"text_1": text2}, "moved-1")
    recs = run.out_records()
    run.check("replay#1 after move+rename exit 0 and wrote text2",
              r.returncode == 0 and len(recs) == 2 and recs[-1].get("content") == text2,
              rc=r.returncode, records=len(recs), stderr_tail=r.stderr[-300:])
    r = run.run_replay(replay, {"text_1": text2}, "moved-2-same-param")
    recs = run.out_records()
    run.check("replay#1b same param twice → same correct result",
              r.returncode == 0 and len(recs) == 3 and recs[-1].get("content") == text2, rc=r.returncode)
    text3 = "第三份 '单引号' 😀 制表符\t以及中文"
    r = run.run_replay(replay, {"text_1": text3}, "moved-3-other-param")
    recs = run.out_records()
    run.check("replay#2 different parameter exit 0 and wrote text3",
              r.returncode == 0 and len(recs) == 4 and recs[-1].get("content") == text3, rc=r.returncode, records=len(recs))
    result["artifact_dir"] = out.get("dir")

    # --- 3. restart fixture: new hwnd, different position, one sibling inserted before target ---
    run.stop_fixture()
    hwnd2, title2 = run.start_fixture("shift-siblings", title=title, x=520, y=270)
    run.check("fixture restarted with new hwnd and shifted sibling indices", hwnd2 != hwnd, hwnd2=hwnd2)
    text4 = '重启窗口后参数 📌 "last"'
    r = run.run_replay(replay, {"text_1": text4}, "restarted-shifted")
    recs = run.out_records()
    run.check("replay#3 after restart + shifted siblings + moved exit 0 with text4",
              r.returncode == 0 and len(recs) == 5 and recs[-1].get("content") == text4,
              rc=r.returncode, records=len(recs), stderr_tail=r.stderr[-400:])
    run.check("shadow field was never overwritten by any replay",
              all(("SHADOW-SENTINEL" not in str(x.get("content", ""))) for x in recs))

    # --- 3b. run the SAME task through the native workflow.json with the real WorkflowEngine ----
    node = shutil.which("node") or "node"
    text_native = '原生 workflow.json 回放 🧩 "native" \\ 参数'
    before_native = len(run.out_records())
    native_cmd = [node, str(REPO / "scripts" / "run-native-workflow.mjs"), str(out["artifacts"]["workflow"]),
                  "--var", "text_1=" + text_native, "--python", sys.executable]
    nr = subprocess.run(native_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, cwd=str(REPO))
    run.logs.append(f"[native workflow] rc={nr.returncode}\nSTDERR:\n{nr.stderr[-1200:]}\nSTDOUT:\n{nr.stdout[-1200:]}")
    native_result = {}
    for line in reversed((nr.stdout or "").strip().splitlines()):
        try:
            native_result = json.loads(line)
            break
        except Exception:
            continue
    recs = run.out_records()
    result["native_workflow"] = {"returncode": nr.returncode, "ok": native_result.get("ok"),
                                  "error": native_result.get("error"), "flowTree": native_result.get("flowTree"),
                                  "log_tail": (native_result.get("logs") or [])[-6:]}
    run.check("native workflow.json: WorkflowEngine real run exit 0 with parameter override",
              nr.returncode == 0 and native_result.get("ok") is True, rc=nr.returncode,
              error=native_result.get("error"), stderr_tail=nr.stderr[-400:])
    run.check("native workflow.json wrote the exact overridden text through the real window",
              len(recs) == before_native + 1 and recs[-1].get("content") == text_native,
              before=before_native, after=len(recs), err=native_result.get("error"))
    run.check("native workflow log shows start→wait→setValue→wait→click chain completed",
              any("流程运行完成" in str(l.get("message", "")) for l in (native_result.get("logs") or []))
              and any("uia.setValue" in str(l.get("message", "")) or "写入成功" in str(l.get("message", "")) for l in (native_result.get("logs") or [])),
              logs=[str(l.get("message"))[:80] for l in (native_result.get("logs") or [])][:12])
    run.check("native workflow JSON builds the editor flow tree (ordered steps, no dangling edges)",
              bool((native_result.get("flowTree") or {}).get("ok")) and len((native_result.get("flowTree") or {}).get("orderedSteps") or []) >= 4,
              flowTree=native_result.get("flowTree"))

    # --- 4. safety: target button replaced by another Button at the same position ---
    run.stop_fixture()
    hwnd3, _ = run.start_fixture("swap-target", title=title, x=300, y=180)
    before = len(run.out_records())
    text5 = "这个参数绝不能被写进错误按钮产生的记录"
    r = run.run_replay(replay, {"text_1": text5}, "swapped-target")
    after = len(run.out_records())
    run.check("replay#4 renamed/swapped target button fails (exit != 0, no wrong click)",
              r.returncode != 0 and after == before, rc=r.returncode, before=before, after=after)
    run.check("failure log is clear (strict anchor / not found)",
              ("element_not_found" in (r.stderr + r.stdout)) or ("strict" in (r.stderr + r.stdout).lower()) or ("找不到" in (r.stderr + r.stdout)),
              tail=(r.stderr + r.stdout)[-300:])
    result["replay_stdout_last"] = r.stdout[-500:]

    # native workflow must also stop (failOnError) instead of reporting fake success
    nf = subprocess.run(native_cmd[:-2] + ["--var", "text_1=" + text5], capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=180, cwd=str(REPO))
    nf_result = {}
    for line in reversed((nf.stdout or "").strip().splitlines()):
        try:
            nf_result = json.loads(line)
            break
        except Exception:
            continue
    run.check("native workflow.json also fails on swapped target (no fake success, no write)",
              nf.returncode != 0 and nf_result.get("ok") is False and len(run.out_records()) == after
              and ("failOnError" in str(nf_result.get("error") or "") or "步骤失败" in str(nf_result.get("error") or "")
                   or "strict" in str(nf_result.get("error") or "").lower()
                   or "等待桌面元素超时" in str(nf_result.get("error") or "")),
              rc=nf.returncode, error=nf_result.get("error"))


if __name__ == "__main__":
    raise SystemExit(main())
