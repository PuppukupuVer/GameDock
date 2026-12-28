"""Windows 物理像素坐标换算测试；不向当前桌面发送输入。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from controllers import ControlError
from controllers import win32


class Win32Tests(unittest.TestCase):
    def test_absolute_coordinates_cover_primary_and_virtual_desktops(self):
        self.assertEqual(win32.absolute_mouse_coordinates(0, 0, 0, 0, 2560, 1440),
                         (0, 0))
        self.assertEqual(
            win32.absolute_mouse_coordinates(2559, 1439, 0, 0, 2560, 1440),
            (65535, 65535),
        )
        self.assertEqual(
            win32.absolute_mouse_coordinates(-1280, 360, -1920, 0, 3840, 1080),
            (10925, 21865),
        )

    def test_absolute_coordinates_reject_outside_or_invalid_desktop(self):
        with self.assertRaisesRegex(ControlError, "虚拟桌面"):
            win32.absolute_mouse_coordinates(0, 0, 0, 0, 1, 1080)
        with self.assertRaisesRegex(ControlError, "不在虚拟桌面"):
            win32.absolute_mouse_coordinates(2560, 100, 0, 0, 2560, 1440)

    def test_click_screen_uses_absolute_input_and_releases_button(self):
        sent = []
        user = Mock()
        user.GetSystemMetrics.side_effect = [0, 0, 2560, 1440]
        user.SendInput.side_effect = lambda count, event, size: sent.append(
            event._obj.payload.mouse.flags
        ) or 1
        user.GetCursorPos.side_effect = lambda target: (
            setattr(target._obj, "x", 1766),
            setattr(target._obj, "y", 925),
            True,
        )[-1]
        with patch.object(win32, "user", user), \
                patch.object(win32, "physical_pixels") as aware, \
                patch.object(win32.time, "sleep"):
            win32.click_screen(1766, 925)
        aware.assert_called_once_with()
        self.assertEqual(sent, [
            win32.MOUSEEVENTF_MOVE | win32.MOUSEEVENTF_ABSOLUTE
            | win32.MOUSEEVENTF_VIRTUALDESK,
            win32.MOUSEEVENTF_LEFTDOWN,
            win32.MOUSEEVENTF_LEFTUP,
        ])

    def test_postmessage_coordinates_key_lparam_and_failures(self):
        self.assertEqual(win32.message_point(48, 32), (32 << 16) | 48)
        self.assertEqual(win32.message_point_from_lparam((32 << 16) | 48), (48, 32))
        self.assertEqual(win32.message_point_from_lparam((-2 & 0xFFFF) << 16 | 7), (7, -2))
        user = Mock()
        user.MapVirtualKeyW.return_value = 0x1C
        user.PostMessageW.return_value = 1
        with patch.object(win32, "user", user):
            down = win32.key_lparam(0x0D, up=False)
            up = win32.key_lparam(0x0D, up=True)
            self.assertEqual(down, (0x1C << 16) | 1)
            self.assertEqual(up, down | (1 << 30) | (1 << 31))
            win32.post_activate(123)
            win32.post_mouse(123, win32.WM_MOUSEMOVE, 48, 32)
            win32.post_mouse_button(123, "left", 48, 32)
            win32.post_mouse_button(123, "left", 48, 32, up=True)
            win32.post_mouse_wheel(123, 10, 20, 120)
            win32.post_mouse_wheel(123, 10, 20, -120)
            self.assertEqual(user.PostMessageW.call_args_list, [
                call(123, win32.WM_ACTIVATE, win32.WA_ACTIVE, 0),
                call(123, win32.WM_MOUSEMOVE, 0, (32 << 16) | 48),
                call(123, win32.WM_LBUTTONDOWN, win32.MK_LBUTTON, (32 << 16) | 48),
                call(123, win32.WM_LBUTTONUP, 0, (32 << 16) | 48),
                call(123, win32.WM_MOUSEWHEEL, 120 << 16, (20 << 16) | 10),
                call(123, win32.WM_MOUSEWHEEL, (-120 & 0xFFFF) << 16, (20 << 16) | 10),
            ])
            user.PostMessageW.return_value = 0
            with self.assertRaisesRegex(ControlError, "拒绝发送"):
                win32.post_activate(123)

    def test_child_hit_testing_is_depth_first_and_filters_windows(self):
        user = Mock()
        child_hits = []
        user.IsWindow.side_effect = lambda hwnd: bool(hwnd)
        user.GetAncestor.side_effect = lambda hwnd, flag: 10
        user.GetWindowThreadProcessId.side_effect = lambda hwnd, pid: (
            setattr(pid._obj, "value", 42 if hwnd != 15 else 77), 1)[-1]
        user.IsWindowVisible.side_effect = lambda hwnd: hwnd != 16
        user.IsWindowEnabled.side_effect = lambda hwnd: hwnd != 17
        children = {
            10: [19, 11, 14, 15, 16],
            11: [12],
            12: [13],
            14: [17],
            15: [18],
        }

        def window(hwnd, command):
            values = children.get(hwnd, [])
            if command == win32.GW_CHILD:
                return values[0] if values else None
            for siblings in children.values():
                if hwnd in siblings:
                    index = siblings.index(hwnd)
                    return siblings[index + 1] if index + 1 < len(siblings) else None
            return None

        user.GetWindow.side_effect = window
        user.ScreenToClient.side_effect = lambda hwnd, point: (
            child_hits.append(hwnd),
            setattr(point._obj, "x", 5), setattr(point._obj, "y", 5), True)[-1]
        user.GetClientRect.side_effect = lambda hwnd, rect: (
            setattr(rect._obj, "right", 100), setattr(rect._obj, "bottom", 100), True)[-1]
        with patch.object(win32, "user", user):
            self.assertEqual(win32.child_windows(10), [19, 11, 12, 13, 14])
            self.assertEqual(win32.child_at_point(10, 50, 50), 13)
            self.assertNotIn(15, child_hits)
            self.assertNotIn(18, child_hits)

        user.IsWindowVisible.side_effect = lambda hwnd: hwnd not in (13, 16, 19)
        with patch.object(win32, "user", user):
            self.assertEqual(win32.child_at_point(10, 50, 50), 12)

        user.GetAncestor.side_effect = lambda hwnd, flag: 99 if hwnd == 14 else 10
        with patch.object(win32, "user", user):
            self.assertNotIn(14, win32.child_windows(10))

    def test_child_coordinates_and_invalid_window_checks(self):
        user = Mock()
        user.IsWindow.return_value = True
        user.ClientToScreen.side_effect = lambda hwnd, point: (
            setattr(point._obj, "x", 70), setattr(point._obj, "y", 90), True)[-1]
        user.ScreenToClient.side_effect = lambda hwnd, point: (
            setattr(point._obj, "x", 7), setattr(point._obj, "y", 9), True)[-1]
        with patch.object(win32, "user", user):
            self.assertEqual(win32.client_to_screen(10, 5, 6), (70, 90))
            self.assertEqual(win32.screen_to_client(11, 70, 90), (7, 9))
        user.IsWindow.return_value = False
        with patch.object(win32, "user", user):
            with self.assertRaisesRegex(ControlError, "失效"):
                win32.client_to_screen(10, 5, 6)
            with self.assertRaisesRegex(ControlError, "失效"):
                win32.screen_to_client(11, 70, 90)


if __name__ == "__main__":
    unittest.main()
