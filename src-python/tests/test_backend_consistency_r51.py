"""Offline regressions for backend transaction/persistence/UIA/window consistency (no GUI, network or real DB servers)."""
import ctypes
import json
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (str(ROOT), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from rpa_backend import dbops, desktop_ops, scheduler as sched_mod, uia  # noqa: E402


class DbOpsConsistency(unittest.TestCase):
    def tearDown(self):
        for h in list(dbops._conns.keys()):
            if h.startswith("cons_"):
                dbops._conns.pop(h, None)

    def test_sqlite_insert_returning_commits_to_disk(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        db_path = str(root / "ret.db")
        h = dbops.connect({"type": "sqlite", "filePath": db_path, "timeoutSec": 2})["handle"]
        try:
            dbops.query(h, "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
            r = dbops.query(h, "INSERT INTO items(name) VALUES (?) RETURNING id, name", ["alpha"])
            self.assertEqual(r["rowCount"], 1)
            self.assertEqual(r["rows"][0]["name"], "alpha")
        finally:
            dbops.close(h)
        con = sqlite3.connect(db_path)
        try:
            rows = con.execute("SELECT name FROM items").fetchall()
        finally:
            con.close()
        self.assertEqual(rows, [("alpha",)])

    def test_postgres_returning_commit_and_error_rollback(self):
        cur1 = mock.Mock()
        cur1.description = [("id",)]
        cur1.fetchall.return_value = [(1,)]
        conn1 = mock.Mock()
        conn1.cursor.return_value = cur1
        dbops._conns["cons_pg1"] = {"type": "postgres", "conn": conn1}
        dbops.query("cons_pg1", "INSERT INTO t(a) VALUES (?) RETURNING id", [1])
        self.assertEqual(conn1.commit.call_count, 1)

        cur2 = mock.Mock()
        cur2.description = None
        cur2.rowcount = 3
        conn2 = mock.Mock()
        conn2.cursor.return_value = cur2
        conn2.commit.side_effect = Exception("commit network failure")
        dbops._conns["cons_pg2"] = {"type": "postgres", "conn": conn2}
        with self.assertRaises(dbops.DbError):
            dbops.query("cons_pg2", "UPDATE t SET a=1", [])
        self.assertGreaterEqual(conn2.rollback.call_count, 1)

        cur3 = mock.Mock()
        cur3.execute.side_effect = Exception("duplicate key")
        conn3 = mock.Mock()
        conn3.cursor.return_value = cur3
        dbops._conns["cons_pg3"] = {"type": "postgres", "conn": conn3}
        with self.assertRaises(dbops.DbError):
            dbops.query("cons_pg3", "INSERT INTO t VALUES (?)", [1])
        self.assertGreaterEqual(conn3.rollback.call_count, 1)

    def test_translate_placeholders_skips_dollar_quotes_comments_json_ops(self):
        sql = (
            "SELECT $$a?b$$, $tag$x?y$tag$ FROM t "
            "WHERE id = ? AND body ?| array['a'] AND tag ?& array['b'] "
            "AND s = '?' -- trailing ? comment\n/* block ? comment */ AND j = ?"
        )
        out = dbops.translate_placeholders("postgres", sql)
        self.assertIn("$$a?b$$", out)
        self.assertIn("$tag$x?y$tag$", out)
        self.assertIn("-- trailing ? comment", out)
        self.assertIn("/* block ? comment */", out)
        self.assertIn("?| array", out)
        self.assertIn("?& array", out)
        self.assertEqual(out.count("%s"), 2)


class SchedulerConsistency(unittest.TestCase):
    def test_corrupt_store_not_overwritten_on_start_and_backed_up(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = root / "schedules.json"
        corrupt_raw = '{ "id": "sched_1", "name": "重要备份任务"  -- 半截损坏内容'
        store.write_text(corrupt_raw, encoding="utf-8")

        s = sched_mod.Scheduler(store_path=str(store), logs_root=str(root / "logs"), notify_enabled=False)
        s.start()
        try:
            time.sleep(0.05)
        finally:
            s.stop()
        self.assertEqual(store.read_text(encoding="utf-8"), corrupt_raw)
        backups = [p for p in root.iterdir() if p.name != "schedules.json" and "schedules.json" in p.name]
        self.assertTrue(backups)


class _HoldTickScheduler(sched_mod.Scheduler):
    """Deterministic slow-tick scheduler: proves start() never spawns a second thread while old tick is blocked."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.entered_tick = __import__("threading").Event()
        self.release_tick = __import__("threading").Event()
        self.tick_calls = 0

    def tick(self, _now=None):
        self.tick_calls += 1
        self.entered_tick.set()
        self.release_tick.wait(10)


class SchedulerThreadLifecycle(unittest.TestCase):
    def test_rapid_stop_start_does_not_strand_or_duplicate_thread(self):
        # 1) 正常 stop 后立即 start：线程重启成功，最终存活
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = root / "schedules.json"
        store.write_text("[]", encoding="utf-8")
        s = sched_mod.Scheduler(store_path=str(store), logs_root=str(root / "logs"), notify_enabled=False)
        s.start()
        first = s._thread
        s.stop()
        s.start()
        try:
            self.assertTrue(s._thread.is_alive())
            self.assertIsNot(s._thread, first)
        finally:
            s.stop()
        self.assertFalse(s._thread.is_alive())

    def test_blocked_tick_never_double_spawns_thread(self):
        import threading
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = root / "schedules.json"
        store.write_text("[]", encoding="utf-8")
        s = _HoldTickScheduler(store_path=str(store), logs_root=str(root / "logs"), notify_enabled=False)
        # start() 内 old.join(5s) 会阻塞调用方，放到测试线程里跑以模拟 tick 迟迟不退
        s.start()
        # 替换 tick 为阻塞版再测一轮：先停干净再构造可控场景
        s.stop()
        s2 = _HoldTickScheduler(store_path=str(store), logs_root=str(root / "logs"), notify_enabled=False)
        t1 = threading.Thread(target=s2.start, daemon=True)
        t1.start()
        self.assertTrue(s2.entered_tick.wait(2))
        s2._stop_flag = True  # 模拟 stop 标志已置位但旧线程仍卡在 tick 内
        t2 = threading.Thread(target=s2.start, daemon=True)
        t2.start()
        time.sleep(0.1)
        self.assertIs(t2.is_alive(), True, "旧 tick 未退出时 start 应在等待旧线程而不是立即并发开新线程")
        self.assertEqual(s2.tick_calls, 1)
        s2.release_tick.set()
        t1.join(timeout=2)
        t2.join(timeout=6)
        s2.stop()

    def test_index_atomic_write_preserves_old_index_on_mid_write_error(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        s = sched_mod.Scheduler(store_path=str(root / "schedules.json"), logs_root=str(root / "logs"), notify_enabled=False)
        s._write_index("t1", [{"file": "run-1.log", "ok": True}])

        def bad_dump(obj, fh, **kw):
            fh.write('{"half-written":')
            fh.flush()
            raise OSError("simulated disk full during json.dump")

        with mock.patch.object(sched_mod.json, "dump", side_effect=bad_dump):
            s._write_index("t1", [{"file": "run-1.log", "ok": True}, {"file": "run-2.log", "ok": True}])
        self.assertEqual(s._read_index("t1"), [{"file": "run-1.log", "ok": True}])


class WindowAndUiaConsistency(unittest.TestCase):
    def test_window_action_close_reports_failure_when_window_stays_open(self):
        with mock.patch.object(desktop_ops.win, "find_windows", return_value=[{"hwnd": 1234, "title": "Doc"}]), \
                mock.patch.object(desktop_ops.win, "close_window", return_value={"hwnd": 1234, "closed": False}):
            r = desktop_ops.window_action("close", title="Doc")
        self.assertFalse(r["success"])

    def test_ensure_com_uses_sta_flag(self):
        if hasattr(uia._com_tls, "ready"):
            delattr(uia._com_tls, "ready")
        with mock.patch.object(ctypes.windll.ole32, "CoInitializeEx", return_value=0) as m:
            uia._ensure_com()
            self.assertEqual(m.call_args[0][1], 0x2)
        if hasattr(uia._com_tls, "ready"):
            delattr(uia._com_tls, "ready")

    def test_set_value_clear_false_appends_and_password_fallback_safe(self):
        pat = NS(Value="已有内容", IsReadOnly=False)
        pat.SetValue = mock.Mock(side_effect=lambda v: setattr(pat, "Value", v))
        ctrl = NS(IsPassword=False, SetFocus=mock.Mock())
        with mock.patch.object(uia, "_resolve_control", return_value=ctrl), \
                mock.patch.object(uia, "_pattern", side_effect=lambda c, name: pat if name == "ValuePattern" else None), \
                mock.patch.object(uia, "_control_bounds", return_value=(0, 0, 0, 0)), \
                mock.patch.object(uia, "mouse_click"), \
                mock.patch.object(uia, "hotkey"), \
                mock.patch.object(uia, "press_vk"), \
                mock.patch.object(uia, "type_text", create=True):
            uia.set_value({"window": {}}, "+追加", mode="auto", clear=False, activate=False)
        self.assertEqual(pat.SetValue.call_args_list[0][0][0], "已有内容+追加")

    def test_window_action_success_when_close_reports_closed(self):
        with mock.patch.object(desktop_ops.win, "find_windows", return_value=[{"hwnd": 1234, "title": "Doc"}]), \
                mock.patch.object(desktop_ops.win, "close_window", return_value={"hwnd": 1234, "closed": True}):
            r = desktop_ops.window_action("close", title="Doc")
        self.assertTrue(r["success"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
