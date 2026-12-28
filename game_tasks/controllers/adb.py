"""只向指定序列号发送 ADB 命令，不自动选择、配对或连接设备。"""
from __future__ import annotations

import io
import re
import subprocess

from PIL import Image

from .base import Controller, ControlError


def _call(argv, timeout):
    try:
        result = subprocess.run(argv, capture_output=True, timeout=timeout,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError as exc:
        raise ControlError("找不到 ADB，请检查 adb 路径或 PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"ADB 命令超时（{timeout:.1f} 秒）") from exc
    if result.returncode:
        message = (result.stderr or result.stdout).decode("utf-8", "replace").strip()
        raise ControlError(f"ADB 返回 {result.returncode}，{message[:300]}")
    return result.stdout


def devices(adb="adb"):
    return _call([adb, "devices", "-l"], 10).decode("utf-8", "replace").strip()


class AdbController(Controller):
    CODES = {"back": 4, "enter": 66, "space": 62, "up": 19, "down": 20,
             "left": 21, "right": 22}

    def __init__(self, *, serial, adb="adb", package=None, **kwargs):
        super().__init__(**kwargs)
        if not isinstance(serial, str) or not serial or any(c.isspace() for c in serial):
            raise ValueError("必须显式指定 adb devices 列出的 serial")
        if not isinstance(adb, str) or not adb.strip():
            raise ValueError("请指定 adb 可执行文件")
        if package is not None and (
            not isinstance(package, str) or not re.fullmatch(r"[\w.]+", package, re.ASCII)
        ):
            raise ValueError("package 应为安卓应用包名")
        self.serial, self.adb, self.package = serial, adb, package

    def _run(self, *args, limit=15):
        return _call([self.adb, "-s", self.serial, *args],
                     min(limit, self.clock.remaining()))

    def _check_app(self):
        if not self.package:
            return
        output = self._run("shell", "dumpsys", "window").decode("utf-8", "replace")
        focus = re.search(r"mCurrentFocus=Window\{[^\n}]*?\s([\w.]+)/", output)
        if not focus or focus[1] != self.package:
            raise ControlError("无法确认目标应用在前台，请核对 package 和当前画面")

    def _grab(self):
        self._check_app()
        data = self._run("exec-out", "screencap", "-p")
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ControlError("未收到有效的 ADB PNG 截图")
        try:
            image = Image.open(io.BytesIO(data))
            image.load()
            return image
        except OSError as exc:
            raise ControlError("ADB 截图损坏或不完整") from exc

    def _pointer(self, start, end, duration_ms):
        # 设备可能在两次操作间旋转。重新检查实际帧，避免把旧坐标点到新画面。
        self.screenshot()
        if duration_ms:
            if self.clock.remaining() <= duration_ms / 1000:
                raise TimeoutError("剩余时间不足以完成滑动")
            self._run("shell", "input", "swipe", *map(str, (*start, *end, duration_ms)),
                      limit=duration_ms / 1000 + 10)
        else:
            self._run("shell", "input", "tap", *map(str, start))

    def _key(self, name):
        self._check_app()
        self._run("shell", "input", "keyevent", str(self.CODES[name]))
