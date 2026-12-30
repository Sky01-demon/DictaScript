"""Offline Win32 fault injection: never move the real pointer or a real window."""
import ctypes
import math
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = str(Path(__file__).resolve().parents[1])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from rpa_backend import common, desktop_ops  # noqa: E402


class DragInputTests(unittest.TestCase):
    def setUp(self):
        self.api = self.enterContext(mock.patch.object(common, "user32"))
        self.api.SendInput.return_value = 1
        self.api.SetCursorPos.return_value = 1
        self.api.GetAsyncKeyState.return_value = 0
        self.sleep = self.enterContext(mock.patch.object(common.time, "sleep"))
        self.enterContext(mock.patch.object(desktop_ops, "_drag_sleep", side_effect=lambda ms, stop: bool(stop and stop())))

    def drag(self, **kwargs):
        return desktop_ops.drag(100, 100, 400, 400, duration_ms=100, hold_ms=10, **kwargs)

    def flags(self):
        flags = []
        for count, batch, size in (c.args for c in self.api.SendInput.call_args_list):
            self.assertEqual((count, size, batch[0].type), (1, ctypes.sizeof(common.INPUT), common.INPUT_MOUSE))
            flags.append(batch[0].u.mi.dwFlags)
        return flags

    def test_rejected_down_stops_before_drag_without_stray_up(self):
        self.api.SendInput.return_value = 0
        result = self.drag()
        self.assertFalse(result["success"])
        self.assertFalse(result["down_sent"])
        self.assertFalse(result["released"])
        self.assertIn("SendInput", result["error"])
        self.assertEqual(result["moved_steps"], 0)
        self.api.SetCursorPos.assert_called_once_with(100, 100)
        self.assertEqual(self.flags(), [common.MOUSEEVENTF_LEFTDOWN])

    def test_rejected_send_reports_real_last_error_and_does_not_reuse_it(self):
        def denied(*args):
            ctypes.set_last_error(5)
            return 0

        previous = ctypes.get_last_error()
        self.addCleanup(ctypes.set_last_error, previous)
        self.api.SendInput.side_effect = denied
        denied_error = self.drag()["error"]
        self.assertIn("GetLastError=5", denied_error)
        self.assertIn("拒绝访问", denied_error)
        self.api.SendInput.side_effect = None
        self.api.SendInput.return_value = 0
        self.assertIn("GetLastError=0", self.drag()["error"])

    def test_attempted_down_without_an_accepted_count_fails_closed(self):
        self.api.SendInput.return_value = None
        result = self.drag()
        self.assertFalse(result["success"])
        self.assertIsNone(result["down_sent"])
        self.assertFalse(result["released"])
        self.assertIn("SendInput", result["error"])
        self.assertIn("抬键未确认", result["error"])
        self.assertEqual(self.flags(), [common.MOUSEEVENTF_LEFTDOWN] + [common.MOUSEEVENTF_LEFTUP] * 4)

    def test_uncertain_down_attempts_cleanup_and_never_draws(self):
        for outcome in (None, 2, OSError("DOWN transport failure")):
            with self.subTest(outcome=outcome):
                self.api.reset_mock()
                self.api.SendInput.side_effect = [outcome, 1]
                result = self.drag(button="middle")
                self.assertFalse(result["success"])
                self.assertIsNone(result["down_sent"])
                self.assertTrue(result["released"])
                self.assertIn("按下未确认", result["error"])
                self.assertEqual(result["moved_steps"], 0)
                self.api.SetCursorPos.assert_called_once_with(100, 100)
                self.api.GetAsyncKeyState.assert_called_once_with(0x04)
                self.assertEqual(self.flags(), [common.MOUSEEVENTF_MIDDLEDOWN, common.MOUSEEVENTF_MIDDLEUP])

    def test_rejected_up_retries_but_never_reports_released_even_if_low(self):
        for state in (0, -32768):
            with self.subTest(state=state):
                self.api.reset_mock()
                self.sleep.reset_mock()
                self.api.SendInput.side_effect = [1, 0, 0, 0, 0]
                self.api.GetAsyncKeyState.return_value = state
                result = self.drag(button="right")
                self.assertFalse(result["success"])
                self.assertTrue(result["down_sent"])
                self.assertFalse(result["released"])
                self.assertIn("SendInput", result["error"])
                self.assertIn("抬键注入失败", result["error"])
                self.assertIn("抬键未确认", result["error"])
                self.assertEqual(self.flags(), [common.MOUSEEVENTF_RIGHTDOWN] + [common.MOUSEEVENTF_RIGHTUP] * 4)
                self.api.GetAsyncKeyState.assert_called_with(0x02)
                self.assertEqual(sum(0.03 <= c.args[0] <= 0.05 for c in self.sleep.call_args_list), 3)

    def test_stop_during_release_retries_is_observed_but_does_not_abort_cleanup(self):
        self.api.SendInput.side_effect = [1, 0, 0, 0, 1]
        checks = []

        def stop():
            checks.append(self.api.SendInput.call_count)
            return checks[-1] >= 2

        result = self.drag(should_stop=stop)
        self.assertFalse(result["success"])
        self.assertTrue(result["released"])
        self.assertTrue(result["stopped"])
        self.assertIn("已确认抬键", result["error"])
        self.assertTrue({2, 3, 4}.issubset(checks), checks)
        self.assertEqual(self.flags(), [common.MOUSEEVENTF_LEFTDOWN] + [common.MOUSEEVENTF_LEFTUP] * 4)

    def test_p03_mouse_up_exception_cannot_claim_release(self):
        with mock.patch.object(desktop_ops, "mouse_up", side_effect=OSError("injected UP exception")) as up:
            result = self.drag()
        self.assertFalse(result["success"])
        self.assertFalse(result["released"])
        self.assertIn("injected UP exception", result["error"])
        self.assertEqual(up.call_args_list, [mock.call("left")] * 4)

    def test_accepted_up_but_still_held_exhausts_bounded_retries(self):
        self.api.GetAsyncKeyState.return_value = 0x8001
        result = self.drag(button="middle")
        self.assertFalse(result["success"])
        self.assertFalse(result["released"])
        self.assertIn("物理键仍按住", result["error"])
        self.assertEqual(self.flags(), [common.MOUSEEVENTF_MIDDLEDOWN] + [common.MOUSEEVENTF_MIDDLEUP] * 4)
        self.assertEqual(self.api.GetAsyncKeyState.call_args_list, [mock.call(0x04)] * 4)

    def test_held_after_up_then_clear_is_rechecked_without_moving_again(self):
        self.api.GetAsyncKeyState.side_effect = [-32768, 0]
        result = self.drag()
        self.assertTrue(result["released"])
        self.assertFalse(result["success"])
        self.assertIn("已确认抬键", result["error"])
        self.assertEqual(self.flags(), [common.MOUSEEVENTF_LEFTDOWN] + [common.MOUSEEVENTF_LEFTUP] * 2)
        self.assertEqual(self.api.SetCursorPos.call_count, 6)

    def test_up_rejection_then_recovery_is_not_a_clean_success(self):
        self.api.SendInput.side_effect = [1, 0, 1]
        self.api.GetAsyncKeyState.side_effect = [0x8000, 0]
        result = self.drag()
        self.assertTrue(result["released"])
        self.assertFalse(result["success"])
        self.assertIn("SendInput", result["error"])
        self.assertIn("已确认抬键", result["error"])
        self.assertEqual(self.flags(), [common.MOUSEEVENTF_LEFTDOWN] + [common.MOUSEEVENTF_LEFTUP] * 2)

    def test_state_read_failure_does_not_blindly_resend_accepted_up(self):
        self.api.GetAsyncKeyState.side_effect = OSError("state unavailable")
        result = self.drag()
        self.assertFalse(result["success"])
        self.assertFalse(result["released"])
        self.assertIn("GetAsyncKeyState", result["error"])
        self.assertEqual(self.flags(), [common.MOUSEEVENTF_LEFTDOWN, common.MOUSEEVENTF_LEFTUP])
        self.assertEqual(self.api.GetAsyncKeyState.call_count, 4)

    def test_low_bit_only_is_not_pressed_and_normal_path_releases_once(self):
        self.api.GetAsyncKeyState.return_value = 1
        result = self.drag()
        self.assertTrue(result["success"], result)
        self.assertTrue(result["released"])
        self.assertEqual(result["error"], "")
        self.assertEqual(result["to"], [400, 400])
        self.assertEqual(result["moved_steps"], 5)
        self.api.GetAsyncKeyState.assert_called_once_with(0x01)
        self.assertEqual(self.flags(), [common.MOUSEEVENTF_LEFTDOWN, common.MOUSEEVENTF_LEFTUP])

    def test_single_argument_input_recorder_observes_one_pair(self):
        recorded = []

        def record(inputs):
            recorded.extend(item.u.mi.dwFlags for item in inputs)

        with mock.patch.object(common, "_send_inputs", record):
            result = self.drag()
        self.assertTrue(result["success"], result)
        self.assertEqual(recorded, [common.MOUSEEVENTF_LEFTDOWN, common.MOUSEEVENTF_LEFTUP])
        self.api.SendInput.assert_not_called()

    def test_rejected_hover_never_presses_button(self):
        self.api.SetCursorPos.return_value = 0
        result = self.drag()
        self.assertFalse(result["success"])
        self.assertIn("SetCursorPos", result["error"])
        self.assertFalse(result["down_sent"])
        self.api.SendInput.assert_not_called()

    def test_window_appearing_after_hover_blocks_press(self):
        def covered(x, y):
            self.assertEqual((x, y), (100, 100))
            self.api.SetCursorPos.assert_called_once()
            raise RuntimeError('画布被其他窗口遮挡')
        r = self.drag(before_press=covered)
        self.assertFalse(r['success'])
        self.assertFalse(r['down_sent'])
        self.assertIn('遮挡', r['error'])
        self.api.SendInput.assert_not_called()

    def test_rejected_interpolation_preserves_last_accepted_point_and_releases(self):
        self.api.SetCursorPos.side_effect = [1, 1, 0]
        result = self.drag()
        self.assertFalse(result["success"])
        self.assertTrue(result["released"])
        self.assertIn("SetCursorPos", result["error"])
        self.assertEqual((result["moved_steps"], result["to"]), (1, [160, 160]))
        self.assertEqual(self.flags(), [common.MOUSEEVENTF_LEFTDOWN, common.MOUSEEVENTF_LEFTUP])

    def test_motion_and_release_failures_are_both_reported(self):
        self.api.SetCursorPos.side_effect = [1, 0]
        self.api.SendInput.side_effect = [1, 0, 0, 0, 0]
        result = self.drag()
        self.assertFalse(result["success"])
        self.assertFalse(result["released"])
        self.assertIn("SetCursorPos", result["error"])
        self.assertIn("SendInput", result["error"])

    def test_stop_before_down_does_not_release_unowned_button(self):
        result = self.drag(should_stop=lambda: True)
        self.assertTrue(result["stopped"])
        self.assertFalse(result["success"])
        self.assertFalse(result["down_sent"])
        self.api.SetCursorPos.assert_not_called()
        self.api.SendInput.assert_not_called()

    def test_empty_path_is_not_a_click(self):
        result = self.drag(points=[])
        self.assertFalse(result["success"])
        self.assertFalse(result["down_sent"])
        self.assertTrue(result["error"])
        self.api.SetCursorPos.assert_not_called()
        self.api.SendInput.assert_not_called()

    def test_invalid_button_or_path_does_not_touch_mouse(self):
        for kwargs in ({"button": "unknown"}, {"points": [[0, 0]] * 401}, {"points": [[True, 1]]}):
            self.assertFalse(self.drag(**kwargs)["success"])
        self.api.SetCursorPos.assert_not_called()
        self.api.SendInput.assert_not_called()

    def test_cancel_mid_polyline_preserves_progress_and_releases_once(self):
        result = self.drag(points=[[160, 160], [300, 100]], should_stop=lambda: self.api.SetCursorPos.call_count >= 3)
        self.assertTrue(result["stopped"])
        self.assertFalse(result["success"])
        self.assertTrue(result["released"])
        self.assertEqual((result["moved_steps"], result["to"]), (2, [160, 160]))
        self.assertEqual(self.flags(), [common.MOUSEEVENTF_LEFTDOWN, common.MOUSEEVENTF_LEFTUP])

    def test_stop_while_held_does_not_preempt_release_or_retries(self):
        self.api.SendInput.side_effect = [1, 0, 0, 0, 0]
        result = self.drag(should_stop=lambda: self.api.SendInput.called)
        self.assertTrue(result["stopped"])
        self.assertFalse(result["success"])
        self.assertFalse(result["released"])
        self.assertEqual(result["moved_steps"], 0)
        self.assertEqual(self.flags(), [common.MOUSEEVENTF_LEFTDOWN] + [common.MOUSEEVENTF_LEFTUP] * 4)

    def test_dense_path_is_paced_without_skipping_corners(self):
        points = [[101 + i, 100 + i % 2 * 20] for i in range(400)]
        clock = [0.0]
        timestamps = []

        def wait(ms, stop):
            clock[0] += ms / 1000
            return False

        self.api.SetCursorPos.side_effect = lambda x, y: timestamps.append(clock[0]) or 1
        with mock.patch.object(desktop_ops.time, "perf_counter", side_effect=lambda: clock[0]), \
                mock.patch.object(desktop_ops, "_drag_sleep", side_effect=wait):
            result = desktop_ops.drag(100, 100, duration_ms=50, points=points)
        self.assertTrue(result["success"], result)
        self.assertEqual(result["requested_duration_ms"], 50)
        self.assertTrue(result["duration_extended"])
        self.assertGreaterEqual(result["effective_duration_ms"], 4000)
        self.assertEqual(result["moved_steps"], 400)
        self.assertEqual([list(c.args) for c in self.api.SetCursorPos.call_args_list[1:]], points)
        self.assertTrue(all(b - a >= 0.00999 for a, b in zip(timestamps[1:], timestamps[2:])))

    def test_realistic_circle_keeps_interpolation_and_duration(self):
        points = [[round(100 * math.cos(i * math.pi / 24)), round(100 * math.sin(i * math.pi / 24))]
                  for i in range(1, 49)]
        result = desktop_ops.drag(100, 0, duration_ms=1500, points=points)
        self.assertTrue(result["success"], result)
        self.assertFalse(result["duration_extended"])
        self.assertEqual(result["effective_duration_ms"], 1500)
        self.assertTrue(50 <= result["moved_steps"] <= 120)
        self.assertEqual(result["to"], [100, 0])
        self.assertEqual(self.flags(), [common.MOUSEEVENTF_LEFTDOWN, common.MOUSEEVENTF_LEFTUP])


class DesktopCommandTests(unittest.TestCase):
    def test_drag_command_never_forwards_unverified_success(self):
        import main

        for receipt in ({"released": False, "error": "UP rejected"}, {"released": False}, {}):
            with self.subTest(receipt=receipt), mock.patch.object(
                desktop_ops, "drag", return_value={"success": True, **receipt, "moved_steps": 3}
            ):
                result = main.desktop_drag(1, 2, 3, 4)
                self.assertFalse(result["success"])
                self.assertFalse(result["released"])
                self.assertTrue(result["error"])
                self.assertEqual(result["moved_steps"], 3)
                if receipt.get("error"):
                    self.assertIn(receipt["error"], result["error"])

    def test_drag_command_preserves_confirmed_success_and_existing_error(self):
        import main

        for receipt in ({"success": True, "released": True},
                        {"success": False, "released": False, "error": "拒绝访问", "down_sent": False}):
            with self.subTest(receipt=receipt), mock.patch.object(desktop_ops, "drag", return_value=dict(receipt)):
                self.assertEqual(main.desktop_drag(1, 2, 3, 4), receipt)


class WindowTransformTests(unittest.TestCase):
    def setUp(self):
        self.win = self.enterContext(mock.patch.object(desktop_ops, "win"))
        self.enterContext(mock.patch.object(desktop_ops.time, "sleep"))
        self.enterContext(mock.patch.object(desktop_ops.os, "getpid", return_value=99))
        self.note = {"hwnd": 1111, "title": "置顶便签小工具", "pid": 11, "processName": "note.exe"}
        self.work = {"hwnd": 2222, "title": "工作窗口", "pid": 22, "processName": "work.exe"}
        self.win.list_windows.return_value = [self.note, self.work]
        self.win.user32.GetForegroundWindow.return_value = 2222
        self.win.user32.GetWindowLongW.return_value = 0
        self.win.user32.IsZoomed.return_value = self.win.user32.IsIconic.return_value = False
        self.win.user32.SetWindowPos.return_value = 1
        self.win._rect.side_effect = [{"x": x, "y": 10, "width": 400, "height": 300} for x in (10, 110)]

    def test_p07_foreground_wins_over_higher_z_order(self):
        result = desktop_ops.window_transform(dx=100)
        self.assertTrue(result["success"], result)
        self.assertEqual(result["hwnd"], 2222)
        self.win.user32.SetWindowPos.assert_called_once_with(2222, None, 110, 10, 400, 300, 0x0014)

    def test_explicit_title_still_wins_over_foreground(self):
        self.win.user32.GetWindowLongW.return_value = 0x08
        result = desktop_ops.window_transform(title="便签", dx=100)
        self.assertEqual(result["hwnd"], 1111)

    def test_self_foreground_skips_topmost_tool_overlay_and_notification_windows(self):
        self.win.user32.GetForegroundWindow.return_value = 1000
        self.win.list_windows.return_value = [
            dict(self.work, hwnd=1000, pid=99), self.note,
            dict(self.note, hwnd=1010), dict(self.note, hwnd=1011), dict(self.note, hwnd=1012),
            dict(self.note, hwnd=1013, processName="Free-RPA-Voice-CLI.exe"),
            dict(self.note, hwnd=1014, className="Windows.UI.Core.CoreWindow", processName="ShellExperienceHost.exe"),
            self.work,
        ]
        styles = {1111: 0x08, 1010: 0x80 | 0x40000, 1011: 0x08000000, 1012: 0x20}
        self.win.user32.GetWindowLongW.side_effect = lambda hwnd, index: styles.get(hwnd, 0)
        result = desktop_ops.window_transform(dx=100)
        self.assertTrue(result["success"], result)
        self.assertEqual(result["hwnd"], 2222)

    def test_only_topmost_is_not_an_implicit_target(self):
        self.win.list_windows.return_value = [self.note]
        self.win.user32.GetForegroundWindow.return_value = 1111
        self.win.user32.GetWindowLongW.return_value = 0x08
        self.assertFalse(desktop_ops.window_transform(dx=100)["success"])
        self.win.user32.ShowWindow.assert_not_called()
        self.win.user32.SetWindowPos.assert_not_called()

    def test_maximized_work_window_restores_before_resizing(self):
        self.win.user32.IsZoomed.return_value = True
        self.win._rect.side_effect = [{"x": 10, "y": 10, "width": 400, "height": 300},
                                      {"x": 10, "y": 10, "width": 520, "height": 380}]
        result = desktop_ops.window_transform(dw=120, dh=80)
        self.assertTrue(result["success"], result)
        self.win.user32.ShowWindow.assert_called_once_with(2222, self.win.SW_RESTORE)
        self.win.user32.SetWindowPos.assert_called_once_with(2222, None, 10, 10, 520, 380, 0x0014)

    def test_self_foreground_falls_back_only_to_eligible_windows(self):
        self.win.list_windows.return_value = [dict(self.work, pid=99),
                                              dict(self.work, processName="Free-RPA-Voice-Assistant.exe"), self.note]
        result = desktop_ops.window_transform(dx=100)
        self.assertEqual(result["hwnd"], 1111)

    def test_no_target_does_not_move_self_even_for_explicit_title(self):
        self.win.list_windows.return_value = [dict(self.work, pid=99), dict(self.work, processName="Free-RPA-Next.exe")]
        result = desktop_ops.window_transform(title="工作", dx=100)
        self.assertFalse(result["success"])
        self.win.user32.SetWindowPos.assert_not_called()
        self.win.user32.ShowWindow.assert_not_called()

    def test_voice_identity_is_protected_across_upgrades(self):
        for image in ('DictaScript 语音助手.exe', 'DictaScript-Voice-CLI.exe',
                      'Free-RPA-Voice-Assistant.exe', 'Free-RPA-Voice-CLI.exe'):
            with self.subTest(image=image):
                self.win.list_windows.return_value = [dict(self.work, processName=image)]
                self.assertFalse(desktop_ops.window_transform(title='工作', dx=100)['success'])
                self.win.user32.SetWindowPos.assert_not_called()


if __name__ == "__main__":
    unittest.main()
