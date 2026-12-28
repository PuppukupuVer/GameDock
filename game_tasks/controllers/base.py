"""两个平台共用物理像素坐标、输入检查和单调时钟。"""
from __future__ import annotations

import math
import time
from abc import ABC, abstractmethod
from typing import Callable

from PIL import Image


class ControlError(RuntimeError):
    pass


class TaskCancelled(ControlError):
    pass


class Deadline:
    def __init__(self, seconds: float, cancel=None):
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("超时必须是正数")
        self.end = time.monotonic() + seconds
        self.cancel = cancel

    def remaining(self) -> float:
        if self.cancel is not None and self.cancel.is_set():
            raise TaskCancelled("已请求停止")
        left = self.end - time.monotonic()
        if left <= 0:
            raise TimeoutError("时间预算已用完")
        return left

    def sleep(self, seconds: float):
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("等待秒数无效")
        delay = min(seconds, self.remaining())
        if self.cancel is None:
            time.sleep(delay)
        else:
            self.cancel.wait(delay)
        self.remaining()


class Controller(ABC):
    KEYS = {"back", "enter", "space", "up", "down", "left", "right"}

    def __init__(self, *, clock: Deadline, size=None, log: Callable = print):
        self.clock = clock
        self.log = log
        if size is not None and not (isinstance(size, (list, tuple)) and len(size) == 2
                                     and all(type(n) is int and n > 0 for n in size)):
            raise ValueError("size 必须是两个正整数 [宽, 高]")
        self.size = tuple(size) if size else None

    def screenshot(self) -> Image.Image:
        self.clock.remaining()
        image = self._grab()
        self.clock.remaining()
        self.check_size(image.size)
        self.size = image.size
        return image if image.mode == "RGB" else image.convert("RGB")

    def check_size(self, size):
        if self.size is not None and size != self.size:
            raise ControlError(f"画面尺寸变化，期望 {self.size}，实际 {size}，已停止")

    def _point(self, x, y):
        if self.size is None:
            self.screenshot()
        w, h = self.size
        if type(x) is not int or type(y) is not int or not (0 <= x < w and 0 <= y < h):
            raise ValueError(f"坐标 {(x, y)} 超出画面 {self.size} 或不是整数")
        return (x, y)

    def tap(self, x: int, y: int):
        start = self._point(x, y)
        self.clock.remaining()
        self.log(f"点击 {start}")
        self._pointer(start, start, 0)

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 400):
        if type(duration_ms) is not int or not 1 <= duration_ms <= 60000:
            raise ValueError("滑动时长必须是 1 至 60000 毫秒的整数")
        start, end = self._point(x1, y1), self._point(x2, y2)
        if self.clock.remaining() <= duration_ms / 1000:
            raise TimeoutError("剩余时间不足以完成滑动")
        self.log(f"滑动 {start} → {end}，{duration_ms} ms")
        self._pointer(start, end, duration_ms)

    def key(self, name: str):
        if name not in self.KEYS:
            raise ValueError(f"未知按键 {name!r}，可用 {sorted(self.KEYS)}")
        self.clock.remaining()
        self.log(f"按键 {name}")
        self._key(name)

    @abstractmethod
    def _grab(self) -> Image.Image: ...

    @abstractmethod
    def _pointer(self, start, end, duration_ms): ...

    @abstractmethod
    def _key(self, name): ...
