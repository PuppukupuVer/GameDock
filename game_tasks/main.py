"""入口只负责选择目标和任务。没有命令时打印帮助。"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

from controllers import ControlError, Deadline, controller
from controllers.adb import devices
from controllers.windows import native
from input_policy import target_with_input
from runtime import AssistantTask, Context, Task, execute
from tasks import TASKS

LOCAL = Path(os.environ["GAMEDOCK_DATA_DIR"]).expanduser() / "targets.local.json" if os.environ.get(
    "GAMEDOCK_DATA_DIR") else Path(__file__).resolve().with_name("targets.local.json")


def load_target(path: Path, name: str) -> dict:
    if not path.is_file():
        raise ValueError(f"找不到 {path}，请复制 targets.example.json 并填写本机目标")
    targets = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(targets, dict) or name not in targets:
        raise ValueError(f"目标配置中找不到 {name!r}")
    return targets[name]


def load_optional_target(path: Path, name: str) -> dict:
    """外部助手没有目标配置时仍按 front 运行，存在时读取其 input 设置。"""
    if not path.is_file():
        return {}
    targets = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(targets, dict):
        raise ValueError("目标配置应为 JSON 对象")
    config = targets.get(name, {})
    if not isinstance(config, dict):
        raise ValueError("目标配置应为 JSON 对象")
    return config


def load_input_config(path: Path, key: str, target: str, default="front") -> dict:
    """读取整份本机配置并按目标解析，兼容旧的按目标名 input。"""
    if not path.is_file():
        return target_with_input({}, key, target, default)
    targets = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(targets, dict):
        raise ValueError("目标配置应为 JSON 对象")
    return target_with_input(targets, key, target, default)


def parser():
    cli = argparse.ArgumentParser(description="本机任务控制器", allow_abbrev=False)
    commands = cli.add_subparsers(dest="command")
    commands.add_parser("list", help="列出已注册的任务")
    windows = commands.add_parser("windows", help="列出 Windows 窗口标题和进程号")
    windows.add_argument("--filter", default="", help="按标题片段筛选")
    adb = commands.add_parser("devices", help="列出已连接的 ADB 设备")
    adb.add_argument("--adb", default="adb", help="adb 可执行文件路径")
    check = commands.add_parser("check", help="检查目标画面，不发送按键或点击", allow_abbrev=False)
    check.add_argument("target", help="目标配置名")
    check.add_argument("--save", action="store_true", help="将截图保存到本轮目录")
    run = commands.add_parser("run", help="校验任务配置，添加 --execute 才执行", allow_abbrev=False)
    run.add_argument("name", help="任务名")
    run.add_argument("--execute", action="store_true", help="允许执行任务和发送输入")
    run.add_argument("--update-only", action="store_true", help="仅更新带独立更新入口的助手，不执行日常，需加 --execute")
    for cmd in (check, run):
        cmd.add_argument("--config", type=Path, default=LOCAL, help="本机目标 JSON 文件")
        cmd.add_argument("--focus", action="store_true", help="首次连接时尝试激活 Windows 窗口")
        cmd.add_argument("--delay", type=float, default=0, help="开始前等待秒数，计入超时")
    return cli


def main(argv=None):
    cli = parser()
    args = cli.parse_args(argv)
    try:
        if args.command in ("run", "check") and (not math.isfinite(args.delay) or args.delay < 0):
            raise ValueError("--delay 必须是非负秒数")
        if args.command == "list":
            if not TASKS:
                print("尚未注册任务。可在 tasks 目录显式注册通用任务，或用 check 检查目标。")
            for name, task in TASKS.items():
                print(f"{name}  {getattr(task, 'title', '')}  {task.target}  {task.timeout}s")
        elif args.command == "windows":
            for _, title, pid in native().windows():
                if args.filter.casefold() in title.casefold():
                    print(f"{pid:>7}  {title}")
        elif args.command == "devices":
            print(devices(args.adb))
        elif args.command == "check":
            def inspect(ctx: Context):
                if args.save:
                    ctx.save(ctx.initial_frame)
                return "目标截图检查通过"

            task = Task(args.target, inspect, timeout=45)
            return execute("check", task, load_target(args.config, args.target),
                           focus=args.focus, delay=args.delay)
        elif args.command == "run":
            if args.name not in TASKS:
                raise ValueError("未知任务，请用 list 查看已注册的任务")
            task = TASKS[args.name]
            if args.update_only and not (args.execute and isinstance(task, AssistantTask) and task.update):
                raise ValueError("该任务没有独立更新入口，未启动任务")
            if isinstance(task, AssistantTask):
                if args.focus:
                    raise ValueError("外部助手自行管理焦点，不支持 --focus")
                config = load_input_config(args.config, args.name, task.target, task.input)
                return execute(args.name, task, config, preflight=not args.execute, delay=args.delay,
                               update_only=args.update_only)
            config = load_target(args.config, task.target)
            if not args.execute:
                controller(config, clock=Deadline(task.timeout), focus=args.focus)
                print(f"配置校验通过，{args.name} → {task.target}，未连接目标。执行需加 --execute")
                return 0
            return execute(args.name, task, config, focus=args.focus, delay=args.delay)
        else:
            cli.print_help()
        return 0
    except (OSError, ValueError, ControlError, TimeoutError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
