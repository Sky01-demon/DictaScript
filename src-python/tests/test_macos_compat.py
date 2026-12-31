"""Cross-platform & macOS compatibility tests for DictaScript Python backend."""
from __future__ import annotations

import importlib
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from rpa_backend import (  # noqa: E402
    fsops,
    officeops,
    platform_utils,
    procops,
    pyops,
    sysops,
    uia,
    windows,
)


class MacOSCompatTests(unittest.TestCase):
    def test_all_backend_modules_import_cleanly(self):
        modules = [
            "rpa_backend.platform_utils",
            "rpa_backend.common",
            "rpa_backend.sysops",
            "rpa_backend.procops",
            "rpa_backend.windows",
            "rpa_backend.dialogs",
            "rpa_backend.fsops",
            "rpa_backend.desktop_ops",
            "rpa_backend.uia",
            "rpa_backend.pyops",
            "rpa_backend.browser",
            "rpa_backend.page_probe",
            "rpa_backend.ai",
            "rpa_backend.scheduler",
            "rpa_backend.officeops",
            "rpa_backend.imageocr",
            "rpa_backend.screen_overlay",
            "rpa_backend.dbops",
            "rpa_backend.mailops",
        ]
        for mod in modules:
            with self.subTest(module=mod):
                loaded = importlib.import_module(mod)
                self.assertIsNotNone(loaded)

    def test_app_data_dir_respects_platform_and_env(self):
        old = os.environ.get("APPDATA")
        try:
            os.environ.pop("APPDATA", None)
            d = platform_utils.get_app_data_dir()
            if sys.platform == "darwin":
                self.assertTrue(d.endswith(os.path.join("Library", "Application Support", "free-rpa")))
            os.environ["APPDATA"] = "/tmp/dictascript-test-appdata"
            self.assertEqual(platform_utils.get_app_data_dir(), "/tmp/dictascript-test-appdata/free-rpa")
        finally:
            if old is None:
                os.environ.pop("APPDATA", None)
            else:
                os.environ["APPDATA"] = old

    def test_system_info_and_run_command(self):
        info = sysops.system_info()
        self.assertTrue(info["hostname"])
        self.assertGreater(info["cpus"], 0)
        self.assertGreater(info["totalMemoryGb"], 0)
        res = sysops.run_command("echo dictascript_macos_ok")
        self.assertEqual(res["exitCode"], 0)
        self.assertIn("dictascript_macos_ok", res["stdout"])

    def test_cursor_pos_returns_int_tuple(self):
        x, y = sysops.cursor_pos()
        self.assertIsInstance(x, int)
        self.assertIsInstance(y, int)

    @unittest.skipUnless(sys.platform == "darwin", "macOS pbcopy/pbpaste round-trip")
    def test_clipboard_roundtrip_macos(self):
        original = sysops.clipboard_read()
        marker = "dictascript-macos-clipboard-test-ok"
        try:
            wr = sysops.clipboard_write(marker)
            self.assertTrue(wr.get("success"))
            self.assertEqual(sysops.clipboard_read(), marker)
        finally:
            sysops.clipboard_write(original)

    def test_procops_list_and_start_wait(self):
        listed = procops.list_processes()
        self.assertTrue(listed["success"])
        self.assertGreater(len(listed["processes"]), 0)
        sample = listed["processes"][0]
        self.assertIn("ProcessName", sample)
        self.assertIn("Id", sample)
        self.assertIn("memMB", sample)

        if sys.platform != "win32":
            started = procops.start("/bin/echo", args="hello", wait_for_exit=True)
            self.assertTrue(started["success"])
            self.assertEqual(started.get("exitCode"), 0)

    def test_pyops_detect_python(self):
        det = pyops.detect("auto")
        self.assertTrue(det.get("ok"), f"detect_python failed: {det}")
        self.assertTrue(det.get("version"))
        self.assertTrue(os.path.isfile(det["exePath"]))

    def test_fsops_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "hello.txt")
            fsops.write_file(p, "你好 DictaScript")
            self.assertTrue(fsops.exists(p)["exists"])
            read_res = fsops.read_file(p)
            self.assertEqual(read_res, "你好 DictaScript")
            fsops.delete(p)
            self.assertFalse(fsops.exists(p)["exists"])

    @unittest.skipIf(sys.platform == "win32", "non-Windows platform guard check")
    def test_windows_only_components_return_structured_errors(self):
        with self.assertRaises(uia.UiaError) as ctx:
            uia._ensure_com()
        self.assertEqual(ctx.exception.code, "unsupported_platform")
        self.assertIn("暂不支持", ctx.exception.message)

        with tempfile.NamedTemporaryFile(suffix=".docx") as tf:
            try:
                officeops.word_to_pdf(tf.name)
            except officeops.OfficeError as exc:
                self.assertIn(exc.code, ("unsupported_platform", "word_to_pdf_failed"))

    @unittest.skipUnless(sys.platform == "darwin", "macOS window helpers check")
    def test_windows_module_safe_on_macos(self):
        wins = windows.list_windows()
        self.assertIsInstance(wins, list)
        with self.assertRaises(windows.WindowError):
            windows.move_resize(1, 0, 0, 100, 100)



class MacOSNativeAXAndOfficeTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "macOS native AXUIElement & Office tests")
    def test_accessibility_status_and_guidance(self):
        from rpa_backend import macos_ax, uia

        status = uia.accessibility_status()
        self.assertEqual(status["platform"], "darwin")
        self.assertTrue(status["available"])
        self.assertIsInstance(status["trusted"], bool)
        self.assertIn("Privacy_Accessibility", status["settingsUrl"])
        self.assertTrue(status["instructions"])
        self.assertEqual(status["trusted"], macos_ax.is_accessibility_trusted())

    @unittest.skipUnless(sys.platform == "darwin", "macOS Quartz window listing")
    def test_macos_native_window_list_and_active(self):
        from rpa_backend import windows

        wins = windows.list_windows(include_untitled=True)
        self.assertIsInstance(wins, list)
        self.assertGreater(len(wins), 0, "Expected at least one visible macOS window via Quartz")
        first = wins[0]
        self.assertIn("hwnd", first)
        self.assertIn("pid", first)
        self.assertIn("bounds", first)
        act = windows.active_window()
        self.assertIsNotNone(act)
        self.assertIn("pid", act)

    @unittest.skipUnless(sys.platform == "darwin", "macOS AXUIElement live inspection")
    def test_macos_ax_live_tree_find_at_point(self):
        from rpa_backend import macos_ax, uia, windows

        if not macos_ax.is_accessibility_trusted():
            with self.assertRaises(uia.UiaError) as ctx:
                uia.at_point(100, 100)
            self.assertEqual(ctx.exception.code, "accessibility_permission_required")
            return

        wins = windows.list_windows(include_untitled=True)
        self.assertGreater(len(wins), 0)

        # Find a window with accessible AX tree
        probed = None
        for w in wins[:8]:
            try:
                t = uia.tree(w["hwnd"], max_depth=2, max_children=15, max_nodes=80)
                if t.get("nodeCount", 0) >= 1:
                    probed = (w, t)
                    break
            except uia.UiaError:
                continue
        self.assertIsNotNone(probed, "Expected at least one macOS window to expose an AXUIElement tree")
        win_info, tree_res = probed
        self.assertIn("root", tree_res)
        self.assertGreaterEqual(tree_res["nodeCount"], 1)

        found = uia.find(win_info["hwnd"], {"controlType": "Button"}, max_depth=5, limit=5, max_nodes=400)
        self.assertIn("found", found)
        self.assertGreater(found["scanned"], 0)
        if found["found"]:
            desc = found["matches"][0]["descriptor"]
            attr = uia.get_attribute(desc)
            self.assertEqual(attr["controlType"], "Button")
            ex = uia.inspect_existing(desc, state="exists")
            self.assertTrue(ex["matched"])

        b = win_info["bounds"]
        # AXUIElementCopyElementAtPosition 只在光标落点确实有可访问元素时返回元素；
        # 某些窗口（微信等自绘界面）在窗口内任意点都可能无可访问控件。逐个采样，
        # 至少有窗口能取到就验证了 at_point 的真实链路。
        hit = None
        probe_points = [
            (b["x"] + max(10, b["width"] // 4), b["y"] + max(10, b["height"] // 4)),
            (b["x"] + b["width"] // 2, b["y"] + b["height"] // 2),
            (b["x"] + b["width"] // 2, b["y"] + 40),
        ]
        for px, py in probe_points:
            try:
                hit = uia.at_point(px, py)
                break
            except uia.UiaError:
                continue
        if hit is None:
            self.skipTest("当前窗口在采样坐标处没有可访问的 AX 控件（自绘界面），跳过 at_point 断言")
        self.assertIn("info", hit)
        self.assertIn("controlType", hit["info"])

    @unittest.skipUnless(sys.platform == "darwin", "macOS AXUIElement untrusted error guidance")
    def test_macos_ax_untrusted_guidance_error(self):
        from unittest import mock
        from rpa_backend import macos_ax, uia

        with mock.patch.object(macos_ax, "is_accessibility_trusted", return_value=False):
            with self.assertRaises(uia.UiaError) as ctx:
                uia.at_point(50, 50)
            self.assertEqual(ctx.exception.code, "accessibility_permission_required")
            self.assertIn("辅助功能", ctx.exception.message)
            self.assertIn("Privacy_Accessibility", ctx.exception.message)

    @unittest.skipUnless(sys.platform == "darwin", "macOS Word & Office native roundtrip")
    def test_word_docx_create_read_append_replace_tables_convert_and_pdf(self):
        from docx import Document
        from rpa_backend import officeops

        with tempfile.TemporaryDirectory() as tmp:
            docx_path = os.path.join(tmp, "demo.docx")
            created = officeops.word_create(
                docx_path,
                content="# 第一节\n这是旧文本 OLD_TOKEN。\n- 条目一",
                title="DictaScript macOS 测试文档",
            )
            self.assertTrue(created["success"])

            appended = officeops.word_append(docx_path, "追加段落：你好 macOS")
            self.assertTrue(appended["success"])
            self.assertEqual(appended["addedParagraphs"], 1)

            # Add a table directly and verify word_read_tables + word_replace
            doc = Document(docx_path)
            tbl = doc.add_table(rows=2, cols=2)
            tbl.cell(0, 0).text = "列A"
            tbl.cell(0, 1).text = "列B"
            tbl.cell(1, 0).text = "OLD_TOKEN"
            tbl.cell(1, 1).text = "OK"
            doc.save(docx_path)

            replaced = officeops.word_replace(docx_path, "OLD_TOKEN", "NEW_TOKEN")
            self.assertTrue(replaced["success"])
            self.assertEqual(replaced["replacements"], 2)

            extracted = officeops.word_extract_text(docx_path, "text")
            self.assertIn("NEW_TOKEN", extracted["content"])
            self.assertIn("追加段落：你好 macOS", extracted["content"])

            tables_res = officeops.word_read_tables(docx_path)
            self.assertEqual(tables_res["count"], 1)
            self.assertEqual(tables_res["tables"][0][1][0], "NEW_TOKEN")

            txt_conv = officeops.word_convert(docx_path, target_format="txt")
            self.assertTrue(txt_conv["success"])
            self.assertTrue(os.path.isfile(txt_conv["path"]))
            self.assertIn("NEW_TOKEN", open(txt_conv["path"], encoding="utf-8").read())

            html_conv = officeops.word_convert(docx_path, target_format="html")
            self.assertTrue(html_conv["success"])
            self.assertTrue(os.path.isfile(html_conv["path"]))

            pdf_path = os.path.join(tmp, "demo.pdf")
            pdf_res = officeops.word_to_pdf(docx_path, pdf_path)
            self.assertTrue(pdf_res["success"])
            self.assertTrue(os.path.isfile(pdf_path))
            pdf_text = officeops.pdf_extract_text(pdf_path)
            self.assertGreaterEqual(pdf_text["pages"], 1)
            self.assertIn("NEW_TOKEN", pdf_text["text"])

if __name__ == "__main__":
    unittest.main()

