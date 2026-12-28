#!/usr/bin/env python3
"""只读检查 GameDock profiles.json；不导入 GameDock 模块，不写文件，不启动程序。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

MAX_FILE_BYTES = 512 * 1024
PROFILE_ID = re.compile(r"user-[a-f0-9]{16}")
SCRIPT_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,15}")


def default_root() -> Path:
    configured = os.environ.get("GAMEDOCK_RUN_DIR")
    if configured:
        return Path(configured)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "GameDock" / "data" / "game_tasks" / "run"
    return Path.home() / "AppData" / "Local" / "GameDock" / "data" / "game_tasks" / "run"


def normalized_path(value: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(value)))


def task_id(profile_id: str, script_id: str) -> str:
    return f"p-{profile_id[5:13]}-{script_id}"


def automatic_profile_id(launcher: str) -> str:
    canonical = os.path.normcase(str(Path(launcher)))
    return "user-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def is_local_absolute(value: Any) -> bool:
    if not isinstance(value, str) or not value or "\x00" in value:
        return False
    if value.startswith(("\\\\", "//")) or ".." in re.split(r"[\\/]+", value):
        return False
    path = Path(value)
    return bool(path.drive) and path.is_absolute() and not path.drive.startswith("\\\\")


def path_row(role: str, raw: Any, expected: str = "any") -> dict[str, Any]:
    row: dict[str, Any] = {
        "role": role,
        "path": raw if isinstance(raw, str) else None,
        "exists": False,
        "status": "invalid",
    }
    if not is_local_absolute(raw):
        row["status"] = "invalid_path"
        return row
    path = Path(raw)
    row["exists"] = path.is_dir() if expected == "dir" else path.is_file()
    if row["exists"]:
        row["status"] = "ok"
    elif path.exists():
        row["status"] = "wrong_type"
    else:
        row["status"] = "missing"
    return row


def script_paths(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, dict):
        return []
    rows: list[dict[str, Any]] = []
    rows.append(path_row("exe", raw.get("exe")))
    if "working_dir" in raw:
        rows.append(path_row("working_dir", raw.get("working_dir"), "dir"))
    update = raw.get("update")
    if isinstance(update, dict):
        rows.append(path_row("update.exe", update.get("exe")))
        if "working_dir" in update:
            rows.append(path_row("update.working_dir", update.get("working_dir"), "dir"))
    cleanup = raw.get("cleanup")
    if isinstance(cleanup, dict):
        roots = cleanup.get("roots", [])
        if isinstance(roots, list):
            for index, root in enumerate(roots):
                rows.append(path_row(f"cleanup.roots[{index}]", root, "dir"))
        files = cleanup.get("files", [])
        if isinstance(files, list):
            for index, item in enumerate(files):
                rows.append(path_row(f"cleanup.files[{index}]", item))
        patterns = cleanup.get("patterns", [])
        if isinstance(patterns, list):
            for index, item in enumerate(patterns):
                raw_dir = item.get("dir") if isinstance(item, dict) else None
                rows.append(path_row(f"cleanup.patterns[{index}].dir", raw_dir, "dir"))
    return rows


def inspect_profile(raw: Any, index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {
            "index": index,
            "id": None,
            "title": None,
            "id_generated": False,
            "errors": ["profile 不是 JSON 对象"],
            "missing": [],
            "scripts": [],
        }

    errors: list[str] = []
    notes: list[str] = []
    rows: list[dict[str, Any]] = []
    scripts: list[dict[str, Any]] = []
    game = raw.get("game")
    launcher_raw = None
    has_id = "id" in raw
    profile_id = raw.get("id")
    id_generated = False
    if has_id and (not isinstance(profile_id, str) or not PROFILE_ID.fullmatch(profile_id)):
        errors.append("id 不符合 user-<16位小写十六进制>")
        profile_id = None
    if not isinstance(game, dict):
        errors.append("缺少 game 对象")
    else:
        launcher_raw = game.get("launcher")
        rows.append(path_row("launcher", launcher_raw))
        if "working_dir" in game:
            rows.append(path_row("game.working_dir", game.get("working_dir"), "dir"))
        if isinstance(launcher_raw, str) and launcher_raw:
            expected_id = automatic_profile_id(launcher_raw)
            if not has_id:
                profile_id = expected_id
                id_generated = True
                notes.append(f"id 未提供；按 launcher 自动推算为 {expected_id}")
            elif isinstance(profile_id, str) and profile_id != expected_id:
                errors.append(f"id 与 launcher 不匹配；按 launcher 计算为 {expected_id}")

    scripts_raw = raw.get("scripts", [])
    if not isinstance(scripts_raw, list):
        errors.append("scripts 不是列表")
        scripts_raw = []
    for script_index, script in enumerate(scripts_raw):
        if not isinstance(script, dict):
            scripts.append({
                "index": script_index,
                "script_id": None,
                "task_id": None,
                "paths": [],
                "errors": ["script 不是 JSON 对象"],
            })
            continue
        script_id = script.get("id")
        valid_id = isinstance(script_id, str) and SCRIPT_ID.fullmatch(script_id)
        script_errors = []
        if not valid_id:
            script_errors.append("script id 缺失或格式不符合 [a-z0-9][a-z0-9_-]{0,15}")
        tid = task_id(profile_id, script_id) if profile_id and valid_id else None
        paths = script_paths(script)
        scripts.append({
            "index": script_index,
            "script_id": script_id,
            "task_id": tid,
            "title": script.get("title"),
            "paths": paths,
            "errors": script_errors,
        })
        rows.extend(paths)

    missing = [row for row in rows if row["status"] in ("missing", "wrong_type", "invalid_path")]
    return {
        "index": index,
        "id": profile_id,
        "id_generated": id_generated,
        "title": raw.get("title"),
        "launcher": launcher_raw,
        "paths": rows,
        "missing": missing,
        "scripts": scripts,
        "errors": errors,
        "notes": notes,
    }


def inspect_root(root: Path) -> dict[str, Any]:
    file = root / "profiles.json"
    result: dict[str, Any] = {
        "root": str(root),
        "file": str(file),
        "exists": file.exists(),
        "profiles": [],
        "warnings": [],
        "errors": [],
    }
    if not file.exists():
        result["status"] = "no_profiles"
        return result
    if not file.is_file():
        result["status"] = "invalid"
        result["errors"].append("profiles.json 不是普通文件")
        return result
    try:
        if file.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("profiles.json 超过 512 KiB")
        data = json.loads(file.read_bytes().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        result["status"] = "invalid"
        result["errors"].append(f"无法解析 profiles.json：{exc}")
        return result
    if not isinstance(data, dict):
        result["status"] = "invalid"
        result["errors"].append("顶层应为 JSON 对象")
        return result
    result["schema"] = data.get("schema")
    if type(data.get("schema")) is not int or data.get("schema") != 1:
        result["errors"].append("schema 不是整数 1；GameDock 将拒绝该文件")
    profiles_raw = data.get("profiles")
    if not isinstance(profiles_raw, list):
        result["status"] = "invalid"
        result["errors"].append("profiles 不是列表")
        return result
    if len(profiles_raw) > 64:
        result["errors"].append("profiles 超过 64 个")
    seen_ids: set[str] = set()
    seen_titles: set[Any] = set()
    seen_tasks: set[str] = set()
    for index, raw in enumerate(profiles_raw):
        profile = inspect_profile(raw, index)
        if isinstance(profile["id"], str):
            if profile["id"] in seen_ids:
                profile["errors"].append(f"profile id 重复：{profile['id']}")
            seen_ids.add(profile["id"])
        if isinstance(profile["title"], str):
            if profile["title"] in seen_titles:
                profile["errors"].append(f"profile 标题重复：{profile['title']}")
            seen_titles.add(profile["title"])
        for script in profile["scripts"]:
            tid = script.get("task_id")
            if tid:
                if tid in seen_tasks:
                    script["errors"].append(f"task id 冲突：{tid}")
                seen_tasks.add(tid)
        result["profiles"].append(profile)
    result["count"] = len(result["profiles"])
    invalid = bool(result["errors"]) or any(
        profile["errors"] or any(script["errors"] for script in profile["scripts"])
        for profile in result["profiles"]
    )
    result["status"] = "invalid" if invalid else "ok"
    return result


def text_output(report: dict[str, Any]) -> str:
    lines = [f"数据目录：{report['root']}"]
    if report["status"] == "no_profiles":
        lines.append("no profiles（未找到 profiles.json；这不是语法校验通过）")
        return "\n".join(lines)
    for error in report["errors"]:
        lines.append(f"错误：{error}")
    if "schema" in report:
        lines.append(f"schema：{report['schema']!r}")
    for profile in report["profiles"]:
        profile_id = profile.get("id") or "<未知>"
        title = profile.get("title") or "<无标题>"
        suffix = "（自动推算）" if profile.get("id_generated") else ""
        lines.append(f"配置：{profile_id}{suffix} | {title}")
        for note in profile.get("notes", []):
            lines.append(f"  [提示] {note}")
        for error in profile.get("errors", []):
            lines.append(f"  [注意] {error}")
        for row in profile.get("paths", []):
            mark = "存在" if row["exists"] else "缺失"
            if row["status"] == "invalid_path":
                mark = "路径格式无效"
            elif row["status"] == "wrong_type":
                mark = "类型不符"
            lines.append(f"  [{row['role']}] {row['path']} -> {mark}")
        for script in profile.get("scripts", []):
            tid = script.get("task_id") or "<无法生成>"
            script_id = script.get("script_id") or "<未知>"
            script_title = script.get("title") or "<无标题>"
            lines.append(f"  脚本：{script_id} | task id：{tid} | {script_title}")
            for error in script.get("errors", []):
                lines.append(f"    [注意] {error}")
            for row in script.get("paths", []):
                mark = "存在" if row["exists"] else "缺失"
                if row["status"] == "invalid_path":
                    mark = "路径格式无效"
                elif row["status"] == "wrong_type":
                    mark = "类型不符"
                lines.append(f"    [{row['role']}] {row['path']} -> {mark}")
        if not profile.get("missing"):
            lines.append("  潜在路径缺失：无")
        else:
            lines.append(f"  潜在路径缺失：{len(profile['missing'])} 项")
    lines.append(f"只读检查结束：{report.get('count', 0)} 个配置；状态 {report['status']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, OSError, ValueError):
                pass
    parser = argparse.ArgumentParser(description="只读检查 GameDock profiles.json 与潜在路径缺失")
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="run 数据目录（默认 GAMEDOCK_RUN_DIR 或 %%LOCALAPPDATA%%\\GameDock\\data\\game_tasks\\run）",
    )
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)
    root = args.root if args.root is not None else default_root()
    report = inspect_root(root)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(text_output(report))
    return 0 if report["status"] in ("ok", "no_profiles") else 2


if __name__ == "__main__":
    raise SystemExit(main())
