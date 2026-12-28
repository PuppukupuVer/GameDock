"""经核验窗口的短时前台激活；不置顶、不发送输入、不改系统设置。"""
from __future__ import annotations

import ctypes
import sys

from .base import ControlError

_SETTLE_SECONDS = 0.25


def _native():
    if sys.platform != "win32":
        raise ControlError("窗口激活需要 Windows 桌面")
    from ctypes import wintypes

    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    for name in ("IsWindow", "IsWindowVisible", "IsIconic"):
        func = getattr(user, name)
        func.argtypes, func.restype = [wintypes.HWND], wintypes.BOOL
    user.GetForegroundWindow.argtypes = []
    user.GetForegroundWindow.restype = wintypes.HWND
    user.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    user.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user.AttachThreadInput.restype = wintypes.BOOL
    for name in ("BringWindowToTop", "SetForegroundWindow"):
        func = getattr(user, name)
        func.argtypes, func.restype = [wintypes.HWND], wintypes.BOOL
    kernel.GetCurrentThreadId.argtypes = []
    kernel.GetCurrentThreadId.restype = wintypes.DWORD
    return user, kernel


def _verified_thread(user, hwnd, pid):
    if not user.IsWindow(hwnd):
        raise ControlError("目标窗口已失效")
    if not user.IsWindowVisible(hwnd):
        raise ControlError("目标窗口不可见")
    if user.IsIconic(hwnd):
        raise ControlError("目标窗口已最小化")
    from ctypes import wintypes

    owner = wintypes.DWORD()
    thread = user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
    if not thread:
        raise ControlError("无法读取目标窗口线程")
    if owner.value != pid:
        raise ControlError("目标窗口 PID 不一致")
    return thread


def activate_verified_window(hwnd, pid, clock):
    """核验窗口后短时切到前台，成功返回 None，失败抛 ControlError。"""
    if type(hwnd) is not int or hwnd <= 0 or type(pid) is not int or pid <= 0:
        raise ControlError("窗口或 PID 无效")
    try:
        clock.remaining()
        user, kernel = _native()
        target_thread = _verified_thread(user, hwnd, pid)
        foreground = user.GetForegroundWindow()
        if foreground == hwnd:
            return None
        foreground_thread = (
            user.GetWindowThreadProcessId(foreground, None) if foreground else 0
        )
        current = kernel.GetCurrentThreadId()
        attached = []
        cleanup_error = None
        try:
            for thread in dict.fromkeys((target_thread, foreground_thread)):
                if (thread and thread != current
                        and user.AttachThreadInput(current, thread, True)):
                    attached.append(thread)
            clock.remaining()
            user.BringWindowToTop(hwnd)
            user.SetForegroundWindow(hwnd)
        finally:
            for thread in reversed(attached):
                try:
                    detached = user.AttachThreadInput(current, thread, False)
                except Exception as exc:
                    cleanup_error = cleanup_error or exc
                else:
                    if not detached:
                        cleanup_error = cleanup_error or OSError(
                            f"AttachThreadInput 解绑线程 {thread} 返回 0"
                        )
        if cleanup_error is not None:
            raise ControlError(f"解除线程输入绑定失败：{cleanup_error}") from cleanup_error
        clock.sleep(_SETTLE_SECONDS)
        if _verified_thread(user, hwnd, pid) != target_thread:
            raise ControlError("目标窗口线程已变化")
        if user.GetForegroundWindow() != hwnd:
            raise ControlError("无法将目标窗口切换到前台")
        return None
    except ControlError:
        raise
    except TimeoutError as exc:
        raise ControlError("窗口激活超时") from exc
    except Exception as exc:
        raise ControlError(f"窗口激活失败：{exc}") from exc
