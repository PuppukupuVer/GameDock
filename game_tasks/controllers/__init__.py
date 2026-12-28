"""本地目标配置只允许声明连接信息，不能覆盖运行器的控制参数。"""
from .adb import AdbController
from .base import ControlError, Controller, Deadline
from .windows import WindowsController


def controller(config, *, clock: Deadline, log=print, focus=False) -> Controller:
    if not isinstance(config, dict):
        raise ValueError("目标配置应为 JSON 对象")
    options = dict(config)
    kind = options.pop("type", None)
    if kind == "windows":
        cls, required, allowed = WindowsController, "title", {"title", "pid", "size", "input"}
    elif kind == "adb":
        cls, required, allowed = AdbController, "serial", {"serial", "adb", "package", "size"}
    else:
        raise ValueError("type 必须是 windows 或 adb")
    if required not in options:
        raise ValueError(f"缺少 {required}")
    extra = set(options) - allowed
    if extra:
        raise ValueError(f"未知目标字段 {sorted(extra)}")
    if kind == "windows":
        if "input" in options and options["input"] not in WindowsController.INPUT_MODES:
            raise ValueError("input 必须是 front 或 postmessage")
        options["focus"] = focus
    elif focus:
        raise ValueError("--focus 只适用于 Windows")
    return cls(clock=clock, log=log, **options)
