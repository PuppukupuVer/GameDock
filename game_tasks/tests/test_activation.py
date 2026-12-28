"""窗口激活的纯离线测试；只使用 mock，不调用真实 Windows API。"""
import importlib
import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from controllers import ControlError
from controllers.base import TaskCancelled
from controllers import activation

HWND = 101
PID = 4242
FOREGROUND = 202
CURRENT = 100
TARGET_THREAD = 200
FOREGROUND_THREAD = 300


class FakeClock:
    def __init__(self, left=10.0):
        self.left = left
        self.sleeps = []

    def remaining(self):
        if self.left <= 0:
            raise TimeoutError("时间预算已用完")
        return self.left

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.remaining()
        self.left -= seconds


class FakeApi:
    def __init__(self, *, valid=True, visible=True, iconic=False, foreground=FOREGROUND,
                 owner=PID, target_thread=TARGET_THREAD,
                 foreground_thread=FOREGROUND_THREAD, current=CURRENT,
                 set_result=1, bring_result=1, attach_results=None,
                 attach_error=None, bring_error=None, set_error=None):
        self.valid, self.visible, self.iconic = valid, visible, iconic
        self.foreground = foreground
        self.owners = {HWND: owner, FOREGROUND: 99}
        self.threads = {HWND: target_thread, FOREGROUND: foreground_thread}
        self.current = current
        self.set_result, self.bring_result = set_result, bring_result
        self.attach_results = dict(attach_results or {})
        self.attach_error, self.bring_error, self.set_error = (
            attach_error, bring_error, set_error)
        self.after_set = None
        self.events = []
        self.user, self.kernel = Mock(), Mock()
        self.user.IsWindow.side_effect = lambda hwnd: self._check("valid", hwnd)
        self.user.IsWindowVisible.side_effect = lambda hwnd: self._check("visible", hwnd)
        self.user.IsIconic.side_effect = lambda hwnd: self._check("iconic", hwnd)
        self.user.GetForegroundWindow.side_effect = self._foreground
        self.user.GetWindowThreadProcessId.side_effect = self._thread_pid
        self.user.AttachThreadInput.side_effect = self._attach
        self.user.BringWindowToTop.side_effect = self._bring
        self.user.SetForegroundWindow.side_effect = self._set_foreground
        self.kernel.GetCurrentThreadId.side_effect = self._current

    def _check(self, name, hwnd):
        self.events.append((name, hwnd))
        return getattr(self, name)

    def _foreground(self):
        self.events.append(("foreground", self.foreground))
        return self.foreground

    def _thread_pid(self, hwnd, pid_ptr):
        self.events.append(("thread_pid", hwnd, pid_ptr is not None))
        if pid_ptr is not None:
            pid_ptr._obj.value = self.owners.get(hwnd, 0)
        return self.threads.get(hwnd, 0)

    def _attach(self, current, thread, enable):
        self.events.append(("attach" if enable else "detach", current, thread, enable))
        if enable and self.attach_error and thread == FOREGROUND_THREAD:
            raise self.attach_error
        if enable and not self.attach_results.get(thread, 1):
            return 0
        return 1

    def _bring(self, hwnd):
        self.events.append(("bring", hwnd))
        if self.bring_error:
            raise self.bring_error
        return self.bring_result

    def _set_foreground(self, hwnd):
        self.events.append(("set_foreground", hwnd))
        if self.set_error:
            raise self.set_error
        if self.set_result:
            self.foreground = hwnd
        if self.after_set:
            self.after_set()
        return self.set_result

    def _current(self):
        return self.current

    def attach_events(self):
        return [event for event in self.events if event[0] in (
            "attach", "detach", "bring", "set_foreground")]


class ActivationTests(unittest.TestCase):
    def activate(self, api, clock=None):
        clock = clock or FakeClock()
        with patch.object(activation.ctypes, "WinDLL",
                          side_effect=[api.user, api.kernel]) as loader:
            result = activation.activate_verified_window(HWND, PID, clock)
        return result, clock, loader

    def test_attaches_distinct_threads_activates_rechecks_and_detaches_reverse(self):
        api = FakeApi()
        result, clock, loader = self.activate(api)
        self.assertIsNone(result)
        self.assertEqual(clock.sleeps, [0.25])
        self.assertEqual(loader.call_args_list, [
            call("user32", use_last_error=True),
            call("kernel32", use_last_error=True),
        ])
        self.assertEqual(api.attach_events(), [
            ("attach", CURRENT, TARGET_THREAD, True),
            ("attach", CURRENT, FOREGROUND_THREAD, True),
            ("bring", HWND),
            ("set_foreground", HWND),
            ("detach", CURRENT, FOREGROUND_THREAD, False),
            ("detach", CURRENT, TARGET_THREAD, False),
        ])
        self.assertEqual(api.user.IsWindow.call_count, 2)
        self.assertEqual(api.user.IsWindowVisible.call_count, 2)
        self.assertEqual(api.user.IsIconic.call_count, 2)
        self.assertEqual(api.user.GetWindowThreadProcessId.call_count, 3)
        self.assertEqual(api.user.GetForegroundWindow.call_count, 2)
        allowed = {
            "IsWindow", "IsWindowVisible", "IsIconic", "GetForegroundWindow",
            "GetWindowThreadProcessId", "AttachThreadInput", "BringWindowToTop",
            "SetForegroundWindow",
        }
        self.assertEqual({item[0] for item in api.user.mock_calls}, allowed)
        self.assertEqual(api.kernel.mock_calls, [call.GetCurrentThreadId()])

    def test_already_foreground_skips_attach_activation_and_wait(self):
        api = FakeApi(foreground=HWND)
        result, clock, _ = self.activate(api)
        self.assertIsNone(result)
        self.assertEqual(clock.sleeps, [])
        self.assertEqual(api.user.IsWindow.call_count, 1)
        self.assertEqual(api.user.GetForegroundWindow.call_count, 1)
        self.assertEqual(api.attach_events(), [])
        api.user.BringWindowToTop.assert_not_called()
        api.user.SetForegroundWindow.assert_not_called()
        api.kernel.GetCurrentThreadId.assert_not_called()

    def test_invalid_window_states_are_rejected_before_attach(self):
        cases = [
            ({"valid": False}, "失效"),
            ({"visible": False}, "不可见"),
            ({"iconic": True}, "最小化"),
            ({"owner": PID + 1}, "PID"),
            ({"target_thread": 0}, "线程"),
        ]
        for changes, message in cases:
            with self.subTest(changes=changes):
                api, clock = FakeApi(**changes), FakeClock()
                with patch.object(activation.ctypes, "WinDLL",
                                  side_effect=[api.user, api.kernel]) as loader:
                    with self.assertRaisesRegex(ControlError, message):
                        activation.activate_verified_window(HWND, PID, clock)
                self.assertEqual(loader.call_args_list, [
                    call("user32", use_last_error=True),
                    call("kernel32", use_last_error=True),
                ])
                self.assertEqual(clock.sleeps, [])
                self.assertEqual(api.attach_events(), [])
                api.user.BringWindowToTop.assert_not_called()
                api.user.SetForegroundWindow.assert_not_called()

    def test_invalid_identity_is_rejected_without_loading_windows(self):
        for hwnd, pid in ((0, PID), (-1, PID), (True, PID), (HWND, 0),
                          (HWND, -1), (HWND, False), ("101", PID)):
            with self.subTest(hwnd=hwnd, pid=pid), \
                    patch.object(activation.ctypes, "WinDLL") as loader:
                with self.assertRaisesRegex(ControlError, "无效"):
                    activation.activate_verified_window(hwnd, pid, FakeClock())
                loader.assert_not_called()

    def test_only_necessary_distinct_threads_are_attached(self):
        cases = [
            ({"current": TARGET_THREAD}, [FOREGROUND_THREAD]),
            ({"foreground_thread": TARGET_THREAD}, [TARGET_THREAD]),
            ({"current": FOREGROUND_THREAD}, [TARGET_THREAD]),
            ({"foreground": 0}, [TARGET_THREAD]),
        ]
        for changes, expected in cases:
            with self.subTest(changes=changes):
                api = FakeApi(**changes)
                result, _, _ = self.activate(api)
                self.assertIsNone(result)
                expected_calls = [
                    call(api.current, thread, True) for thread in expected
                ] + [
                    call(api.current, thread, False) for thread in reversed(expected)
                ]
                self.assertEqual(api.user.AttachThreadInput.call_args_list, expected_calls)

    def test_unsuccessful_attach_is_not_detached(self):
        api = FakeApi(attach_results={FOREGROUND_THREAD: 0})
        result, _, _ = self.activate(api)
        self.assertIsNone(result)
        self.assertEqual(api.user.AttachThreadInput.call_args_list, [
            call(CURRENT, TARGET_THREAD, True),
            call(CURRENT, FOREGROUND_THREAD, True),
            call(CURRENT, TARGET_THREAD, False),
        ])

    def test_failed_foreground_check_raises_after_detaching(self):
        api = FakeApi(set_result=0)
        clock = FakeClock()
        with patch.object(activation.ctypes, "WinDLL",
                          side_effect=[api.user, api.kernel]):
            with self.assertRaisesRegex(ControlError, "前台"):
                activation.activate_verified_window(HWND, PID, clock)
        self.assertEqual(clock.sleeps, [0.25])
        self.assertEqual(api.attach_events(), [
            ("attach", CURRENT, TARGET_THREAD, True),
            ("attach", CURRENT, FOREGROUND_THREAD, True),
            ("bring", HWND),
            ("set_foreground", HWND),
            ("detach", CURRENT, FOREGROUND_THREAD, False),
            ("detach", CURRENT, TARGET_THREAD, False),
        ])
        api.user.BringWindowToTop.assert_called_once_with(HWND)
        api.user.SetForegroundWindow.assert_called_once_with(HWND)

    def test_api_errors_release_only_attached_threads_and_raise_control_error(self):
        cases = [
            ({"attach_error": OSError("attach denied")},
             [("attach", CURRENT, TARGET_THREAD, True),
              ("attach", CURRENT, FOREGROUND_THREAD, True),
              ("detach", CURRENT, TARGET_THREAD, False)]),
            ({"bring_error": OSError("bring denied")},
             [("attach", CURRENT, TARGET_THREAD, True),
              ("attach", CURRENT, FOREGROUND_THREAD, True),
              ("bring", HWND),
              ("detach", CURRENT, FOREGROUND_THREAD, False),
              ("detach", CURRENT, TARGET_THREAD, False)]),
            ({"set_error": OSError("set denied")},
             [("attach", CURRENT, TARGET_THREAD, True),
              ("attach", CURRENT, FOREGROUND_THREAD, True),
              ("bring", HWND),
              ("set_foreground", HWND),
              ("detach", CURRENT, FOREGROUND_THREAD, False),
              ("detach", CURRENT, TARGET_THREAD, False)]),
        ]
        for changes, expected in cases:
            with self.subTest(changes=changes):
                api, clock = FakeApi(**changes), FakeClock()
                with patch.object(activation.ctypes, "WinDLL",
                                  side_effect=[api.user, api.kernel]):
                    with self.assertRaisesRegex(ControlError, "denied"):
                        activation.activate_verified_window(HWND, PID, clock)
                self.assertEqual(api.attach_events(), expected)
                self.assertEqual(clock.sleeps, [])

    def test_detach_error_still_releases_remaining_thread_and_raises_control_error(self):
        api = FakeApi()
        attach = api.user.AttachThreadInput.side_effect

        def fail_first_detach(current, thread, enable):
            result = attach(current, thread, enable)
            if not enable and thread == FOREGROUND_THREAD:
                raise OSError("detach denied")
            return result

        api.user.AttachThreadInput.side_effect = fail_first_detach
        clock = FakeClock()
        with patch.object(activation.ctypes, "WinDLL",
                          side_effect=[api.user, api.kernel]):
            with self.assertRaisesRegex(ControlError, "detach denied"):
                activation.activate_verified_window(HWND, PID, clock)
        self.assertEqual(api.user.AttachThreadInput.call_args_list, [
            call(CURRENT, TARGET_THREAD, True),
            call(CURRENT, FOREGROUND_THREAD, True),
            call(CURRENT, FOREGROUND_THREAD, False),
            call(CURRENT, TARGET_THREAD, False),
        ])
        self.assertEqual(clock.sleeps, [])

    def test_detach_returning_zero_still_releases_remaining_thread_and_raises(self):
        api = FakeApi()
        attach = api.user.AttachThreadInput.side_effect

        def zero_first_detach(current, thread, enable):
            result = attach(current, thread, enable)
            if not enable and thread == FOREGROUND_THREAD:
                return 0
            return result

        api.user.AttachThreadInput.side_effect = zero_first_detach
        clock = FakeClock()
        with patch.object(activation.ctypes, "WinDLL",
                          side_effect=[api.user, api.kernel]):
            with self.assertRaisesRegex(ControlError, "解除线程输入绑定失败.*返回 0"):
                activation.activate_verified_window(HWND, PID, clock)
        self.assertEqual(api.user.AttachThreadInput.call_args_list, [
            call(CURRENT, TARGET_THREAD, True),
            call(CURRENT, FOREGROUND_THREAD, True),
            call(CURRENT, FOREGROUND_THREAD, False),
            call(CURRENT, TARGET_THREAD, False),
        ])
        self.assertEqual(api.user.GetForegroundWindow.call_count, 1)
        self.assertEqual(clock.sleeps, [])

    def test_window_change_during_activation_is_rejected_after_detaching(self):
        cases = [
            ("valid", False, "失效"),
            ("visible", False, "不可见"),
            ("iconic", True, "最小化"),
            ("owner", PID + 1, "PID"),
            ("thread", TARGET_THREAD + 1, "线程"),
        ]
        for field, value, message in cases:
            with self.subTest(field=field):
                api = FakeApi()

                def change(field=field, value=value, api=api):
                    if field == "owner":
                        api.owners[HWND] = value
                    elif field == "thread":
                        api.threads[HWND] = value
                    else:
                        setattr(api, field, value)

                api.after_set = change
                clock = FakeClock()
                with patch.object(activation.ctypes, "WinDLL",
                                  side_effect=[api.user, api.kernel]):
                    with self.assertRaisesRegex(ControlError, message):
                        activation.activate_verified_window(HWND, PID, clock)
                self.assertEqual(clock.sleeps, [0.25])
                self.assertEqual(api.user.SetForegroundWindow.call_count, 1)
                self.assertEqual(api.user.AttachThreadInput.call_args_list, [
                    call(CURRENT, TARGET_THREAD, True),
                    call(CURRENT, FOREGROUND_THREAD, True),
                    call(CURRENT, FOREGROUND_THREAD, False),
                    call(CURRENT, TARGET_THREAD, False),
                ])

    def test_cancellation_propagates_and_always_releases_attachments(self):
        clock = Mock()
        clock.remaining.side_effect = TaskCancelled("已请求停止")
        with patch.object(activation.ctypes, "WinDLL") as loader:
            with self.assertRaises(TaskCancelled):
                activation.activate_verified_window(HWND, PID, clock)
        loader.assert_not_called()
        clock.sleep.assert_not_called()

        api = FakeApi()
        clock = Mock()
        clock.remaining.side_effect = [5.0, TaskCancelled("已请求停止")]
        with patch.object(activation.ctypes, "WinDLL",
                          side_effect=[api.user, api.kernel]):
            with self.assertRaisesRegex(TaskCancelled, "已请求停止"):
                activation.activate_verified_window(HWND, PID, clock)
        self.assertEqual(api.user.AttachThreadInput.call_args_list, [
            call(CURRENT, TARGET_THREAD, True),
            call(CURRENT, FOREGROUND_THREAD, True),
            call(CURRENT, FOREGROUND_THREAD, False),
            call(CURRENT, TARGET_THREAD, False),
        ])
        api.user.BringWindowToTop.assert_not_called()
        api.user.SetForegroundWindow.assert_not_called()
        clock.sleep.assert_not_called()

        api = FakeApi()
        attach = api.user.AttachThreadInput.side_effect

        def zero_first_detach(current, thread, enable):
            result = attach(current, thread, enable)
            if not enable and thread == FOREGROUND_THREAD:
                return 0
            return result

        api.user.AttachThreadInput.side_effect = zero_first_detach
        clock = Mock()
        clock.remaining.side_effect = [5.0, TaskCancelled("已请求停止")]
        with patch.object(activation.ctypes, "WinDLL",
                          side_effect=[api.user, api.kernel]):
            with self.assertRaisesRegex(TaskCancelled, "已请求停止"):
                activation.activate_verified_window(HWND, PID, clock)
        self.assertEqual(api.user.AttachThreadInput.call_args_list, [
            call(CURRENT, TARGET_THREAD, True),
            call(CURRENT, FOREGROUND_THREAD, True),
            call(CURRENT, FOREGROUND_THREAD, False),
            call(CURRENT, TARGET_THREAD, False),
        ])
        api.user.BringWindowToTop.assert_not_called()
        api.user.SetForegroundWindow.assert_not_called()
        clock.sleep.assert_not_called()

        api = FakeApi()
        clock = Mock()
        clock.remaining.return_value = 5.0
        clock.sleep.side_effect = TaskCancelled("已请求停止")
        with patch.object(activation.ctypes, "WinDLL",
                          side_effect=[api.user, api.kernel]):
            with self.assertRaisesRegex(TaskCancelled, "已请求停止"):
                activation.activate_verified_window(HWND, PID, clock)
        self.assertEqual(api.attach_events(), [
            ("attach", CURRENT, TARGET_THREAD, True),
            ("attach", CURRENT, FOREGROUND_THREAD, True),
            ("bring", HWND),
            ("set_foreground", HWND),
            ("detach", CURRENT, FOREGROUND_THREAD, False),
            ("detach", CURRENT, TARGET_THREAD, False),
        ])
        clock.sleep.assert_called_once_with(0.25)
        self.assertEqual(api.user.IsWindow.call_count, 1)

    def test_timeouts_and_native_load_errors_raise_control_error(self):
        clock = Mock()
        clock.remaining.side_effect = TimeoutError("时间预算已用完")
        with patch.object(activation.ctypes, "WinDLL") as loader:
            with self.assertRaisesRegex(ControlError, "超时"):
                activation.activate_verified_window(HWND, PID, clock)
        loader.assert_not_called()

        with patch.object(activation.ctypes, "WinDLL",
                          side_effect=OSError("load failed")):
            with self.assertRaisesRegex(ControlError, "load failed"):
                activation.activate_verified_window(HWND, PID, FakeClock())

        api = FakeApi()
        clock = Mock()
        clock.remaining.return_value = 5.0
        clock.sleep.side_effect = TimeoutError("时间预算已用完")
        with patch.object(activation.ctypes, "WinDLL",
                          side_effect=[api.user, api.kernel]):
            with self.assertRaisesRegex(ControlError, "超时"):
                activation.activate_verified_window(HWND, PID, clock)
        self.assertEqual(api.attach_events()[-2:], [
            ("detach", CURRENT, FOREGROUND_THREAD, False),
            ("detach", CURRENT, TARGET_THREAD, False),
        ])

    def test_non_windows_call_raises_control_error_without_loading_libraries(self):
        clock = FakeClock()
        with patch.object(activation.sys, "platform", "linux"), \
                patch.object(activation.ctypes, "WinDLL", create=True) as loader:
            with self.assertRaisesRegex(ControlError, "Windows"):
                activation.activate_verified_window(HWND, PID, clock)
        loader.assert_not_called()
        self.assertEqual(clock.sleeps, [])

    def test_module_import_does_not_load_windows_libraries(self):
        module_name = "controllers._activation_import_probe"
        spec = importlib.util.spec_from_file_location(
            module_name, Path(activation.__file__).resolve())
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        module = importlib.util.module_from_spec(spec)
        with patch.object(activation.ctypes, "WinDLL",
                          side_effect=AssertionError("导入时不应加载 DLL")):
            spec.loader.exec_module(module)
        self.assertTrue(callable(module.activate_verified_window))
        self.assertIs(module.ControlError, ControlError)


if __name__ == "__main__":
    unittest.main()
