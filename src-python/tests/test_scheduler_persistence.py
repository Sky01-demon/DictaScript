"""Scheduler persistence failure regression (temp dirs only; no real app data).

Run: python -I -B src-python/tests/test_scheduler_persistence.py
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

_repo_root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_repo_root / "src-python"))
from rpa_backend import scheduler as sched_mod  # noqa: E402


class SchedulerPersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="dicta-sched-persist-")
        self.root = Path(self._tmp.name)
        self.store = str(self.root / "schedules.json")
        self.logs = str(self.root / "schedule-logs")
        self.wf = self.root / "flow.rpa.json"
        self.wf.write_text(json.dumps({"nodes": [], "edges": []}), encoding="utf-8")
        self.sched = self._new_scheduler()

    def tearDown(self) -> None:
        try:
            self.sched.stop()
        except Exception:
            pass
        shutil.rmtree(self.root, ignore_errors=True)
        self._tmp.cleanup()

    def _new_scheduler(self):
        s = sched_mod.Scheduler(store_path=self.store, logs_root=self.logs, app_version="test", notify_enabled=False)
        s.load()
        s._rebuild()
        return s

    def _task(self, **extra):
        t = {
            "name": "持久化任务", "workflowPath": str(self.wf), "type": "interval", "minutes": 60,
            "enabled": True, "retryTimes": 0, "retryIntervalSeconds": 30, "disableAfterFailures": 0,
        }
        t.update(extra)
        return t

    def _events(self, etype=None):
        evs = self.sched.poll_events(0)["events"]
        return [e for e in evs if etype is None or e["type"] == etype]

    def _disk_tasks(self):
        with open(self.store, "r", encoding="utf-8") as fh:
            return json.load(fh)

    def _fail_store_replace(self):
        real_replace = os.replace
        store_abs = os.path.abspath(self.store)

        def fake_replace(src, dst, *a, **kw):
            if os.path.abspath(str(dst)) == store_abs:
                raise OSError(28, "simulated disk full on schedules.json")
            return real_replace(src, dst, *a, **kw)

        return mock.patch.object(sched_mod.os, "replace", side_effect=fake_replace)

    def _listing(self):
        return sorted(os.listdir(self.root))

    def _assert_persist_error(self, exc) -> None:
        self.assertEqual(exc.code, "scheduler_persist_failed")
        self.assertIn("原任务设置仍然有效", exc.message)
        self.assertNotIn("当前内存", exc.message)
        self.assertNotIn(str(self.root), exc.message)

    def test_toggle_disable_persist_failure_rolls_back_and_reloads_enabled(self) -> None:
        task = self.sched.create(self._task(name="停用落盘失败"))
        tid = task["id"]
        disk_before = self._disk_tasks()
        next_before = dict(self.sched.next_fire)
        updated_before = len(self._events("updated"))
        entries_before = self._listing()
        with self._fail_store_replace():
            with self.assertRaises(sched_mod.SchedulerError) as ctx:
                self.sched.toggle(tid, False)
        self._assert_persist_error(ctx.exception)
        self.assertTrue(next(x for x in self.sched.list_tasks() if x["id"] == tid)["enabled"])
        self.assertEqual(self.sched.next_fire, next_before)
        self.assertEqual(self._disk_tasks(), disk_before)
        self.assertEqual(len(self._events("updated")), updated_before)
        self.assertEqual(self._listing(), entries_before)
        # 失败后立刻重载：磁盘原有配置仍然启用
        self.assertTrue(self._new_scheduler().list_tasks()[0]["enabled"])
        # 解除故障后正常停用并重载确认已落盘
        off = self.sched.toggle(tid, False)
        self.assertFalse(off["enabled"])
        self.assertFalse(self._new_scheduler().list_tasks()[0]["enabled"])

    def test_create_update_remove_persist_failure_rollback(self) -> None:
        task = self.sched.create(self._task(name="原任务"))
        tid = task["id"]
        tasks_before = self.sched.list_tasks()
        next_before = dict(self.sched.next_fire)
        disk_before = self._disk_tasks()
        updated_before = len(self._events("updated"))
        entries_before = self._listing()

        with self._fail_store_replace():
            with self.assertRaises(sched_mod.SchedulerError) as ctx:
                self.sched.create(self._task(name="不应出现"))
            self._assert_persist_error(ctx.exception)
            self.assertEqual(self.sched.list_tasks(), tasks_before)
            self.assertEqual(self.sched.next_fire, next_before)
            self.assertEqual(self._disk_tasks(), disk_before)
            self.assertEqual(len(self._events("updated")), updated_before)
            self.assertEqual(self._listing(), entries_before)

            with self.assertRaises(sched_mod.SchedulerError):
                self.sched.update(tid, {"name": "不应改名", "minutes": 5})
            self.assertEqual(self.sched.list_tasks(), tasks_before)
            self.assertEqual(self.sched.next_fire, next_before)
            self.assertEqual(self._disk_tasks(), disk_before)
            self.assertEqual(len(self._events("updated")), updated_before)
            self.assertEqual(self._listing(), entries_before)

            tdir = self.root / "schedule-logs" / tid
            tdir.mkdir(parents=True, exist_ok=True)
            marker = tdir / "keep.log"
            marker.write_text("KEEP", encoding="utf-8")
            entries_before_remove = self._listing()
            with self.assertRaises(sched_mod.SchedulerError):
                self.sched.remove(tid)
            self.assertIn(tid, [x["id"] for x in self.sched.list_tasks()])
            self.assertEqual(self.sched.next_fire, next_before)
            self.assertEqual(self._disk_tasks(), disk_before)
            self.assertEqual(len(self._events("updated")), updated_before)
            self.assertTrue(marker.is_file(), "保存失败时日志目录被提前清理")
            self.assertEqual(self._listing(), entries_before_remove)

        # 失败后立刻重载，磁盘配置仍是原任务
        self.assertEqual(self._new_scheduler().list_tasks(), tasks_before)
        # 成功删除后才清日志目录
        ok = self.sched.remove(tid)
        self.assertTrue(ok["success"])
        self.assertNotIn(tid, [x["id"] for x in self.sched.list_tasks()])
        self.assertFalse(tdir.exists())

    def test_toggle_persist_failure_preserves_pending_retry(self) -> None:
        task = self.sched.create(self._task(name="保留重试", retryTimes=1, retryIntervalSeconds=30))
        tid = task["id"]
        self.assertTrue(self.sched.run_now(tid)["success"])
        run_id = [e["data"] for e in self._events("run")][-1]["runId"]
        self.assertTrue(self.sched.finish_run(run_id, False, "步骤失败", now=time.time() + 1)["success"])
        retry_before = dict(self.sched.retry_due)
        next_before = dict(self.sched.next_fire)
        self.assertIn(tid, retry_before)
        updated_before = len(self._events("updated"))
        entries_before = self._listing()

        with self._fail_store_replace():
            with self.assertRaises(sched_mod.SchedulerError) as ctx:
                self.sched.toggle(tid, False)
        self._assert_persist_error(ctx.exception)
        self.assertEqual(self.sched.retry_due, retry_before)
        self.assertEqual(self.sched.next_fire, next_before)
        self.assertTrue(next(x for x in self.sched.list_tasks() if x["id"] == tid)["enabled"])
        self.assertEqual(len(self._events("updated")), updated_before)
        self.assertEqual(self._listing(), entries_before)
        self.assertIn(tid, self.sched.status()["pendingRetries"])

    def test_persist_failure_preserves_preexisting_tmp_and_removes_only_own_temp(self) -> None:
        task = self.sched.create(self._task(name="已有临时文件"))
        tid = task["id"]
        legacy_tmp = Path(self.store + ".tmp")
        legacy_tmp.write_text("PRE-EXISTING", encoding="utf-8")
        entries_before = self._listing()

        # 本次临时文件尚未创建时失败：不能误删同名的既有 .tmp
        with mock.patch.object(sched_mod.tempfile, "mkstemp", side_effect=OSError(28, "simulated open failure")):
            with self.assertRaises(sched_mod.SchedulerError) as ctx:
                self.sched.toggle(tid, False)
        self._assert_persist_error(ctx.exception)
        self.assertEqual(legacy_tmp.read_text(encoding="utf-8"), "PRE-EXISTING")
        self.assertEqual(self._listing(), entries_before)
        self.assertTrue(next(x for x in self.sched.list_tasks() if x["id"] == tid)["enabled"])

        # 写入后失败：只清理本次创建的唯一临时文件
        with mock.patch.object(sched_mod.json, "dump", side_effect=OSError(28, "simulated write failure")):
            with self.assertRaises(sched_mod.SchedulerError) as ctx:
                self.sched.toggle(tid, False)
        self._assert_persist_error(ctx.exception)
        self.assertEqual(legacy_tmp.read_text(encoding="utf-8"), "PRE-EXISTING")
        self.assertEqual(self._listing(), entries_before)
        self.assertTrue(next(x for x in self.sched.list_tasks() if x["id"] == tid)["enabled"])

        # 替换失败：只清理本次创建的唯一临时文件，不触碰既有 .tmp
        with self._fail_store_replace():
            with self.assertRaises(sched_mod.SchedulerError) as ctx:
                self.sched.toggle(tid, False)
        self._assert_persist_error(ctx.exception)
        self.assertEqual(legacy_tmp.read_text(encoding="utf-8"), "PRE-EXISTING")
        self.assertEqual(self._listing(), entries_before)
        self.assertTrue(next(x for x in self.sched.list_tasks() if x["id"] == tid)["enabled"])

        # 成功保存也保留既有 .tmp，且目录中没有本次临时文件残留
        off = self.sched.toggle(tid, False)
        self.assertFalse(off["enabled"])
        self.assertEqual(legacy_tmp.read_text(encoding="utf-8"), "PRE-EXISTING")
        self.assertEqual(self._listing(), entries_before)

    def test_expired_once_nested_schedule_persist_failure_rolls_back(self) -> None:
        # create 过期 once：_schedule_one 自动停用必须与本次 create 一起原子提交
        past = sched_mod.iso_now(time.time() - 3600)
        before_tasks = self.sched.list_tasks()
        disk_before = self._disk_tasks()
        updated_before = len(self._events("updated"))
        entries_before = self._listing()
        with self._fail_store_replace():
            with self.assertRaises(sched_mod.SchedulerError) as ctx:
                self.sched.create(self._task(name="过期一次", type="once", fireAt=past))
        self._assert_persist_error(ctx.exception)
        self.assertEqual(self.sched.list_tasks(), before_tasks)
        self.assertEqual(self._disk_tasks(), disk_before)
        self.assertEqual(len(self._events("updated")), updated_before)
        self.assertEqual(self._listing(), entries_before)

        # toggle 启用已过期 once：嵌套自动停用失败时恢复原来的 disabled 状态
        once = self.sched.create(self._task(name="过期一次2", type="once", fireAt=past, enabled=False))
        tid = once["id"]
        self.assertFalse(once["enabled"])
        before_tasks = self.sched.list_tasks()
        disk_before = self._disk_tasks()
        updated_before = len(self._events("updated"))
        entries_before = self._listing()
        with self._fail_store_replace():
            with self.assertRaises(sched_mod.SchedulerError):
                self.sched.toggle(tid, True)
        self.assertEqual(self.sched.list_tasks(), before_tasks)
        self.assertEqual(self._disk_tasks(), disk_before)
        self.assertEqual(len(self._events("updated")), updated_before)
        self.assertEqual(self._listing(), entries_before)

    def test_expired_once_nested_schedule_success_saves_once(self) -> None:
        past = sched_mod.iso_now(time.time() - 3600)
        updated_before = len(self._events("updated"))
        once = self.sched.create(self._task(name="成功过期一次", type="once", fireAt=past))
        self.assertFalse(once["enabled"])
        self.assertIn("过期", once["lastRun"]["message"])
        self.assertNotIn(once["id"], self.sched.status()["nextFire"])
        self.assertEqual(len(self._events("updated")), updated_before + 1)
        reloaded = self._new_scheduler().list_tasks()[0]
        self.assertFalse(reloaded["enabled"])
        self.assertIn("过期", reloaded["lastRun"]["message"])

    def test_corrupt_load_backup_and_no_automatic_overwrite(self) -> None:
        bad = '{"broken": '
        Path(self.store).write_text(bad, encoding="utf-8")
        s = self._new_scheduler()
        self.assertTrue(s._load_failed)
        self.assertEqual(Path(self.store).read_text(encoding="utf-8"), bad)
        self.assertTrue(list(self.root.glob("schedules.json.corrupt-*.bak")))
        self.assertEqual(s.list_tasks(), [])

    def test_start_survives_persist_failure_and_background_finish_still_completes(self) -> None:
        task = self.sched.create(self._task(name="后台任务", retryTimes=1))
        tid = task["id"]
        with self._fail_store_replace():
            # 启动重建落盘失败不应让调度线程起不来
            s2 = self._new_scheduler()
            with mock.patch.dict(os.environ, {"DICTASCRIPT_RUNTIME_MODE": "editor"}):
                s2.start()
            try:
                self.assertIsNotNone(s2._thread)
                self.assertTrue(s2._thread.is_alive())
            finally:
                s2.stop()
            # finish 落盘失败仍应完成内存收尾/日志/重试安排，而不是抛给运行器
            run = self.sched.run_now(tid)
            self.assertTrue(run["success"])
            ev = self._events("run")[-1]["data"]
            fin = self.sched.finish_run(ev["runId"], False, "步骤失败", now=time.time() + 1)
            self.assertTrue(fin["success"])
            cur = next(x for x in self.sched.list_tasks() if x["id"] == tid)
            self.assertFalse(cur["lastRun"]["success"])
            self.assertEqual(cur["consecutiveFailures"], 1)
            self.assertIn(tid, self.sched.status()["pendingRetries"])
            self.assertIsNone(self.sched.run_source(ev["runId"]))
            logs = self.sched.list_run_logs(tid)["runs"]
            self.assertTrue(logs and logs[0]["success"] is False)

    def test_tick_once_disable_survives_persist_failure(self) -> None:
        once = self.sched.create(self._task(name="一次任务", type="once", fireAt=sched_mod.iso_now(time.time() + 3600)))
        tid = once["id"]
        t0 = time.time()
        self.sched.next_fire[tid] = t0 + 10
        with self._fail_store_replace():
            self.sched.tick(t0 + 11)
        cur = next(x for x in self.sched.list_tasks() if x["id"] == tid)
        self.assertFalse(cur["enabled"])
        self.assertTrue(any(e["data"].get("taskId") == tid for e in self._events("run")))

    def test_normal_crud_roundtrip_and_temp_cleanup(self) -> None:
        t = self.sched.create(self._task(name="正常任务"))
        tid = t["id"]
        entries_before = self._listing()
        self.sched.update(tid, {"name": "改名", "minutes": 5})
        self.assertEqual(self._listing(), entries_before)
        self.sched.toggle(tid, False)
        self.assertFalse(self._new_scheduler().list_tasks()[0]["enabled"])
        self.assertEqual(self._listing(), entries_before)
        self.sched.toggle(tid, True)
        self.assertTrue(self._new_scheduler().list_tasks()[0]["enabled"])
        self.assertEqual(self._listing(), entries_before)
        self.sched.remove(tid)
        self.assertEqual(self._new_scheduler().list_tasks(), [])
        self.assertEqual(self._listing(), entries_before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
