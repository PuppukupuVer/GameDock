"""自选本机程序库。文件选择只通过桌面宿主的私有管道传入。"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from catalog import Game

ID = re.compile(r"user-[a-f0-9]{16}")


def game_id(path):
    canonical = os.path.normcase(str(path))
    return "user-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def check_path(path):
    if (not path.is_absolute() or path.suffix.lower() != ".exe"
            or str(path).startswith(("\\\\", "//")) or ".." in path.parts):
        raise ValueError("请在本机选择程序启动器的 EXE 文件")


def check_title(title):
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 36 or not title.isprintable():
        raise ValueError("程序名称应为 1 至 36 个可见字符")
    return title.strip()


def load(root):
    file = Path(root) / "library.json"
    if not file.is_file():
        return {}
    data = json.loads(file.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("程序库数据格式错误")
    games = {}
    for key, item in data.items():
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise ValueError("程序库路径格式错误")
        path = Path(item["path"])
        check_path(path)
        if game_id(path) != key:
            raise ValueError("程序库编号不匹配")
        games[key] = Game(check_title(item.get("title")), path, "本机程序")
    return games


def change(root, command):
    """不通过 HTTP 暴露添加路径的能力。移除仅取消关联，保留文件和打卡记录。"""
    root = Path(root)
    games = load(root)
    if command["op"] == "add":
        path = Path(command["path"])
        check_path(path)
        if not path.is_file():
            raise ValueError("所选文件不存在")
        title = check_title(command["title"])
        key = game_id(path)
        if key in games or any(g.launcher == path for g in games.values()):
            raise ValueError("启动器已在程序库中")
        if title in {g.title for g in games.values()}:
            raise ValueError("已有同名程序，请换一个名称")
        games[key] = Game(title, path, "本机程序")
        result = "已加入程序库"
    elif command["op"] == "forget":
        key = command["key"]
        if not ID.fullmatch(key) or key not in games:
            raise ValueError("只能移除自己添加的程序")
        games.pop(key)
        result = "已从程序库移除，保留程序和历史记录"
    else:
        raise ValueError("未知程序库操作")
    data = {k: {"path": str(g.launcher), "title": g.title} for k, g in games.items()}
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / "library.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(root / "library.json")
    return result
