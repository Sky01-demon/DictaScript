"""原子覆盖写回归：只在独立临时目录合成，不接触业务文件。

运行：
    python -I -B src-python/tests/test_fs_atomic_write.py
"""
from __future__ import annotations

import base64
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_repo_root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_repo_root / "src-python"))
from rpa_backend import fsops  # noqa: E402


class AtomicWriteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="dicta-atomic-write-")
        self.root = Path(self._tmp.name)
        self.dir = self.root / "中文目录"
        self.dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _raw(self, name: str, data: bytes) -> Path:
        p = self.dir / name
        p.write_bytes(data)
        return p

    def _temp_leftovers(self) -> list[str]:
        return [p.name for p in self.dir.iterdir() if p.name.startswith(".dicta-write-")]

    # ---------- 正常行为 ----------
    def test_normal_overwrite_new_and_chinese_path(self) -> None:
        target = self.dir / "数据.txt"
        r1 = fsops.write_file(str(target), "第一版", "utf-8", "overwrite")
        self.assertEqual(r1, {"success": True, "bytes": len("第一版".encode("utf-8"))})
        self.assertEqual(target.read_text(encoding="utf-8"), "第一版")

        r2 = fsops.write_file(str(target), "第二版", "utf-8", "overwrite")
        self.assertEqual(r2["bytes"], len("第二版".encode("utf-8")))
        self.assertEqual(target.read_text(encoding="utf-8"), "第二版")
        self.assertEqual(self._temp_leftovers(), [])

        nested = self.dir / "子目录" / "new.txt"
        r3 = fsops.write_file(str(nested), "新建", "utf-8", "overwrite")
        self.assertTrue(r3["success"])
        self.assertEqual(nested.read_text(encoding="utf-8"), "新建")

    def test_append_semantics_preserved(self) -> None:
        target = self.dir / "append.txt"
        fsops.write_file(str(target), "A", "utf-8", "overwrite")
        r = fsops.write_file(str(target), "BC", "utf-8", "append")
        self.assertEqual(r["bytes"], 2)
        self.assertEqual(target.read_text(encoding="utf-8"), "ABC")
        self.assertEqual(self._temp_leftovers(), [])

    def test_encoding_bom_gbk_and_base64(self) -> None:
        bom = self.dir / "bom.txt"
        fsops.write_file(str(bom), "中文", "utf-8-sig", "overwrite")
        self.assertEqual(bom.read_bytes(), "中文".encode("utf-8-sig"))

        gbk = self.dir / "gbk.txt"
        fsops.write_file(str(gbk), "中文", "gbk", "overwrite")
        self.assertEqual(gbk.read_bytes().decode("gbk"), "中文")

        b64 = self.dir / "b64.bin"
        raw = b"\x00\x01\xff\x10" + "内容".encode("utf-8")
        r = fsops.write_file(str(b64), base64.b64encode(raw).decode("ascii"), "base64", "overwrite")
        self.assertEqual(r["bytes"], len(raw))
        self.assertEqual(b64.read_bytes(), raw)

    # ---------- 中断 / 失败保持原内容并清理临时物 ----------
    def test_write_interruption_preserves_original_and_cleans_temp(self) -> None:
        old = b"0123456789abcde"  # 15 字节
        target = self._raw("target.txt", old)
        real_write = os.write

        def broken_write(fd, data):
            real_write(fd, bytes(data)[:3])
            raise OSError(28, "simulated disk full")

        with mock.patch.object(fsops.os, "write", side_effect=broken_write):
            with self.assertRaises(OSError):
                fsops.write_file(str(target), "NEW-CONTENT-LONG", "utf-8", "overwrite")
        self.assertEqual(target.read_bytes(), old)
        self.assertEqual(self._temp_leftovers(), [])

    def test_short_writes_are_completed(self) -> None:
        target = self._raw("short.txt", b"OLD")
        real_write = os.write

        def short_write(fd, data):
            return real_write(fd, bytes(data)[:2])

        with mock.patch.object(fsops.os, "write", side_effect=short_write):
            res = fsops.write_file(str(target), "ABCDEFGH", "utf-8", "overwrite")
        self.assertTrue(res["success"])
        self.assertEqual(target.read_bytes(), b"ABCDEFGH")
        self.assertEqual(self._temp_leftovers(), [])

    def test_fsync_failure_preserves_original(self) -> None:
        old = b"OLD-FSYNC"
        target = self._raw("fsync.txt", old)
        with mock.patch.object(fsops.os, "fsync", side_effect=OSError(5, "simulated fsync failure")):
            with self.assertRaises(OSError):
                fsops.write_file(str(target), "NEW", "utf-8", "overwrite")
        self.assertEqual(target.read_bytes(), old)
        self.assertEqual(self._temp_leftovers(), [])

    def test_close_failure_preserves_original(self) -> None:
        old = b"OLD-CLOSE"
        target = self._raw("close.txt", old)
        real_close = os.close
        def failing_close(fd):
            real_close(fd)
            raise OSError(5, "simulated close failure")

        with mock.patch.object(fsops.os, "close", side_effect=failing_close):
            with self.assertRaises(OSError):
                fsops.write_file(str(target), "NEW", "utf-8", "overwrite")
        self.assertEqual(target.read_bytes(), old)
        self.assertEqual(self._temp_leftovers(), [])

    def test_replace_failure_preserves_original(self) -> None:
        old = b"OLD-REPLACE"
        target = self._raw("replace.txt", old)
        with mock.patch.object(fsops, "_commit_overwrite", side_effect=PermissionError("simulated replace failure")):
            with self.assertRaises(OSError):
                fsops.write_file(str(target), "NEW", "utf-8", "overwrite")
        self.assertEqual(target.read_bytes(), old)
        self.assertEqual(self._temp_leftovers(), [])

    def test_zero_write_preserves_original(self) -> None:
        target = self._raw("target.txt", b"OLD")
        with mock.patch.object(fsops.os, "write", return_value=0):
            with self.assertRaises(OSError):
                fsops.write_file(str(target), "NEW")
        self.assertEqual(target.read_bytes(), b"OLD")
        self.assertEqual(self._temp_leftovers(), [])

    def test_initial_write_failure_leaves_no_target(self) -> None:
        target = self.dir / "missing.txt"
        with mock.patch.object(fsops.os, "replace", side_effect=PermissionError("mock")):
            with self.assertRaises(OSError):
                fsops.write_file(str(target), "NEW")
        self.assertFalse(target.exists())
        self.assertEqual(self._temp_leftovers(), [])

    def test_failed_write_then_retry_succeeds(self) -> None:
        old = b"OLD-RETRY"
        target = self._raw("retry.txt", old)
        with mock.patch.object(fsops.os, "write", side_effect=OSError(28, "simulated disk full")):
            with self.assertRaises(OSError):
                fsops.write_file(str(target), "NEW-RETRY", "utf-8", "overwrite")
        self.assertEqual(target.read_bytes(), old)
        res = fsops.write_file(str(target), "NEW-RETRY", "utf-8", "overwrite")
        self.assertTrue(res["success"])
        self.assertEqual(target.read_bytes(), b"NEW-RETRY")
        self.assertEqual(self._temp_leftovers(), [])

    def test_temp_file_is_exclusive_and_in_target_directory(self) -> None:
        target = self._raw("same-dir.txt", b"OLD")
        seen: list[str] = []
        real_write = os.write

        def spy_write(fd, data):
            if not seen:
                seen.extend(p.name for p in self.dir.iterdir() if p.name.startswith(".dicta-write-"))
            return real_write(fd, data)

        with mock.patch.object(fsops.os, "write", side_effect=spy_write):
            fsops.write_file(str(target), "NEW", "utf-8", "overwrite")
        self.assertTrue(seen, "未在同目录看到临时文件")
        self.assertEqual(target.read_bytes(), b"NEW")
        self.assertEqual(self._temp_leftovers(), [])

    # ---------- 只读 / 类型 / 链接兼容 ----------
    def test_readonly_target_rejected_and_preserved(self) -> None:
        old = b"OLD-RO"
        target = self._raw("readonly.txt", old)
        os.chmod(target, stat.S_IREAD)
        try:
            with self.assertRaises((PermissionError, OSError)):
                fsops.write_file(str(target), "NEW", "utf-8", "overwrite")
            self.assertEqual(target.read_bytes(), old)
            self.assertEqual(self._temp_leftovers(), [])
        finally:
            os.chmod(target, stat.S_IWRITE | stat.S_IREAD)

    def test_directory_target_rejected_and_preserved(self) -> None:
        d = self.dir / "target_dir"
        d.mkdir()
        with self.assertRaises((OSError, ValueError)):
            fsops.write_file(str(d), "NEW", "utf-8", "overwrite")
        self.assertTrue(d.is_dir())
        self.assertEqual(self._temp_leftovers(), [])

    def test_hardlink_target_rejected_and_preserved(self) -> None:
        old = b"OLD-HARDLINK"
        target = self._raw("hard-orig.txt", old)
        alias = self.dir / "hard-alias.txt"
        try:
            os.link(target, alias)
        except OSError as exc:
            self.skipTest(f"当前环境无法创建硬链接: {exc}")
        with self.assertRaises(OSError) as ctx:
            fsops.write_file(str(alias), "NEW", "utf-8", "overwrite")
        self.assertIn("硬链接", str(ctx.exception))
        self.assertEqual(target.read_bytes(), old)
        self.assertEqual(alias.read_bytes(), old)
        self.assertTrue(os.path.samefile(target, alias))
        self.assertEqual(self._temp_leftovers(), [])

    def test_symlink_target_preserves_link_and_updates_target(self) -> None:
        real = self._raw("real-target.txt", b"OLD-SYMLINK")
        link = self.dir / "link.txt"
        try:
            os.symlink(str(real), str(link))
        except OSError as exc:
            self.skipTest(f"当前环境无法创建符号链接: {exc}")
        res = fsops.write_file(str(link), "NEW-SYMLINK", "utf-8", "overwrite")
        self.assertTrue(res["success"])
        self.assertTrue(os.path.islink(link), "符号链接本身被替换掉了")
        self.assertEqual(real.read_text(encoding="utf-8"), "NEW-SYMLINK")
        self.assertEqual(link.read_text(encoding="utf-8"), "NEW-SYMLINK")
        self.assertEqual(self._temp_leftovers(), [])

    def test_broken_symlink_target_rejected(self) -> None:
        missing = self.root / "missing-target.txt"
        link = self.dir / "broken-link.txt"
        try:
            os.symlink(str(missing), str(link))
        except OSError as exc:
            self.skipTest(f"当前环境无法创建符号链接: {exc}")
        with self.assertRaises(OSError):
            fsops.write_file(str(link), "NEW", "utf-8", "overwrite")
        self.assertTrue(os.path.lexists(link), "失效符号链接不应被替换/删除")
        self.assertFalse(missing.exists(), "不应通过失效链接创建新目标")
        self.assertEqual(self._temp_leftovers(), [])

    @unittest.skipIf(os.name == "nt", "POSIX 权限位语义")
    def test_existing_mode_preserved_on_posix(self) -> None:
        target = self._raw("mode.txt", b"OLD-MODE")
        os.chmod(target, 0o640)
        fsops.write_file(str(target), "NEW-MODE", "utf-8", "overwrite")
        self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o640)


if __name__ == "__main__":
    unittest.main(verbosity=2)
