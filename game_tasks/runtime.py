"""单次任务的运行上下文、互斥和结果记录。"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from threading import Event
from typing import Callable

from PIL import Image

from controllers import Controller, ControlError, Deadline, controller
from controllers.base import TaskCancelled
from input_policy import apply_input, validate_input

RUN = Path(os.environ["GAMEDOCK_RUN_DIR"]).expanduser() if os.environ.get(
    "GAMEDOCK_RUN_DIR") else Path(__file__).resolve().parent / "run"


@dataclass
class Context:
    device: Controller
    folder: Path
    initial_frame: Image.Image

    def log(self, message):
        self.device.log(message)

    def sleep(self, seconds: float):
        self.device.clock.sleep(seconds)

    def save(self, image: Image.Image, name="screen") -> Path:
        if not re.fullmatch(r"[\w-]+", name):
            raise ValueError("截图名称仅允许文字、数字、下划线和连字符")
        path = self.folder / f"{name}.png"
        image.save(path)
        self.log(f"保存截图 {path.name}")
        return path

    def wait_for(self, label: str, match: Callable[[Image.Image], bool], *,
                 timeout=15, interval=0.5) -> Image.Image:
        """轮询直到识别成功，返回命中的那帧。局部等待不能延长整项任务。"""
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError("轮询间隔必须是正数")
        clock = self.device.clock
        stage = Deadline(timeout, clock.cancel)
        stage.end = min(stage.end, clock.end)
        self.log(f"等待 {label}")
        self.device.clock = stage
        try:
            while True:
                frame = self.device.screenshot()
                matched = match(frame)
                stage.remaining()
                if matched:
                    return frame
                stage.sleep(interval)
        except TimeoutError as exc:
            raise TimeoutError(f"等待「{label}」超时，{exc}") from exc
        finally:
            self.device.clock = clock


@dataclass(frozen=True)
class Task:
    target: str
    action: Callable[[Context], str]
    timeout: float = 300


@dataclass
class AssistantContext:
    clock: Deadline
    log: Callable[[str], None]
    ready: Event
    evidence: dict
    preflight: bool
    folder: Path | None = None
    input: str = "front"


@dataclass(frozen=True)
class AssistantTask:
    """外部助手自行启动游戏和操作，不需要绑定到已打开的窗口。"""
    title: str
    target: str
    background: bool
    description: str
    action: Callable[[AssistantContext], str]
    timeout: float
    update: Callable[[AssistantContext], str] | None = None
    input: str = "front"


@contextmanager
def exclusive(root, config):
    # 前台 Windows 任务共用物理输入锁；后台助手及 ADB 设备各自加锁。
    key = "adb-" + config["serial"] if config["type"] == "adb" else config["type"]
    lock = root / (re.sub(r"[^\w.-]", "_", key) + ".lock")
    with lock.open("a+b") as stream:
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ControlError("目标已被其他任务占用或无法加锁") from exc
        yield


def execute(name: str, task: Task | AssistantTask, config: dict | None, *, focus=False, delay=0,
            root: Path = RUN, cancel=None, on_create=None, ready=None, after=None,
            preflight=False, update_only=False) -> int:
    if update_only and (preflight or after or not isinstance(task, AssistantTask) or not task.update):
        raise ValueError("仅更新需要单独执行且必须有独立更新入口")
    root.mkdir(parents=True, exist_ok=True)
    start = datetime.now()
    began = time.monotonic()
    folder = Path(tempfile.mkdtemp(prefix=start.strftime("%Y%m%d-%H%M%S-"), dir=root))
    report = dict(task=name, target=task.target, started_at=start.isoformat(timespec="seconds"),
                  status="failed", reason="任务意外中断")

    def log(message):
        line = f"[{datetime.now():%H:%M:%S}] {message}"
        with (folder / "run.log").open("a", encoding="utf-8") as stream:
            print(line, file=stream)
        if sys.stdout is not None:
            print(line, flush=True)

    try:
        if on_create:
            on_create(folder)
        log(f"{name} / {task.target}，报告目录 {folder}")
        clock = Deadline(60 if preflight else task.timeout, cancel)
        assistant = isinstance(task, AssistantTask)
        if assistant:
            target_config = config if isinstance(config, dict) else {}
            requested = apply_input(name, validate_input(target_config.get("input", task.input)))
            lock_type = "background-" + name if task.background else "windows"
            config = {"type": lock_type}
            report.update(title=task.title, preflight=preflight, update_only=update_only, evidence={})
            ctx = AssistantContext(clock, log, ready or Event(), report["evidence"],
                                   preflight, folder, requested)
        elif preflight:
            raise ValueError("仅外部助手支持此项预检")
        else:
            device = controller(config, clock=clock, log=log, focus=focus)
        with exclusive(root, config):
            if after:
                log("等待前序后台任务就绪")
                while not after["ready"].is_set():
                    clock.remaining()
                    if after["cancel"].is_set():
                        raise TaskCancelled("前序任务在开始前停止，当前任务未启动")
                    if after["finished"].is_set():
                        raise ControlError("前序任务未进入后台阶段，当前任务未启动，可单独运行")
                    clock.sleep(0.5)
                # 前序任务可能需要等待结算。联动等待不消耗当前任务的运行时间。
                report["evidence"]["wait_sec"] = round(time.monotonic() - began, 3)
                clock.end = time.monotonic() + task.timeout
                log("后台任务已就绪，开始前台流程")
            if delay:
                log(f"{delay} 秒后检查目标")
                clock.sleep(delay)
            if not assistant:
                frame = device.screenshot()
                report["size"] = list(frame.size)
                log(f"已确认画面 {frame.width} × {frame.height}")
                ctx = Context(device, folder, frame)
            clock.remaining()
            result = task.update(ctx) if update_only else task.action(ctx)
            clock.remaining()
            if not isinstance(result, str) or not result.strip():
                raise ControlError("任务没有返回完成说明")
            report.update(status="done", reason=result)
    except TaskCancelled as exc:
        report.update(status="cancelled", reason=str(exc) or "用户中断")
    except KeyboardInterrupt:
        report.update(status="cancelled", reason="用户中断")
    except TimeoutError as exc:
        report.update(status="timeout", reason=str(exc))
    except Exception as exc:
        report.update(status="failed", reason=f"{type(exc).__name__}: {exc}")
    finally:
        report.update(finished_at=datetime.now().isoformat(timespec="seconds"),
                      elapsed_sec=round(time.monotonic() - began, 3))
        (folder / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        log(f"{report['status']} | {report['reason']}")
    return {"done": 0, "cancelled": 130, "timeout": 124}.get(report["status"], 1)
