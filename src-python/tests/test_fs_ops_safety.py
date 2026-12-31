"""文件复制/移动的数据保护回归（只在独立临时目录合成，不接触真实业务文件）。

兼容两种运行方式（导入路径由 __file__ 自定位，不读取 sys.argv）：
    python -I -B src-python/tests/test_fs_ops_safety.py
    python -m unittest discover -s src-python/tests -p test_fs_ops_safety.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

_repo_root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_repo_root / "src-python"))
from rpa_backend import fsops  # noqa: E402


class FsTransferSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="dicta-fs-safety-")
        self.root = Path(self._tmp.name)
        self.work = self.root / "work"
        self.work.mkdir(parents=True, exist_ok=True)
        self._links: list[Path] = []

    def tearDown(self) -> None:
        # 先拆掉自建的目录联接/符号链接，避免清理时跟随到目标目录。
        for link in reversed(self._links):
            try:
                if os.path.lexists(link):
                    try:
                        os.rmdir(link)
                    except OSError:
                        try:
                            os.unlink(link)
                        except OSError:
                            pass
            except Exception:
                pass
        try:
            shutil.rmtree(self.root, ignore_errors=True)
        except Exception:
            pass
        self._tmp.cleanup()

    def _file(self, path: Path, text: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def _link_dir(self, link: Path, target: Path) -> None:
        """创建真实的目录联接（Windows）或目录符号链接（其他系统）；环境不允许时跳过该用例。"""
        try:
            if os.name == "nt":
                try:
                    import _winapi  # type: ignore
                    _winapi.CreateJunction(str(target), str(link))
                except Exception:
                    os.symlink(str(target), str(link), target_is_directory=True)
            else:
                os.symlink(str(target), str(link), target_is_directory=True)
        except Exception as exc:
            self.skipTest(f"当前环境无法创建目录联接/符号链接: {exc}")
        self._links.append(link)

    def _hardlink(self, src: Path, dst: Path) -> None:
        try:
            os.link(str(src), str(dst))
        except Exception as exc:
            self.skipTest(f"当前环境无法创建硬链接: {exc}")

    def _assert_rejected(self, res: dict, *, keyword: str | None = None) -> None:
        self.assertFalse(res.get("success"), f"应拒绝但返回成功: {res}")
        err = str(res.get("error") or "")
        self.assertTrue(err, f"应返回中文错误: {res}")
        if keyword:
            self.assertIn(keyword, err, f"错误信息应说明原因({keyword}): {res}")

    # ---------- 同一文件 / 同一目录 ----------
    def test_move_same_file_is_rejected_and_preserved(self) -> None:
        src = self._file(self.work / "a.txt", "KEEP")
        res = fsops.move(str(src), str(src), True)
        self._assert_rejected(res, keyword="相同")
        self.assertTrue(src.is_file(), "源文件被删除")
        self.assertEqual(src.read_text(encoding="utf-8"), "KEEP")

    def test_copy_same_file_is_rejected_and_preserved(self) -> None:
        src = self._file(self.work / "a.txt", "KEEP")
        res = fsops.copy(str(src), str(src), True)
        self._assert_rejected(res, keyword="相同")
        self.assertEqual(src.read_text(encoding="utf-8"), "KEEP")

    def test_move_same_directory_is_rejected_and_preserved(self) -> None:
        src = self.work / "dir"
        self._file(src / "keep.txt", "KEEP")
        res = fsops.move(str(src), str(src), True)
        self._assert_rejected(res, keyword="相同")
        self.assertEqual((src / "keep.txt").read_text(encoding="utf-8"), "KEEP")

    def test_copy_same_directory_is_rejected_and_preserved(self) -> None:
        src = self.work / "dir"
        self._file(src / "keep.txt", "KEEP")
        res = fsops.copy(str(src), str(src), True)
        self._assert_rejected(res, keyword="相同")
        self.assertEqual((src / "keep.txt").read_text(encoding="utf-8"), "KEEP")

    # ---------- 等价路径 / Windows 大小写别名 ----------
    def test_equivalent_paths_are_rejected_and_preserved(self) -> None:
        src = self._file(self.work / "sub" / "a.txt", "KEEP")
        alias = self.work / "sub" / ".." / "sub" / "." / "a.txt"
        for fn in (fsops.move, fsops.copy):
            res = fn(str(src), str(alias), True)
            self._assert_rejected(res, keyword="相同")
            self.assertTrue(src.is_file())
            self.assertEqual(src.read_text(encoding="utf-8"), "KEEP")

    def test_case_alias_is_rejected_and_preserved(self) -> None:
        src = self._file(self.work / "Case.txt", "KEEP")
        alias = self.work / "case.TXT"
        if not alias.exists():
            self.skipTest("当前卷区分大小写")
        for fn in (fsops.move, fsops.copy):
            res = fn(str(src), str(alias), True)
            self._assert_rejected(res, keyword="相同")
            self.assertTrue(src.is_file())
            self.assertEqual(src.read_text(encoding="utf-8"), "KEEP")

    # ---------- 父子目录 / 嵌套 ----------
    def test_move_file_to_its_parent_directory_is_rejected_and_preserved(self) -> None:
        src = self._file(self.work / "sub" / "a.txt", "KEEP")
        res = fsops.move(str(src), str(self.work), True)
        self._assert_rejected(res)
        self.assertEqual(src.read_text(encoding="utf-8"), "KEEP")

    def test_move_directory_to_its_parent_directory_is_rejected_and_preserved(self) -> None:
        src = self.work / "sub"
        self._file(src / "a.txt", "KEEP")
        res = fsops.move(str(src), str(self.work), True)
        self._assert_rejected(res, keyword="包含源")
        self.assertEqual((src / "a.txt").read_text(encoding="utf-8"), "KEEP")

    def test_copy_directory_to_its_parent_directory_is_rejected_and_preserved(self) -> None:
        src = self.work / "sub"
        self._file(src / "a.txt", "KEEP")
        res = fsops.copy(str(src), str(self.work), True)
        self._assert_rejected(res, keyword="包含源")
        self.assertEqual((src / "a.txt").read_text(encoding="utf-8"), "KEEP")

    def test_copy_file_to_its_parent_directory_is_rejected_and_preserved(self) -> None:
        src = self._file(self.work / "sub" / "a.txt", "KEEP")
        res = fsops.copy(str(src), str(self.work), True)
        self._assert_rejected(res)
        self.assertEqual(src.read_text(encoding="utf-8"), "KEEP")

    def test_copy_directory_into_itself_is_rejected_and_preserved(self) -> None:
        src = self.work / "sub"
        self._file(src / "a.txt", "KEEP")
        target = src / "inner"
        res = fsops.copy(str(src), str(target), True)
        self._assert_rejected(res, keyword="内部")
        self.assertEqual((src / "a.txt").read_text(encoding="utf-8"), "KEEP")
        self.assertFalse(target.exists(), "嵌套目标不应被创建")

    def test_move_directory_into_itself_is_rejected_and_preserved(self) -> None:
        src = self.work / "sub"
        self._file(src / "a.txt", "KEEP")
        target = src / "inner"
        res = fsops.move(str(src), str(target), True)
        self._assert_rejected(res, keyword="内部")
        self.assertEqual((src / "a.txt").read_text(encoding="utf-8"), "KEEP")
        self.assertFalse(target.exists(), "嵌套目标不应被创建")

    # ---------- 正常路径 / overwrite 对照 ----------
    def test_same_prefix_sibling_is_allowed(self) -> None:
        src = self.work / "data"
        self._file(src / "a.txt", "KEEP")
        dst = self.work / "database"
        r1 = fsops.copy(str(src), str(dst), True)
        self.assertTrue(r1.get("success"), r1)
        self.assertEqual((dst / "a.txt").read_text(encoding="utf-8"), "KEEP")
        self.assertEqual((src / "a.txt").read_text(encoding="utf-8"), "KEEP")

        src2 = self.work / "data2"
        self._file(src2 / "b.txt", "MOVE")
        dst2 = self.work / "database2"
        r2 = fsops.move(str(src2), str(dst2), True)
        self.assertTrue(r2.get("success"), r2)
        self.assertEqual((dst2 / "b.txt").read_text(encoding="utf-8"), "MOVE")
        self.assertFalse(src2.exists())

    def test_overwrite_false_is_preserved(self) -> None:
        src = self._file(self.work / "src.txt", "SRC")
        dst = self._file(self.work / "dst.txt", "OLD")
        res_m = fsops.move(str(src), str(dst), False)
        self._assert_rejected(res_m, keyword="目标已存在")
        self.assertEqual(src.read_text(encoding="utf-8"), "SRC")
        self.assertEqual(dst.read_text(encoding="utf-8"), "OLD")

        res_c = fsops.copy(str(src), str(dst), False)
        self._assert_rejected(res_c, keyword="目标已存在")
        self.assertEqual(src.read_text(encoding="utf-8"), "SRC")
        self.assertEqual(dst.read_text(encoding="utf-8"), "OLD")

    def test_normal_overwrite_is_preserved(self) -> None:
        src = self._file(self.work / "src.txt", "NEW")
        dst = self._file(self.work / "dst.txt", "OLD")
        res = fsops.move(str(src), str(dst), True)
        self.assertTrue(res.get("success"), res)
        self.assertFalse(src.exists())
        self.assertEqual(dst.read_text(encoding="utf-8"), "NEW")

        sdir = self.work / "srcdir"
        self._file(sdir / "new.txt", "NEW")
        ddir = self.work / "dstdir"
        self._file(ddir / "old.txt", "OLD")
        res2 = fsops.copy(str(sdir), str(ddir), True)
        self.assertTrue(res2.get("success"), res2)
        self.assertEqual((ddir / "new.txt").read_text(encoding="utf-8"), "NEW")
        self.assertFalse((ddir / "old.txt").exists())
        self.assertTrue((sdir / "new.txt").is_file())

    def test_normal_copy_and_move_to_fresh_targets(self) -> None:
        src = self._file(self.work / "a.txt", "A")
        copy_dst = self.work / "b.txt"
        r1 = fsops.copy(str(src), str(copy_dst), True)
        self.assertTrue(r1.get("success"), r1)
        self.assertEqual(src.read_text(encoding="utf-8"), "A")
        self.assertEqual(copy_dst.read_text(encoding="utf-8"), "A")
        move_dst = self.work / "c.txt"
        r2 = fsops.move(str(src), str(move_dst), True)
        self.assertTrue(r2.get("success"), r2)
        self.assertFalse(src.exists())
        self.assertEqual(move_dst.read_text(encoding="utf-8"), "A")

    def test_hardlink_alias_is_rejected_and_preserved(self) -> None:
        src = self._file(self.work / "orig.txt", "KEEP")
        link = self.work / "alias.txt"
        self._hardlink(src, link)
        for fn in (fsops.move, fsops.copy):
            res = fn(str(src), str(link), True)
            self._assert_rejected(res, keyword="相同")
            self.assertEqual(src.read_text(encoding="utf-8"), "KEEP")
            self.assertEqual(link.read_text(encoding="utf-8"), "KEEP")

    def test_same_parent_rename_and_normal_directory_move_overwrite(self) -> None:
        old = self._file(self.work / "old.txt", "RENAME")
        new = self.work / "new.txt"
        r = fsops.move(str(old), str(new), True)
        self.assertTrue(r.get("success"), r)
        self.assertFalse(old.exists())
        self.assertEqual(new.read_text(encoding="utf-8"), "RENAME")

        src_dir = self.work / "dir_a"
        self._file(src_dir / "a.txt", "NEWDIR")
        dst_dir = self.work / "dir_b"
        self._file(dst_dir / "old.txt", "OLDDIR")
        r2 = fsops.move(str(src_dir), str(dst_dir), True)
        self.assertTrue(r2.get("success"), r2)
        self.assertFalse(src_dir.exists())
        self.assertEqual((dst_dir / "a.txt").read_text(encoding="utf-8"), "NEWDIR")
        self.assertFalse((dst_dir / "old.txt").exists())

    def test_directory_junction_inside_target_is_rejected_and_preserved(self) -> None:
        target = self.work / "target"
        outside = self.root / "outside"
        target.mkdir(parents=True, exist_ok=True)
        self._file(outside / "keep.txt", "OUTSIDE")
        self._file(target / "marker.txt", "TARGET")
        junction = target / "junction"
        self._link_dir(junction, outside)
        for fn in (fsops.move, fsops.copy):
            res = fn(str(junction), str(target), True)
            self._assert_rejected(res, keyword="包含源")
            self.assertTrue(os.path.lexists(junction), "目录联接条目被删除")
            self.assertEqual((outside / "keep.txt").read_text(encoding="utf-8"), "OUTSIDE")
            self.assertEqual((target / "marker.txt").read_text(encoding="utf-8"), "TARGET")

    def test_target_path_through_junction_inside_source_is_rejected(self) -> None:
        source = self.work / "source"
        outside = self.root / "outside"
        self._file(source / "a.txt", "SRC")
        (outside).mkdir(parents=True, exist_ok=True)
        junction = source / "junction"
        self._link_dir(junction, outside)
        target = junction / "nested"
        for fn in (fsops.copy, fsops.move):
            res = fn(str(source), str(target), True)
            self._assert_rejected(res, keyword="内部")
            self.assertFalse(os.path.lexists(target), "不应通过联接创建嵌套目标")
            self.assertEqual((source / "a.txt").read_text(encoding="utf-8"), "SRC")
            self.assertEqual(list(outside.iterdir()), [])

    def test_broken_junction_target_is_rejected_without_touching_source(self) -> None:
        target = self.work / "target"
        outside = self.root / "gone"
        target.mkdir(parents=True, exist_ok=True)
        outside.mkdir(parents=True, exist_ok=True)
        broken = target / "broken"
        self._link_dir(broken, outside)
        shutil.rmtree(outside)
        src = self._file(self.work / "src.txt", "KEEP")
        res = fsops.move(str(src), str(broken), True)
        self._assert_rejected(res)
        self.assertEqual(src.read_text(encoding="utf-8"), "KEEP")
        self.assertTrue(os.path.lexists(broken), "失效联接目标不应被覆盖或删除")

    def test_empty_source_or_target_is_rejected_without_touching_cwd(self) -> None:
        src = self._file(self.work / "src.txt", "KEEP")
        for fn in (fsops.move, fsops.copy):
            res_empty_src = fn("", str(src), True)
            self._assert_rejected(res_empty_src, keyword="源不存在")
            res_empty_dst = fn(str(src), "", True)
            self._assert_rejected(res_empty_dst, keyword="为空")
        self.assertEqual(src.read_text(encoding="utf-8"), "KEEP")

    def test_parent_alias_on_case_insensitive_volume(self) -> None:
        src = self._file(self.work / "Sub" / "item.txt", "KEEP")
        alias = self.work / "sub"
        if not alias.exists():
            self.skipTest("当前卷区分大小写")
        for fn in (fsops.move, fsops.copy):
            self._assert_rejected(fn(str(src), str(alias)), keyword="包含源")
            self.assertEqual(src.read_bytes(), b"KEEP")
            self._assert_rejected(fn(str(src.parent), str(alias / "inner")), keyword="内部")
            self.assertFalse((alias / "inner").exists())

    def test_directory_alias_to_source_rejects_missing_descendant(self) -> None:
        src = self._file(self.work / "src" / "a.txt", "KEEP")
        alias = self.work / "other"
        self._link_dir(alias, src.parent)
        for fn in (fsops.copy, fsops.move):
            self._assert_rejected(fn(str(src.parent), str(alias / "new" / "child")), keyword="内部")
            self.assertFalse((src.parent / "new").exists())
            self.assertEqual(src.read_bytes(), b"KEEP")

    def test_new_target_with_multiple_missing_parents(self) -> None:
        src = self._file(self.work / "src.txt", "KEEP")
        target = self.work / "one" / "two" / "item.txt"
        self.assertTrue(fsops.copy(str(src), str(target))["success"])
        self.assertEqual(target.read_bytes(), b"KEEP")


if __name__ == "__main__":
    unittest.main(verbosity=2)
