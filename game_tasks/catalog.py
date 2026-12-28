"""通用程序目录：只管理本机自选程序、启动选项和打卡记录。"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path

from controllers import ControlError
from runtime import AssistantTask

RESET_HOUR = 4
DEMO_TASKS = frozenset()
GAMES = {}
LAUNCH_ONLY = {}


@dataclass(frozen=True)
class Game:
    title: str
    launcher: Path
    detail: str = ""
    helpers: tuple = ()


def launcher_for(key):
    game = LAUNCH_ONLY.get(key) or GAMES[key]
    return game.launcher


def choices(key, custom=None):
    game = custom or LAUNCH_ONLY.get(key) or GAMES[key]
    result = {"clean": ("仅启动程序", (game.launcher,))}
    if game.helpers:
        _, title, path = game.helpers[0]
        result["both"] = ("游戏 + " + title, (game.launcher, path))
        result["helper"] = ("仅打开 " + title, (path,))
    return result


def required(key, paths):
    return paths


def launch_options(key, custom=None):
    options = []
    for mode, (label, paths) in choices(key, custom).items():
        missing = [path.name for path in required(key, paths) if not path.is_file()]
        options.append(dict(id=mode, label=label, paths=[str(path) for path in paths],
                            missing=missing))
    return options


def game_day(moment):
    return (moment - timedelta(hours=RESET_HOUR)).date().isoformat()


def read_marks(root):
    path = Path(root) / "checklist.json"
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or not all(isinstance(v, dict) for v in data.values()):
        raise ValueError("日常打卡记录格式错误")
    return data


def mark(root, key, day, done, now=None, *, extra=None):
    root = Path(root)
    now = now or datetime.now()
    if (key not in GAMES and key not in (extra or {})) or type(done) is not bool:
        raise ValueError("请指定看板中的程序和完成状态")
    if day != game_day(now):
        raise ValueError("游戏日已切换，请刷新后再打卡")
    data = read_marks(root)
    rows = data.setdefault(day, {})
    if done:
        rows.setdefault(key, now.isoformat(timespec="seconds"))
    else:
        rows.pop(key, None)
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / "checklist.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(root / "checklist.json")
    return {"game": key, "day": day, "done": done}


def board(root, records, now=None, *, extra=None, external=None, profile_options=None):
    root = Path(root)
    now = now or datetime.now()
    day = game_day(now)
    extra = extra or {}
    manual = {**GAMES, **extra}
    history = read_marks(root)
    marks = history.get(day, {})
    week = {game_day(now - timedelta(days=i)): set() for i in reversed(range(7))}
    external = external or {}
    for date, values in external.items():
        if date in week:
            week[date].update(k for k, summary in values.items()
                              if k in LAUNCH_ONLY and summary.get("ok"))
    for record in records:
        if (record.get("update_only") or record.get("preflight")
                or record.get("task") in DEMO_TASKS):
            continue
        try:
            moment = datetime.fromisoformat(record["started_at"])
        except (KeyError, TypeError, ValueError):
            continue
        date = game_day(moment)
        if (date in week and record.get("task") in LAUNCH_ONLY
                and record.get("status") == "done"):
            week[date].add(record["task"])
    for date in week:
        week[date].update(k for k, when in history.get(date, {}).items()
                          if when and k in manual)
    games = []
    profile_options = profile_options or {}
    for key, game in manual.items():
        options = profile_options.get(key)
        if options is None:
            options = launch_options(key, extra.get(key))
        games.append(dict(id=key, title=game.title, detail=game.detail, options=options,
                          custom=key in extra, profile=key in profile_options,
                          pending=bool(game.helpers), marked=marks.get(key)))
    automatic = sorted(week[day] & set(LAUNCH_ONLY))
    return dict(day=day, reset=RESET_HOUR, games=games, automatic=automatic,
                week=[{"day": d, "done": sorted(keys), "assistants": external.get(d, {})}
                      for d, keys in week.items()])


def open_program(path, *args, cwd=None):
    """启动选定的本机 GUI 程序，不代填任何安全提示。"""
    path = Path(path)
    working = Path(cwd) if cwd is not None else path.parent
    try:
        subprocess.Popen([str(path), *args], cwd=working, shell=False)
    except OSError as exc:
        if os.name != "nt" or getattr(exc, "winerror", None) != 740:
            raise
        os.startfile(str(path), "open", subprocess.list2cmdline(args), str(working))


def launch_game(key, mode, ctx, *, custom=None):
    title = (custom or LAUNCH_ONLY.get(key) or GAMES[key]).title
    label, paths = choices(key, custom)[mode]
    ctx.evidence.update(launch_only=True, game=key, choice=mode,
                        programs=[p.name for p in paths])
    for path in required(key, paths):
        if not path.is_file():
            raise ControlError(f"找不到 {path}")
    for path in paths:
        ctx.clock.remaining()
        open_program(path)
        ctx.log(f"已请求打开 {path.name}")
    return f"{title} · {label}，启动指令已发送，请自行确认日常完成状态"


def launch_task(key, mode, *, extra=None):
    custom = (extra or {}).get(key)
    game = custom or LAUNCH_ONLY.get(key) or GAMES.get(key)
    if not game or mode not in choices(key, custom):
        raise ValueError("未知程序或启动选项")
    return AssistantTask(f"{game.title} · 启动", "Windows", False, game.detail,
                         partial(launch_game, key, mode, custom=custom), 45)
