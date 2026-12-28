"""后台窗口截图测试；不访问真实窗口或原生库。"""
import ctypes
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from controllers import capture
from controllers.capture import CaptureError


class FakeWin32:
    def __init__(self, *, foreground=999, iconic=False, visible=True, valid=True):
        self.user = SimpleNamespace(
            IsWindow=Mock(return_value=valid),
            IsIconic=Mock(return_value=iconic),
            IsWindowVisible=Mock(return_value=visible),
            GetForegroundWindow=Mock(return_value=foreground),
            SetForegroundWindow=Mock(),
        )
        self.box = (10, 20, 110, 80)
        self.bounds = Mock(side_effect=lambda hwnd: self.box)
        self.physical_pixels = Mock()


def window_frame(outer, client):
    width, height = outer[2] - outer[0], outer[3] - outer[1]
    left, top = client[0] - outer[0], client[1] - outer[1]
    right, bottom = client[2] - outer[0], client[3] - outer[1]
    frame = Image.new("RGB", (width, height), (210, 40, 40))
    frame.paste((230, 200, 10), (0, 0, width, top))
    frame.paste((20, 170, 40), (left, top, right, bottom))
    frame.paste((255, 0, 0), (left, top, left + 3, top + 3))
    frame.paste((0, 255, 0), (right - 3, top, right, top + 3))
    frame.paste((0, 0, 255), (left, bottom - 3, left + 3, bottom))
    frame.paste((255, 255, 0), (right - 3, bottom - 3, right, bottom))
    return frame


class CaptureWindowTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeWin32()
        self.outer = (0, 10, 120, 80)
        native = patch("controllers.capture._native_api", return_value=self.api)
        self.native = native.start()
        self.addCleanup(native.stop)
        rect = patch("controllers.capture.window_rect", side_effect=lambda _: self.outer)
        self.rect = rect.start()
        self.addCleanup(rect.stop)

    def test_client_printwindow_crops_full_frame_using_outer_and_client_rects(self):
        outer, client = (0, 10, 120, 90), (10, 20, 110, 80)
        full = window_frame(outer, client)
        calls = []

        def print_window(hwnd, size):
            calls.append((hwnd, size))
            return full.crop((0, 0, size[0], size[1]))

        frame = capture.capture_client(
            123, rect_fn=lambda _: outer, gdi_capture=print_window)

        self.assertEqual(calls, [(123, (120, 80))])
        self.assertEqual(frame.size, (100, 60))
        self.assertEqual(frame.getpixel((0, 0)), (255, 0, 0))
        self.assertEqual(frame.getpixel((99, 0)), (0, 255, 0))
        self.assertEqual(frame.getpixel((0, 59)), (0, 0, 255))
        self.assertEqual(frame.getpixel((99, 59)), (255, 255, 0))
        self.assertEqual(frame.getpixel((50, 30)), (20, 170, 40))

    def test_client_printwindow_supports_negative_screen_coordinates(self):
        outer = (-240, -170, -120, -90)
        client = (-230, -160, -130, -100)
        self.api.box = client
        self.outer = outer
        full = window_frame(outer, client)
        gdi = Mock(return_value=full)

        frame = capture.capture_client(123, gdi_capture=gdi)

        gdi.assert_called_once_with(123, (120, 80))
        self.assertEqual(frame.size, (100, 60))
        self.assertEqual(frame.getpixel((0, 0)), (255, 0, 0))
        self.assertEqual(frame.getpixel((99, 0)), (0, 255, 0))
        self.assertEqual(frame.getpixel((0, 59)), (0, 0, 255))
        self.assertEqual(frame.getpixel((99, 59)), (255, 255, 0))

    def test_client_printwindow_black_client_with_bright_title_bar_is_rejected(self):
        outer, client = (0, 10, 120, 80), (10, 20, 110, 80)
        full = window_frame(outer, client)
        full.paste((0, 0, 0), (10, 10, 110, 70))
        gdi = Mock(return_value=full)

        with self.assertRaisesRegex(CaptureError, "全黑"):
            capture.capture_client(123, gdi_capture=gdi)
        gdi.assert_called_once_with(123, (120, 70))

    def test_client_printwindow_borderless_uses_whole_frame_without_crop(self):
        outer = client = (-20, -10, 80, 50)
        self.api.box = client
        self.outer = outer
        full = window_frame(outer, client)
        gdi = Mock(return_value=full)

        frame = capture.capture_client(123, gdi_capture=gdi)

        gdi.assert_called_once_with(123, (100, 60))
        self.assertEqual(frame.mode, "RGB")
        self.assertEqual(frame.size, (100, 60))
        self.assertEqual(frame.tobytes(), full.tobytes())

    def test_printwindow_full_frame_size_mismatch_is_rejected(self):
        gdi = Mock(return_value=Image.new("RGB", (100, 60), (30, 40, 50)))
        with self.assertRaisesRegex(CaptureError, "尺寸.*不一致"):
            capture.capture_client(123, gdi_capture=gdi)
        gdi.assert_called_once_with(123, (120, 70))

    def test_client_outside_or_invalid_outer_geometry_is_rejected_before_capture(self):
        cases = {
            "left": ((0, 10, 120, 80), (-1, 20, 99, 80)),
            "top": ((0, 10, 120, 80), (10, 9, 110, 69)),
            "right": ((0, 10, 120, 80), (10, 20, 121, 80)),
            "bottom": ((0, 10, 120, 80), (10, 20, 110, 81)),
            "zero_width_outer": ((10, 10, 10, 80), (10, 20, 110, 80)),
            "zero_height_outer": ((0, 10, 120, 10), (10, 20, 110, 80)),
            "inverted_outer": ((120, 10, 0, 80), (10, 20, 110, 80)),
        }
        for name, (outer, client) in cases.items():
            with self.subTest(name=name):
                self.outer = outer
                self.api.box = client
                gdi = Mock()
                with self.assertRaisesRegex(CaptureError, "外框"):
                    capture.capture_client(123, gdi_capture=gdi)
                gdi.assert_not_called()

    def test_minimized_or_invisible_window_is_rejected_without_fallback(self):
        fallback = Mock()
        for visible, iconic in ((True, True), (False, False)):
            with self.subTest(visible=visible, iconic=iconic):
                self.api.user.IsWindowVisible.return_value = visible
                self.api.user.IsIconic.return_value = iconic
                with self.assertRaisesRegex(CaptureError, "最小化或不可见"):
                    capture.capture_client(123, gdi_capture=fallback)
        fallback.assert_not_called()

    def test_window_moving_during_capture_is_rejected(self):
        fallback = Mock(return_value=Image.new("RGB", (120, 70), (30, 40, 50)))
        self.api.bounds.side_effect = [(10, 20, 110, 80), (11, 20, 111, 80)]
        with self.assertRaisesRegex(CaptureError, "移动或缩放"):
            capture.capture_client(123, gdi_capture=fallback)
        fallback.assert_not_called()

    def test_window_geometry_changes_during_printwindow_are_rejected(self):
        outer = (0, 10, 120, 80)
        client = (10, 20, 110, 80)
        cases = {
            "client_moved": (outer, (11, 20, 111, 80)),
            "client_resized": (outer, (10, 20, 111, 81)),
            "outer_moved": ((1, 10, 121, 80), client),
            "outer_resized": ((0, 10, 130, 90), client),
        }
        for name, (changed_outer, changed_client) in cases.items():
            with self.subTest(name=name):
                self.api.bounds = Mock(side_effect=[client, client, changed_client])
                self.rect.side_effect = [outer, changed_outer]
                gdi = Mock(return_value=window_frame(outer, client))
                with self.assertRaisesRegex(CaptureError, "移动或缩放"):
                    capture.capture_client(123, gdi_capture=gdi)
                gdi.assert_called_once_with(123, (120, 70))

    def test_full_window_mode_uses_window_rect_not_client_rect(self):
        full = window_frame((0, 0, 120, 80), (10, 10, 110, 70))
        fallback = Mock(return_value=full)
        frame = capture.capture_full_window(
            123, rect_fn=lambda hwnd: (0, 0, 120, 80), gdi_capture=fallback)
        self.assertEqual(frame.size, (120, 80))
        self.assertEqual(frame.tobytes(), full.tobytes())
        fallback.assert_called_once_with(123, (120, 80))
        self.api.bounds.assert_not_called()

    def test_foreground_fallback_requires_explicit_permission_and_foreground(self):
        black = Mock(return_value=Image.new("RGB", (120, 70), (0, 0, 0)))
        with patch("PIL.ImageGrab.grab",
                   return_value=Image.new("RGB", (100, 60), (60, 70, 80))) as grab:
            with self.assertRaisesRegex(CaptureError, "全黑"):
                capture.capture_client(123, gdi_capture=black)
            grab.assert_not_called()
            self.api.user.GetForegroundWindow.return_value = 123
            frame = capture.capture_client(123, gdi_capture=black,
                                           foreground_fallback=True)
            self.assertEqual(frame.getpixel((0, 0)), (60, 70, 80))
            grab.assert_called_once_with(
                bbox=(10, 20, 110, 80), all_screens=True)
            grab.reset_mock()
            self.api.user.GetForegroundWindow.return_value = 999
            with self.assertRaises(CaptureError):
                capture.capture_client(123, gdi_capture=black,
                                       foreground_fallback=True)
            grab.assert_not_called()


class GdiCaptureTests(unittest.TestCase):
    def test_gdi_printwindow_releases_all_resources_on_success_and_failure(self):
        user = SimpleNamespace(
            GetWindowDC=Mock(return_value=11),
            PrintWindow=Mock(return_value=1),
            ReleaseDC=Mock(),
        )
        gdi = SimpleNamespace(
            CreateCompatibleDC=Mock(return_value=22),
            CreateDIBSection=Mock(return_value=33),
            SelectObject=Mock(return_value=44),
            GdiFlush=Mock(),
            DeleteObject=Mock(),
            DeleteDC=Mock(),
        )
        gdi_api = capture._GdiApi.__new__(capture._GdiApi)
        gdi_api.user, gdi_api.gdi = user, gdi

        def bits(*args):
            pointer = args[3]
            pointer._obj.value = 100
            return 33
        gdi.CreateDIBSection.side_effect = bits
        with patch.object(ctypes, "string_at", return_value=b"\x1e\x14\x0a\x00" * (4 * 3)):
            frame = gdi_api.print_window(123, 4, 3)
        self.assertEqual(frame.size, (4, 3))
        user.PrintWindow.assert_called_once_with(123, 22, capture.PW_RENDERFULLCONTENT)
        gdi.SelectObject.assert_any_call(22, 44)
        gdi.DeleteObject.assert_called_once_with(33)
        gdi.DeleteDC.assert_called_once_with(22)
        user.ReleaseDC.assert_called_once_with(123, 11)

        for mock in (gdi.DeleteObject, gdi.DeleteDC, user.ReleaseDC):
            mock.reset_mock()
        gdi.SelectObject.reset_mock()
        user.PrintWindow.return_value = 0
        with self.assertRaisesRegex(CaptureError, "PrintWindow"):
            gdi_api.print_window(123, 4, 3)
        gdi.SelectObject.assert_any_call(22, 44)
        gdi.DeleteObject.assert_called_once_with(33)
        gdi.DeleteDC.assert_called_once_with(22)
        user.ReleaseDC.assert_called_once_with(123, 11)

    def test_gdi_black_frame_is_not_success_and_lock_is_released(self):
        frame = Image.new("RGB", (120, 70), (0, 0, 0))
        api = SimpleNamespace(print_window=Mock(return_value=frame))
        with patch.object(capture, "_GDI_API", api):
            with self.assertRaisesRegex(CaptureError, "全黑"):
                capture.capture_client(
                    123, rect_fn=lambda _: (0, 10, 120, 80), api=FakeWin32())
        api.print_window.assert_called_once_with(123, 120, 70)
        self.assertFalse(capture._GDI_LOCK.locked())


if __name__ == "__main__":
    unittest.main()
