"""模拟 Win32 与 ADB，不发送桌面输入或连接安卓设备。"""
import io
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from controllers import ControlError, Deadline, controller
from controllers.windows import WindowsController
from controllers.adb import devices


def png(size=(120, 80)):
    buf = io.BytesIO()
    Image.new("RGB", size, "green").save(buf, "PNG")
    return buf.getvalue()


def build(kind, **params):
    return controller({"type": kind, **params}, clock=Deadline(20), log=lambda _: None)


class Android(unittest.TestCase):
    def setUp(self):
        runner = patch("controllers.adb.subprocess.run")
        self.run = runner.start()
        self.addCleanup(runner.stop)
        self.run.return_value = subprocess.CompletedProcess([], 0, stdout=png(), stderr=b"")
        self.device = build("adb", serial="test-01", adb="my adb")

    def test_explicit_target_and_arguments(self):
        frame = self.device.screenshot()
        self.assertEqual(frame.size, (120, 80))
        self.assertEqual(frame.mode, "RGB")
        self.device.tap(119, 79)
        self.device.swipe(10, 5, 0, 0, 123)
        self.device.key("back")
        args = [args[0] for args, _ in self.run.call_args_list]
        self.assertTrue(all(cmd[:3] == ["my adb", "-s", "test-01"] for cmd in args))
        self.assertEqual(args[0][3:], ["exec-out", "screencap", "-p"])
        self.assertEqual(args[2][3:], ["shell", "input", "tap", "119", "79"])
        self.assertEqual(args[4][3:], ["shell", "input", "swipe", "10", "5", "0", "0", "123"])
        self.assertEqual(args[5][3:], ["shell", "input", "keyevent", "4"])
        for _, kwargs in self.run.call_args_list:
            self.assertGreater(kwargs["timeout"], 0)
            self.assertFalse(kwargs.get("shell"))

    def test_devices(self):
        self.run.return_value.stdout = b"List of devices attached\ntest-01 device\n"
        self.assertIn("test-01", devices())
        self.assertEqual(self.run.call_args.args[0], ["adb", "devices", "-l"])

    def test_invalid_settings(self):
        for params in ({}, {"serial": ""}, {"serial": "a b"}, {"serial": "a", "other": 1},
                       {"serial": "a", "size": [100, 0]}, {"serial": "a", "package": "bad/name"}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                build("adb", **params)
        self.run.assert_not_called()

    def test_reject_invalid_input(self):
        self.device.screenshot()
        self.run.reset_mock()
        for pos in ((120, 1), (-1, 10), (17, 80), (False, 1), (12.3, 4)):
            with self.assertRaises(ValueError):
                self.device.tap(*pos)
        with self.assertRaises(ValueError):
            self.device.swipe(1, 1, 5, 5, 0)
        with self.assertRaises(ValueError):
            self.device.key("whatever")
        self.run.assert_not_called()

    def test_rotation_aborts_before_input(self):
        self.device.screenshot()
        self.run.return_value.stdout = png((80, 120))
        with self.assertRaises(ControlError):
            self.device.tap(1, 2)
        self.assertNotIn("input", self.run.call_args.args[0])

    def test_package_mismatch_or_unknown(self):
        guarded = build("adb", serial="test", package="com.example.app")
        for focus in (b"mCurrentFocus=null", b"mCurrentFocus=Window{23 u0 com.example.app2/.A}"):
            self.run.return_value.stdout = focus
            with self.assertRaises(ControlError):
                guarded.key("back")
        self.assertEqual(self.run.call_count, 2)
        self.run.return_value.stdout = b"mCurrentFocus=Window{23 u0 com.example.app/.Activity}"
        guarded.key("back")
        self.assertIn("input", self.run.call_args.args[0])

    def test_bad_screenshot_device_offline_and_timeout(self):
        self.run.return_value.stdout = b"not a png"
        with self.assertRaises(ControlError):
            self.device.screenshot()
        self.run.return_value = subprocess.CompletedProcess([], 1, b"", b"device offline")
        with self.assertRaisesRegex(ControlError, "offline"):
            self.device.screenshot()
        self.run.side_effect = subprocess.TimeoutExpired([], 3)
        with self.assertRaises(TimeoutError):
            self.device.screenshot()


class Windows(unittest.TestCase):
    def setUp(self):
        api = patch("controllers.windows.native")
        self.api = api.start().return_value
        self.addCleanup(api.stop)
        grab = patch("controllers.windows.capture_client",
                     return_value=Image.new("RGB", (100, 60)))
        self.grab = grab.start()
        self.addCleanup(grab.stop)
        self.api.windows.return_value = [(123, "测试窗口", 42)]
        self.api.identity.return_value = ("测试窗口", 42)
        self.api.bounds.return_value = (-100, 200, 0, 260)
        self.api.user.IsIconic.return_value = False
        self.api.user.IsWindowVisible.return_value = True
        self.api.user.GetForegroundWindow.return_value = 123
        self.api.user.GetAsyncKeyState.return_value = 0
        self.device = build("windows", title="测试窗口")

    def test_client_origin_and_click(self):
        self.device.screenshot()
        self.assertEqual(self.grab.call_args.args, (123,))
        self.assertIs(self.grab.call_args.kwargs["api"], self.api)
        self.assertEqual(self.grab.call_args.kwargs["box"], (-100, 200, 0, 260))
        self.api.user.SetForegroundWindow.assert_not_called()
        self.device.tap(10, 20)
        self.api.move.assert_called_once_with(123, -90, 220)
        self.assertEqual([call.kwargs["mouse"] for call in self.api.send.call_args_list], [2, 4])
        self.device.swipe(10, 5, 30, 55, 10)
        self.assertEqual(self.api.move.call_args.args, (123, -70, 255))
        self.device.key("back")
        self.api.send.assert_called_with(vk=0x1B, up=True)

    def test_duplicate_or_missing_title(self):
        self.api.windows.return_value.append((124, "测试窗口", 43))
        with self.assertRaises(ControlError):
            self.device.screenshot()
        with self.assertRaises(ControlError):
            build("windows", title="测试").screenshot()
        build("windows", title="测试窗口", pid=42).screenshot()
        self.api.user.SetForegroundWindow.assert_not_called()

    def test_background_capture_allows_lost_focus_but_input_rejects_it(self):
        self.device.screenshot()
        self.api.user.GetForegroundWindow.return_value = 888
        self.device.screenshot()
        self.api.user.SetForegroundWindow.assert_not_called()
        with self.assertRaises(ControlError):
            self.device.key("enter")
        self.api.user.SetForegroundWindow.assert_not_called()
        self.device = WindowsController(title="测试窗口", pid=42, focus=True,
                                        clock=Deadline(20), log=lambda _: None)
        self.device.screenshot()
        self.api.user.SetForegroundWindow.assert_not_called()
        self.api.user.SetForegroundWindow.side_effect = lambda hwnd: setattr(
            self.api.user.GetForegroundWindow, "return_value", hwnd)
        self.device.tap(3, 4)
        self.api.user.SetForegroundWindow.assert_called_once_with(123)
        self.api.user.SetForegroundWindow.side_effect = None
        self.api.user.GetForegroundWindow.return_value = 888
        with self.assertRaises(ControlError):
            self.device.tap(3, 4)
        self.api.user.GetForegroundWindow.return_value = 123
        self.api.bounds.return_value = (0, 0, 160, 80)
        with self.assertRaises(ControlError):
            self.device.tap(3, 4)

    def test_minimized_or_invisible_window_never_captured(self):
        for hidden, iconic in ((False, True), (True, False)):
            with self.subTest(hidden=hidden, iconic=iconic):
                self.api.user.IsWindowVisible.return_value = not hidden
                self.api.user.IsIconic.return_value = iconic
                with self.assertRaises(ControlError):
                    self.device.screenshot()
        self.grab.assert_not_called()

    def test_interrupted_drag_releases_button(self):
        self.device.screenshot()
        self.api.move.side_effect = [None, ControlError("目标点被遮挡")]
        with self.assertRaises(ControlError):
            self.device.swipe(1, 2, 10, 20)
        self.api.send.assert_called_with(mouse=4)

    def test_interrupted_key_released(self):
        self.device.clock.sleep = Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.device.key("enter")
        self.api.send.assert_called_with(vk=0x0D, up=True)

    def test_interrupt_during_mouse_down(self):
        self.api.send.side_effect = [KeyboardInterrupt, None]
        with self.assertRaises(KeyboardInterrupt):
            self.device.tap(4, 3)
        self.api.send.assert_called_with(mouse=4)


class PostMessageWindows(unittest.TestCase):
    def setUp(self):
        api = patch("controllers.windows.native")
        self.api = api.start().return_value
        self.addCleanup(api.stop)
        grab = patch("controllers.windows.capture_client",
                     return_value=Image.new("RGB", (100, 60)))
        self.grab = grab.start()
        self.addCleanup(grab.stop)
        self.api.windows.return_value = [(123, "测试窗口", 42)]
        self.api.identity.return_value = ("测试窗口", 42)
        self.api.bounds.return_value = (-100, 200, 0, 260)
        self.api.user.IsIconic.return_value = False
        self.api.user.IsWindowVisible.return_value = True
        self.api.user.GetForegroundWindow.return_value = 888
        self.api.user.GetAsyncKeyState.return_value = 0
        self.api.WM_MOUSEMOVE = 0x200
        self.api.WM_LBUTTONDOWN = 0x201
        self.api.WM_LBUTTONUP = 0x202
        self.api.MK_LBUTTON = 1
        self.api.child_at_point.return_value = None
        self.api.post_target_valid.side_effect = lambda root, target: (
            target == root or target in (1231, 1232))
        self.api.screen_to_client.side_effect = (
            lambda hwnd, x, y: (x - 10, y - 20) if hwnd == 1231 else (x - 20, y - 30))
        self.device = WindowsController(
            title="测试窗口", pid=42, focus=False, input="postmessage",
            clock=Deadline(20), log=lambda _: None)

    def test_postmessage_click_works_unfocused_and_uses_client_coordinates(self):
        self.device.tap(10, 20)
        self.api.user.SetForegroundWindow.assert_not_called()
        self.api.move.assert_not_called()
        self.api.send.assert_not_called()
        self.api.post_activate.assert_called_once_with(123)
        self.api.child_at_point.assert_called_once_with(123, -90, 220)
        self.assertEqual(self.api.post_mouse.call_args_list, [
            call(123, 0x200, 10, 20),
            call(123, 0x201, 10, 20, wparam=1),
            call(123, 0x202, 10, 20),
        ])

    def test_postmessage_routes_to_child_client_coordinates_and_activates_it(self):
        self.api.child_at_point.return_value = 1231
        self.device.tap(10, 20)
        self.api.post_activate.assert_has_calls([call(123), call(1231)])
        self.api.screen_to_client.assert_called_with(1231, -90, 220)
        self.assertEqual(self.api.post_mouse.call_args_list, [
            call(1231, 0x200, -100, 200),
            call(1231, 0x201, -100, 200, wparam=1),
            call(1231, 0x202, -100, 200),
        ])

    def test_postmessage_reactivates_after_foreground_and_visible_changes(self):
        self.api.child_at_point.return_value = 1231
        self.device.tap(10, 20)
        self.api.post_activate.reset_mock()
        self.api.user.GetForegroundWindow.return_value = 123
        self.device.tap(10, 20)
        self.api.post_activate.assert_has_calls([call(123), call(1231)])
        self.api.post_activate.reset_mock()
        original_visible = self.api.user.IsWindowVisible.side_effect
        self.api.user.IsWindowVisible.side_effect = None
        self.api.user.IsWindowVisible.return_value = False
        with self.assertRaises(ControlError):
            self.device.tap(10, 20)
        self.api.post_activate.assert_not_called()
        self.api.user.IsWindowVisible.side_effect = original_visible
        self.api.user.IsWindowVisible.return_value = True
        self.device.tap(10, 20)
        self.api.post_activate.assert_has_calls([call(123), call(1231)])

    def test_postmessage_drag_and_failure_release_left_button(self):
        self.device.clock.sleep = Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.device.swipe(10, 5, 30, 55, 10)
        self.assertEqual([item.args[1] for item in self.api.post_mouse.call_args_list],
                         [0x200, 0x201, 0x200, 0x202])
        self.assertEqual(self.api.post_mouse.call_args_list[-1],
                         call(123, 0x202, 10, 5))

    def test_postmessage_drag_stops_when_window_moves_and_releases(self):
        self.api.bounds.side_effect = [(-100, 200, 0, 260), (-100, 200, 0, 260),
                                       (-100, 200, 0, 260), (0, 0, 100, 60)]
        with self.assertRaisesRegex(ControlError, "移动"):
            self.device.swipe(10, 5, 30, 55, 100)
        self.assertEqual(self.api.post_mouse.call_args_list[-1],
                         call(123, 0x202, 10, 5))

    def test_postmessage_drag_releases_when_child_disappears(self):
        self.api.child_at_point.return_value = 1231
        validity = iter((True, True, False, False))
        self.api.post_target_valid.side_effect = lambda root, target: next(validity)
        with self.assertRaisesRegex(ControlError, "子窗口"):
            self.device.swipe(10, 5, 30, 55, 100)
        self.assertEqual(self.api.post_mouse.call_args_list[-1],
                         call(123, 0x202, 10, 5))

    def test_postmessage_key_and_failure_release(self):
        self.device.key("enter")
        self.api.post_key.assert_has_calls([call(123, 0x0D), call(123, 0x0D, up=True)])
        self.api.user.SendInput.assert_not_called()
        self.api.post_key.reset_mock()
        self.device.clock.sleep = Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.device.key("back")
        self.api.post_key.assert_called_with(123, 0x1B, up=True)

    def test_postmessage_rejects_minimized_invisible_or_changed_window(self):
        for hidden, iconic in ((False, True), (True, False)):
            with self.subTest(hidden=hidden, iconic=iconic):
                self.api.user.IsWindowVisible.return_value = not hidden
                self.api.user.IsIconic.return_value = iconic
                with self.assertRaises(ControlError):
                    self.device.tap(10, 20)
                self.api.post_mouse.assert_not_called()
        self.api.user.IsWindowVisible.return_value = True
        self.api.user.IsIconic.return_value = False
        self.api.identity.return_value = ("另一个窗口", 42)
        with self.assertRaises(ControlError):
            self.device.tap(10, 20)
        self.api.post_mouse.assert_not_called()

    def test_postmessage_config_validation_and_fallback(self):
        self.assertEqual(build("windows", title="测试窗口").input, "front")
        self.assertEqual(build("windows", title="测试窗口", input="postmessage").input,
                         "postmessage")
        with self.assertRaises(ValueError):
            build("windows", title="测试窗口", input="unknown")
        with self.assertRaises(ValueError):
            controller({"type": "adb", "serial": "a", "input": "front"},
                       clock=Deadline(20))
