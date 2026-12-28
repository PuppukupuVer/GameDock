"""Windows 后台窗口截图。

使用纯 ctypes 的 PrintWindow(PW_RENDERFULLCONTENT) 抓取窗口画面。抓图路径
不会激活窗口、移动鼠标或发送输入；它也不保证目标窗口处于前台。后台截图
不等于后台输入：WindowsController 的 front 模式会在输入前激活并核验前台、
遮挡和坐标，postmessage 模式则通过窗口消息发送客户区输入。

窗口必须可见且未最小化。独占全屏、受保护内容和部分 DirectX 窗口可能返回
全黑帧，此时明确报错，不会用桌面截图冒充成功。
"""
from __future__ import annotations

import ctypes
import sys
import threading
from ctypes import wintypes
from typing import Callable

from PIL import Image, ImageStat

from .base import ControlError

PW_RENDERFULLCONTENT = 0x00000002
_BLACK_THRESHOLD = 8


class CaptureError(ControlError):
    """窗口当前无法通过后台方式取得有效画面。"""


class _Rect(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _RgbQuad(ctypes.Structure):
    _fields_ = [
        ("rgbBlue", wintypes.BYTE), ("rgbGreen", wintypes.BYTE),
        ("rgbRed", wintypes.BYTE), ("rgbReserved", wintypes.BYTE),
    ]


class _BitmapInfo(ctypes.Structure):
    _fields_ = [("bmiHeader", _BitmapInfoHeader),
                ("bmiColors", _RgbQuad * 1)]


class _GdiApi:
    def __init__(self):
        user = ctypes.WinDLL("user32", use_last_error=True)
        gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        user.GetWindowDC.argtypes = [wintypes.HWND]
        user.GetWindowDC.restype = wintypes.HDC
        user.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
        user.PrintWindow.restype = wintypes.BOOL
        user.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        user.ReleaseDC.restype = ctypes.c_int
        gdi.CreateCompatibleDC.argtypes = [wintypes.HDC]
        gdi.CreateCompatibleDC.restype = wintypes.HDC
        gdi.CreateDIBSection.argtypes = [
            wintypes.HDC, ctypes.POINTER(_BitmapInfo), wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
        ]
        gdi.CreateDIBSection.restype = wintypes.HBITMAP
        gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi.SelectObject.restype = wintypes.HGDIOBJ
        gdi.GdiFlush.argtypes = []
        gdi.GdiFlush.restype = wintypes.BOOL
        gdi.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi.DeleteObject.restype = wintypes.BOOL
        gdi.DeleteDC.argtypes = [wintypes.HDC]
        gdi.DeleteDC.restype = wintypes.BOOL
        self.user, self.gdi = user, gdi

    def print_window(self, hwnd, width, height):
        window_dc = self.user.GetWindowDC(int(hwnd))
        if not window_dc:
            raise CaptureError("无法取得窗口绘图区")
        memory_dc = bitmap = old = None
        try:
            memory_dc = self.gdi.CreateCompatibleDC(window_dc)
            if not memory_dc:
                raise CaptureError("无法创建窗口截图内存 DC")
            header = _BitmapInfoHeader(
                biSize=ctypes.sizeof(_BitmapInfoHeader), biWidth=width,
                biHeight=-height, biPlanes=1, biBitCount=32, biCompression=0,
            )
            info = _BitmapInfo(bmiHeader=header)
            bits = ctypes.c_void_p()
            bitmap = self.gdi.CreateDIBSection(
                memory_dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
            if not bitmap:
                raise CaptureError("无法创建窗口截图位图")
            old = self.gdi.SelectObject(memory_dc, bitmap)
            if not self.user.PrintWindow(int(hwnd), memory_dc, PW_RENDERFULLCONTENT):
                raise CaptureError("PrintWindow 未能抓取窗口画面")
            self.gdi.GdiFlush()
            if not bits.value:
                raise CaptureError("窗口截图缓冲区为空")
            buffer = ctypes.string_at(bits.value, width * height * 4)
            return Image.frombuffer(
                "RGB", (width, height), buffer, "raw", "BGRX", 0, 1).copy()
        finally:
            if old:
                self.gdi.SelectObject(memory_dc, old)
            if bitmap:
                self.gdi.DeleteObject(bitmap)
            if memory_dc:
                self.gdi.DeleteDC(memory_dc)
            self.user.ReleaseDC(int(hwnd), window_dc)


_GDI_LOCK = threading.Lock()
_GDI_API = None


def clear_cache(hwnd=None):
    """保留兼容入口；通用截图不再缓存控制器或句柄。"""
    return None


def cache_size():
    return 0


def _native_api():
    if sys.platform != "win32":
        raise CaptureError("Windows 后台截图需要 Windows 桌面")
    from . import win32
    return win32


def window_rect(hwnd):
    if sys.platform != "win32":
        raise CaptureError("Windows 后台截图需要 Windows 桌面")
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_Rect)]
    user.GetWindowRect.restype = wintypes.BOOL
    rect = _Rect()
    if not user.GetWindowRect(int(hwnd), ctypes.byref(rect)):
        raise CaptureError("无法读取窗口完整矩形")
    return rect.left, rect.top, rect.right, rect.bottom


def _window_box(hwnd, mode, rect_fn, api=None, expected_box=None):
    api = api or _native_api()
    api.physical_pixels()
    if not hwnd or not api.user.IsWindow(int(hwnd)):
        raise CaptureError("目标窗口已失效")
    if api.user.IsIconic(int(hwnd)) or not api.user.IsWindowVisible(int(hwnd)):
        raise CaptureError("目标窗口已最小化或不可见")
    box = expected_box
    if box is None:
        if mode == "client":
            box = api.bounds(int(hwnd))
        elif mode == "window":
            box = rect_fn(int(hwnd))
        else:
            raise ValueError(f"未知窗口截图坐标模式：{mode!r}")
    width, height = box[2] - box[0], box[3] - box[1]
    if width <= 0 or height <= 0:
        raise CaptureError("目标窗口尺寸无效")
    return api, box, (width, height)


def _check_frame(frame, size):
    if not isinstance(frame, Image.Image):
        raise CaptureError("后台截图没有返回图像")
    if frame.size != size:
        raise CaptureError(f"后台截图尺寸 {frame.size} 与窗口 {size} 不一致")
    return frame


def _valid_frame(frame, size):
    frame = _check_frame(frame, size)
    rgb = frame if frame.mode == "RGB" else frame.convert("RGB")
    if ImageStat.Stat(rgb.convert("L")).extrema[0][1] <= _BLACK_THRESHOLD:
        raise CaptureError("后台截图为全黑帧")
    return rgb


def _client_crop(outer, client):
    outer_size = (outer[2] - outer[0], outer[3] - outer[1])
    if outer_size[0] <= 0 or outer_size[1] <= 0:
        raise CaptureError("目标窗口外框尺寸无效")
    crop = (
        client[0] - outer[0], client[1] - outer[1],
        client[2] - outer[0], client[3] - outer[1],
    )
    if (crop[0] < 0 or crop[1] < 0
            or crop[2] > outer_size[0] or crop[3] > outer_size[1]):
        raise CaptureError("窗口客户区超出外框范围")
    return crop, outer_size


def _gdi_print_window(hwnd, size):
    global _GDI_API
    with _GDI_LOCK:
        if _GDI_API is None:
            _GDI_API = _GdiApi()
        return _GDI_API.print_window(hwnd, size[0], size[1])


def capture_window(hwnd, *, mode="client", rect_fn=None, foreground_fallback=False,
                   gdi_capture: Callable | None = None, api=None, box=None) -> Image.Image:
    """只读抓取窗口，返回 RGB 图像。

    mode="client" 使用客户区坐标（与 WindowsController 一致），mode="window"
    使用完整窗口矩形（含标题栏和边框，由 rect_fn 提供）。默认不读取桌面屏幕；
    只有显式 foreground_fallback=True 且目标确实是前台窗口时，才允许把
    ImageGrab 作为最后的回退。
    """
    rect_fn = rect_fn or window_rect
    api, box, size = _window_box(hwnd, mode, rect_fn, api=api, expected_box=box)
    errors = []

    def accept(frame, outer=None):
        frame = _valid_frame(frame, size)
        if mode == "client":
            current = api.bounds(int(hwnd))
            if outer is not None and rect_fn(int(hwnd)) != outer:
                raise CaptureError("截图期间窗口发生移动或缩放")
        else:
            current = rect_fn(int(hwnd))
        if current != box:
            raise CaptureError("截图期间窗口发生移动或缩放")
        if not api.user.IsWindow(int(hwnd)):
            raise CaptureError("截图期间目标窗口已失效")
        return frame

    try:
        gdi = gdi_capture or _gdi_print_window
        if mode == "client":
            client = api.bounds(int(hwnd))
            if client != box:
                raise CaptureError("截图期间窗口发生移动或缩放")
            outer = rect_fn(int(hwnd))
            crop, outer_size = _client_crop(outer, client)
            frame = gdi(int(hwnd), outer_size)
            _check_frame(frame, outer_size)
            if crop != (0, 0, outer_size[0], outer_size[1]):
                # PrintWindow 从外框原点绘制整窗，按客户区与外框的屏幕坐标差裁剪。
                frame = frame.crop(crop)
            return accept(frame, outer=outer)
        frame = gdi(int(hwnd), size)
        return accept(frame)
    except Exception as exc:
        errors.append(f"PrintWindow: {exc}")

    if foreground_fallback and api.user.GetForegroundWindow() == int(hwnd):
        try:
            from PIL import ImageGrab
            frame = ImageGrab.grab(bbox=box, all_screens=True)
            return accept(frame)
        except Exception as exc:
            errors.append(f"ImageGrab: {exc}")
    raise CaptureError("无法从后台取得有效窗口画面（" + "；".join(errors) + "）")


def capture_client(hwnd, **kwargs) -> Image.Image:
    return capture_window(hwnd, mode="client", **kwargs)


def capture_full_window(hwnd, **kwargs) -> Image.Image:
    return capture_window(hwnd, mode="window", **kwargs)
