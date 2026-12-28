"""Windows 客户区控制器：后台截图与可选窗口消息输入。

postmessage 是尽力而为的后台输入方式：客户区坐标会按屏幕点路由到目标顶层
窗口内最深且可见、启用的子窗口，并对顶层与当前子窗口发送激活消息。部分游戏
仍可能忽略窗口消息，届时可改用 front 模式。
"""
from __future__ import annotations

import sys
import time

from .base import Controller, ControlError
from .capture import capture_client


def native():
    if sys.platform != "win32":
        raise ControlError("Windows 控制器需要 Windows 桌面")
    from . import win32
    return win32


class WindowsController(Controller):
    CODES = {"back": 0x1B, "enter": 0x0D, "space": 0x20,
             "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28}
    INPUT_MODES = frozenset(("front", "postmessage"))

    def __init__(self, *, title, pid=None, focus=False, input="front", **kwargs):
        super().__init__(**kwargs)
        if not isinstance(title, str) or not title.strip():
            raise ValueError("必须提供完整的窗口标题 title")
        if pid is not None and (type(pid) is not int or pid <= 0):
            raise ValueError("pid 必须是正整数")
        if input not in self.INPUT_MODES:
            raise ValueError("input 必须是 front 或 postmessage")
        self.title, self.pid, self.focus, self.input = title, pid, focus, input
        self.hwnd = None
        self._post_foreground = object()
        self._post_visible = object()
        self._post_active_target = None

    def _locate(self):
        self.clock.remaining()
        api = native()
        if self.hwnd is None:
            api.physical_pixels()
            matches = [(hwnd, pid) for hwnd, title, pid in api.windows()
                       if title == self.title and (self.pid is None or pid == self.pid)]
            if len(matches) != 1:
                raise ControlError(f"匹配到 {len(matches)} 个窗口，请核对完整标题或指定 pid")
            self.hwnd, self.pid = matches[0]
        return api

    def _capture_bounds(self):
        api = self._locate()
        if api.identity(self.hwnd) != (self.title, self.pid):
            raise ControlError("原窗口已消失或身份变化")
        if api.user.IsIconic(self.hwnd) or not api.user.IsWindowVisible(self.hwnd):
            raise ControlError("目标窗口已最小化或不可见")
        box = api.bounds(self.hwnd)
        x, y, right, bottom = box
        self.check_size((right - x, bottom - y))
        return box

    def _input_bounds(self, *, activate=True):
        api = native()
        box = self._capture_bounds()
        if self.input == "postmessage":
            return api, box
        if api.user.GetForegroundWindow() != self.hwnd:
            if not activate or not self.focus:
                raise ControlError("目标窗口不在前台，请切换到目标或使用 --focus")
            api.user.SetForegroundWindow(self.hwnd)
            self.clock.sleep(0.2)
            if api.user.GetForegroundWindow() != self.hwnd:
                raise ControlError("无法将目标窗口切换到前台，未发送输入")
        return api, box

    def _bounds(self):
        """兼容旧入口：返回已通过前台检查的客户区矩形。"""
        return self._input_bounds()[1]

    def _grab(self):
        api = native()
        box = self._capture_bounds()
        image = capture_client(self.hwnd, api=api, box=box)
        if self._capture_bounds() != box:
            raise ControlError("截图时窗口发生移动")
        return image

    def _post_prepare(self):
        api = self._locate()
        foreground = api.user.GetForegroundWindow()
        visible = bool(api.user.IsWindowVisible(self.hwnd))
        state = (foreground, visible)
        try:
            box = self._capture_bounds()
        except BaseException:
            self._post_foreground, self._post_visible = state
            raise
        if state != (self._post_foreground, self._post_visible):
            api.post_activate(self.hwnd)
            self._post_foreground, self._post_visible = state
            self._post_active_target = self.hwnd
        return api, box

    def _post_target(self, api, box, x, y):
        screen_x, screen_y = box[0] + x, box[1] + y
        if not (box[0] <= screen_x < box[2] and box[1] <= screen_y < box[3]):
            raise ControlError("目标坐标超出窗口客户区")
        target = api.child_at_point(self.hwnd, screen_x, screen_y)
        if type(target) is not int or target == 0:
            return self.hwnd, (x, y), (screen_x, screen_y)
        if not api.post_target_valid(self.hwnd, target):
            raise ControlError("目标子窗口已失效")
        return target, api.screen_to_client(target, screen_x, screen_y), (screen_x, screen_y)

    def _post_activate_target(self, api, target):
        if target != self._post_active_target:
            api.post_activate(target)
            self._post_active_target = target

    def _post_target_point(self, api, target, top_x, top_y, screen_x, screen_y):
        if not api.post_target_valid(self.hwnd, target):
            raise ControlError("目标子窗口已失效")
        if target == self.hwnd:
            return top_x, top_y
        return api.screen_to_client(target, screen_x, screen_y)

    def _post_release(self, api, target, target_point, top_point):
        if api.post_target_valid(self.hwnd, target):
            api.post_mouse(target, api.WM_LBUTTONUP, *target_point)
        else:
            api.post_mouse(self.hwnd, api.WM_LBUTTONUP, *top_point)

    def _post_pointer(self, start, end, duration_ms):
        api, box = self._post_prepare()
        if api.user.GetAsyncKeyState(1) & 0x8000:
            raise ControlError("鼠标左键已被按住")
        target, start_point, _ = self._post_target(api, box, *start)
        self._post_activate_target(api, target)
        api.post_mouse(target, api.WM_MOUSEMOVE, *start_point)
        x, y = start
        last_target, last_top = start_point, start
        held = False
        try:
            held = True
            api.post_mouse(target, api.WM_LBUTTONDOWN, *start_point,
                           wparam=api.MK_LBUTTON)
            if duration_ms:
                began = time.monotonic()
                while True:
                    fraction = min(1.0, (time.monotonic() - began) * 1000 / duration_ms)
                    current_top = (round(x + (end[0] - x) * fraction),
                                   round(y + (end[1] - y) * fraction))
                    current_screen = (box[0] + current_top[0], box[1] + current_top[1])
                    if self._capture_bounds() != box:
                        raise ControlError("操作时窗口发生移动")
                    current_target = self._post_target_point(
                        api, target, *current_top, *current_screen)
                    api.post_mouse(target, api.WM_MOUSEMOVE, *current_target,
                                   wparam=api.MK_LBUTTON)
                    last_target, last_top = current_target, current_top
                    if fraction >= 1:
                        break
                    self.clock.sleep(0.015)
            else:
                self.clock.sleep(0.05)
            api.post_mouse(target, api.WM_LBUTTONUP, *last_target)
            held = False
        except BaseException:
            if held:
                self._post_release(api, target, last_target, last_top)
            raise

    def _pointer(self, start, end, duration_ms):
        if self.input == "postmessage":
            return self._post_pointer(start, end, duration_ms)
        api, box = self._input_bounds()
        if api.user.GetAsyncKeyState(1) & 0x8000:
            raise ControlError("鼠标左键已被按住")
        x, y = start

        def move(fraction):
            if self._input_bounds(activate=False)[1] != box:
                raise ControlError("操作时窗口发生移动")
            api.move(self.hwnd, box[0] + round(x + (end[0] - x) * fraction),
                     box[1] + round(y + (end[1] - y) * fraction))

        move(0)
        if self._input_bounds(activate=False)[1] != box:
            raise ControlError("鼠标定位后窗口发生移动")
        try:
            api.send(mouse=2)  # MOUSEEVENTF_LEFTDOWN
            if duration_ms:
                began = time.monotonic()
                while True:
                    fraction = min(1.0, (time.monotonic() - began) * 1000 / duration_ms)
                    move(fraction)
                    if fraction >= 1:
                        break
                    self.clock.sleep(0.015)
            else:
                self.clock.sleep(0.05)
        finally:
            api.send(mouse=4)  # MOUSEEVENTF_LEFTUP

    def _key(self, name):
        if self.input == "postmessage":
            api, _ = self._post_prepare()
            vk = self.CODES[name]
            if api.user.GetAsyncKeyState(vk) & 0x8000:
                raise ControlError("目标按键已被按住")
            api.post_key(self.hwnd, vk)
            try:
                self.clock.sleep(0.05)
            finally:
                api.post_key(self.hwnd, vk, up=True)
            return
        self._input_bounds()
        api, vk = native(), self.CODES[name]
        if api.user.GetAsyncKeyState(vk) & 0x8000:
            raise ControlError("目标按键已被按住")
        try:
            api.send(vk=vk)
            self.clock.sleep(0.05)
        finally:
            api.send(vk=vk, up=True)
