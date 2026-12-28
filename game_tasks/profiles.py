"""用户可配置的游戏与脚本清单。"""
from __future__ import annotations

import copy
import fnmatch
import glob as globlib
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from functools import partial
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import catalog
import library
from controllers import ControlError
from controllers.base import TaskCancelled
from runtime import AssistantTask

MAX_FILE_BYTES = 512 * 1024
MAX_PROFILES = 64
MAX_SCRIPTS = 16
MAX_RULE_DEPTH = 4
SCRIPT_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,15}")
TASK_ID = re.compile(r"[a-z0-9-]{1,32}")
DEFAULT_DESCRIPTION = "本机游戏"
DEFAULT_RULE = {"type": "exit_code", "codes": [0]}
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass(frozen=True)
class CleanupPattern:
    dir: Path
    glob: str


@dataclass(frozen=True)
class Cleanup:
    roots: tuple[Path, ...] = ()
    files: tuple[Path, ...] = ()
    patterns: tuple[CleanupPattern, ...] = ()


@dataclass(frozen=True)
class UpdateSpec:
    exe: Path
    args: tuple[str, ...] = ()
    working_dir: Path | None = None
    timeout: float = 600
    success_codes: tuple[int, ...] = (0,)


@dataclass(frozen=True)
class Script:
    id: str
    title: str
    exe: Path
    args: tuple[str, ...] = ()
    working_dir: Path | None = None
    timeout: float = 1800
    run_with_game: bool = True
    standalone: bool = True
    background: bool = False
    pre_delay: float = 0
    success: tuple[dict, ...] = (DEFAULT_RULE,)
    update: UpdateSpec | None = None
    cleanup: Cleanup = Cleanup()


@dataclass(frozen=True)
class GameConfig:
    launcher: Path
    args: tuple[str, ...] = ()
    working_dir: Path | None = None


@dataclass(frozen=True)
class Profile:
    id: str
    title: str
    description: str
    game: GameConfig
    scripts: tuple[Script, ...] = ()

    @property
    def launcher(self) -> Path:
        return self.game.launcher

    @property
    def launcher_args(self) -> tuple[str, ...]:
        return self.game.args

    @property
    def working_dir(self) -> Path | None:
        return self.game.working_dir


def _check_keys(value, allowed, where):
    if not isinstance(value, dict):
        raise ValueError(f"{where} 应为 JSON 对象")
    extra = set(value) - set(allowed)
    if extra:
        raise ValueError(f"{where} 含未知字段：{', '.join(sorted(extra))}")


def _check_bool(value, where):
    if type(value) is not bool:
        raise ValueError(f"{where} 必须是布尔值")
    return value


def _check_number(value, low, high, where):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{where} 必须是有限数字")
    if not low <= value <= high:
        raise ValueError(f"{where} 必须在 {low} 至 {high} 之间")
    return value


def _parse_args(value, where):
    if not isinstance(value, list):
        raise ValueError(f"{where} 必须是字符串列表")
    if len(value) > 32:
        raise ValueError(f"{where} 最多 32 项")
    result = []
    for item in value:
        if not isinstance(item, str) or len(item) > 1024 or "\x00" in item:
            raise ValueError(f"{where} 每项必须是不含 NUL、最多 1024 字符的字符串")
        result.append(item)
    return tuple(result)


def _check_absolute_local(value, where, *, exe=False):
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError(f"{where} 必须是本机绝对路径")
    if value.startswith(("\\\\", "//")):
        raise ValueError(f"{where} 不支持 UNC 路径")
    if ".." in re.split(r"[\\/]+", value):
        raise ValueError(f"{where} 不能包含 ..")
    path = Path(value)
    if path.drive.startswith("\\\\") or not path.is_absolute():
        raise ValueError(f"{where} 必须是本机绝对路径")
    if exe:
        if path.suffix.lower() != ".exe":
            raise ValueError(f"{where} 必须是 .exe 文件")
        library.check_path(path)
    return path


def _check_exe(value, where):
    return _check_absolute_local(value, where, exe=True)


def _check_dir(value, where):
    return _check_absolute_local(value, where)


def _check_rule_path(value, where, *, allow_glob=False):
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError(f"{where} 必须是非空路径")
    if value.startswith(("\\\\", "//")):
        raise ValueError(f"{where} 不支持 UNC 路径")
    if ".." in re.split(r"[\\/]+", value):
        raise ValueError(f"{where} 不能包含 ..")
    path = Path(value)
    if path.drive.startswith("\\\\"):
        raise ValueError(f"{where} 不支持 UNC 路径")
    if path.anchor and not path.is_absolute():
        raise ValueError(f"{where} 必须是本机绝对路径或相对路径")
    if path.drive and not path.is_absolute():
        raise ValueError(f"{where} 必须是本机绝对路径或相对路径")
    if not allow_glob and path.name == "":
        raise ValueError(f"{where} 必须指向文件")
    return value


def _normalized_path(value):
    return os.path.normcase(os.path.normpath(os.path.abspath(os.fspath(value))))


def _check_cleanup_dir(value, where):
    path = _check_dir(value, where)
    drive, tail = os.path.splitdrive(str(path))
    if path == path.parent or tail in ("", "\\", "/"):
        raise ValueError(f"{where} 不能是盘符根目录")
    normalized = _normalized_path(path)
    dangerous = {
        _normalized_path(r"C:\Windows"),
        _normalized_path(r"C:\Program Files"),
        _normalized_path(r"C:\Program Files (x86)"),
        _normalized_path(r"C:\Users"),
    }
    try:
        dangerous.add(_normalized_path(Path.home()))
    except (OSError, RuntimeError):
        pass
    for name in ("SystemRoot", "windir", "ProgramFiles", "ProgramFiles(x86)", "USERPROFILE"):
        raw = os.environ.get(name)
        if raw:
            dangerous.add(_normalized_path(raw))
    if normalized in dangerous:
        raise ValueError(f"{where} 不能是危险目录根：{path}")
    return path


def _check_regex(value, where):
    if not isinstance(value, str):
        raise ValueError(f"{where} 必须是字符串")
    try:
        re.compile(value)
    except re.error as exc:
        raise ValueError(f"{where} 不是合法正则表达式：{exc}") from exc
    return value


def _check_contains(value, where):
    if not isinstance(value, str) or not value:
        raise ValueError(f"{where} 必须是非空字符串")
    return value


def _check_int_list(value, where, *, maximum, nonempty=True):
    if not isinstance(value, list):
        raise ValueError(f"{where} 必须是整数列表")
    if nonempty and not value:
        raise ValueError(f"{where} 不能为空")
    if len(value) > maximum:
        raise ValueError(f"{where} 最多 {maximum} 项")
    for item in value:
        if type(item) is not int:
            raise ValueError(f"{where} 只能包含整数")
    return tuple(value)


def _check_json_value(value, where, depth=0):
    if depth > 100:
        raise ValueError(f"{where} 嵌套过深")
    if value is None or type(value) in (str, int, bool):
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError(f"{where} 不能包含非有限数字")
        return value
    if isinstance(value, list):
        for item in value:
            _check_json_value(item, where, depth + 1)
        return value
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(f"{where} 的对象键必须是字符串")
            _check_json_value(item, where, depth + 1)
        return value
    raise ValueError(f"{where} 必须是 JSON 值")


def _check_pointer(value, where):
    if not isinstance(value, str):
        raise ValueError(f"{where} 必须是 JSON Pointer 字符串")
    if value == "":
        return value
    if not value.startswith("/"):
        raise ValueError(f"{where} 必须以 / 开头或为空字符串")
    for token in value[1:].split("/"):
        index = 0
        while index < len(token):
            if token[index] == "~":
                if index + 1 >= len(token) or token[index + 1] not in "01":
                    raise ValueError(f"{where} 不是合法的 JSON Pointer")
                index += 2
            else:
                index += 1
    return value


_RULE_KEYS = {
    "exit_code": {"type", "codes"},
    "output": {"type", "contains", "regex"},
    "file": {"type", "path", "exists", "contains", "regex", "since_start"},
    "json": {"type", "path", "pointer", "exists", "equals", "in", "regex"},
    "log": {"type", "path", "since_start", "contains", "regex"},
    "all": {"type", "rules"},
    "any": {"type", "rules"},
}


def _validate_rule(rule, depth, where):
    if depth > MAX_RULE_DEPTH:
        raise ValueError(f"{where} 规则嵌套超过 {MAX_RULE_DEPTH} 层")
    if not isinstance(rule, dict):
        raise ValueError(f"{where} 必须是规则对象")
    kind = rule.get("type")
    if not isinstance(kind, str) or kind not in _RULE_KEYS:
        raise ValueError(f"{where} 未知规则类型：{kind!r}")
    _check_keys(rule, _RULE_KEYS[kind], where)
    if kind == "exit_code":
        if "codes" in rule:
            _check_int_list(rule["codes"], f"{where}.codes", maximum=32)
    elif kind == "output":
        if "contains" not in rule and "regex" not in rule:
            raise ValueError(f"{where} 至少需要 contains 或 regex")
        if "contains" in rule:
            _check_contains(rule["contains"], f"{where}.contains")
        if "regex" in rule:
            _check_regex(rule["regex"], f"{where}.regex")
    elif kind == "file":
        if "path" not in rule:
            raise ValueError(f"{where}.path 必填")
        _check_rule_path(rule["path"], f"{where}.path")
        if "exists" in rule:
            _check_bool(rule["exists"], f"{where}.exists")
        if "since_start" in rule:
            _check_bool(rule["since_start"], f"{where}.since_start")
        if "contains" in rule:
            _check_contains(rule["contains"], f"{where}.contains")
        if "regex" in rule:
            _check_regex(rule["regex"], f"{where}.regex")
        if rule.get("exists", True) and "contains" not in rule and "regex" not in rule:
            raise ValueError(f"{where} 至少需要 contains 或 regex")
    elif kind == "json":
        if "path" not in rule:
            raise ValueError(f"{where}.path 必填")
        _check_rule_path(rule["path"], f"{where}.path")
        if "pointer" not in rule:
            raise ValueError(f"{where}.pointer 必填")
        _check_pointer(rule["pointer"], f"{where}.pointer")
        if "exists" in rule:
            _check_bool(rule["exists"], f"{where}.exists")
        if "equals" in rule:
            _check_json_value(rule["equals"], f"{where}.equals")
        if "in" in rule:
            if not isinstance(rule["in"], list) or not rule["in"]:
                raise ValueError(f"{where}.in 必须是非空数组")
            _check_json_value(rule["in"], f"{where}.in")
        if "regex" in rule:
            _check_regex(rule["regex"], f"{where}.regex")
    elif kind == "log":
        if "path" not in rule:
            raise ValueError(f"{where}.path 必填")
        _check_rule_path(rule["path"], f"{where}.path", allow_glob=True)
        if "since_start" in rule:
            _check_bool(rule["since_start"], f"{where}.since_start")
        if "contains" not in rule and "regex" not in rule:
            raise ValueError(f"{where} 至少需要 contains 或 regex")
        if "contains" in rule:
            _check_contains(rule["contains"], f"{where}.contains")
        if "regex" in rule:
            _check_regex(rule["regex"], f"{where}.regex")
    else:
        if "rules" not in rule or not isinstance(rule["rules"], list) or not rule["rules"]:
            raise ValueError(f"{where}.rules 必须是非空规则列表")
        for index, child in enumerate(rule["rules"]):
            _validate_rule(child, depth + 1, f"{where}.rules[{index}]")
    return rule


def _parse_bool(raw, key, default, where):
    if key not in raw:
        return default
    return _check_bool(raw[key], f"{where}.{key}")


def _parse_update(raw, where):
    _check_keys(raw, {"exe", "args", "working_dir", "timeout", "success_codes"}, where)
    if "exe" not in raw:
        raise ValueError(f"{where}.exe 必填")
    exe = _check_exe(raw["exe"], f"{where}.exe")
    args = _parse_args(raw["args"], f"{where}.args") if "args" in raw else ()
    working_dir = _check_dir(raw["working_dir"], f"{where}.working_dir") if "working_dir" in raw else None
    timeout = (_check_number(raw["timeout"], 1, 86400, f"{where}.timeout")
               if "timeout" in raw else 600)
    codes = (_check_int_list(raw["success_codes"], f"{where}.success_codes", maximum=32)
             if "success_codes" in raw else (0,))
    return UpdateSpec(exe, args, working_dir, timeout, codes)


def _parse_cleanup(raw, where):
    _check_keys(raw, {"roots", "files", "patterns"}, where)
    roots_raw = raw.get("roots", [])
    files_raw = raw.get("files", [])
    patterns_raw = raw.get("patterns", [])
    for name, value in (("roots", roots_raw), ("files", files_raw), ("patterns", patterns_raw)):
        if not isinstance(value, list):
            raise ValueError(f"{where}.{name} 必须是列表")
        if len(value) > 32:
            raise ValueError(f"{where}.{name} 最多 32 项")
    roots = tuple(_check_cleanup_dir(item, f"{where}.roots[{index}]")
                  for index, item in enumerate(roots_raw))
    files = tuple(_check_exe(item, f"{where}.files[{index}]")
                  for index, item in enumerate(files_raw))
    patterns = []
    for index, item in enumerate(patterns_raw):
        item_where = f"{where}.patterns[{index}]"
        _check_keys(item, {"dir", "glob"}, item_where)
        if "dir" not in item or "glob" not in item:
            raise ValueError(f"{item_where} 必须包含 dir 和 glob")
        directory = _check_cleanup_dir(item["dir"], f"{item_where}.dir")
        glob_value = item["glob"]
        if (not isinstance(glob_value, str) or not 1 <= len(glob_value) <= 64
                or "/" in glob_value or "\\" in glob_value or "\x00" in glob_value):
            raise ValueError(f"{item_where}.glob 必须是 1 至 64 字符且不含路径分隔符")
        patterns.append(CleanupPattern(directory, glob_value))
    return Cleanup(roots, files, tuple(patterns))


def _parse_script(raw, where):
    _check_keys(raw, {
        "id", "title", "exe", "args", "working_dir", "timeout", "run_with_game",
        "standalone", "background", "pre_delay", "success", "update", "cleanup",
    }, where)
    if "id" not in raw or not isinstance(raw["id"], str) or not SCRIPT_ID.fullmatch(raw["id"]):
        raise ValueError(f"{where}.id 必须匹配 [a-z0-9][a-z0-9_-]{{0,15}}")
    script_id = raw["id"]
    title = library.check_title(raw.get("title"))
    if "exe" not in raw:
        raise ValueError(f"{where}.exe 必填")
    exe = _check_exe(raw["exe"], f"{where}.exe")
    args = _parse_args(raw["args"], f"{where}.args") if "args" in raw else ()
    working_dir = _check_dir(raw["working_dir"], f"{where}.working_dir") if "working_dir" in raw else None
    timeout = (_check_number(raw["timeout"], 1, 86400, f"{where}.timeout")
               if "timeout" in raw else 1800)
    run_with_game = _parse_bool(raw, "run_with_game", True, where)
    standalone = _parse_bool(raw, "standalone", True, where)
    background = _parse_bool(raw, "background", False, where)
    pre_delay = (_check_number(raw["pre_delay"], 0, 60, f"{where}.pre_delay")
                 if "pre_delay" in raw else 0)
    if "success" in raw:
        success_raw = raw["success"]
        if not isinstance(success_raw, list) or not success_raw:
            raise ValueError(f"{where}.success 必须是非空规则列表")
        for index, rule in enumerate(success_raw):
            _validate_rule(rule, 1, f"{where}.success[{index}]")
        success = tuple(copy.deepcopy(rule) for rule in success_raw)
    else:
        success = (copy.deepcopy(DEFAULT_RULE),)
    update = _parse_update(raw["update"], f"{where}.update") if "update" in raw else None
    cleanup = _parse_cleanup(raw["cleanup"], f"{where}.cleanup") if "cleanup" in raw else Cleanup()
    return Script(
        id=script_id, title=title, exe=exe, args=args, working_dir=working_dir,
        timeout=timeout, run_with_game=run_with_game, standalone=standalone,
        background=background, pre_delay=pre_delay, success=success,
        update=update, cleanup=cleanup,
    )


def _parse_profile(raw, where):
    _check_keys(raw, {"id", "title", "description", "game", "scripts"}, where)
    title = library.check_title(raw.get("title"))
    description = raw.get("description", DEFAULT_DESCRIPTION)
    if (not isinstance(description, str) or len(description) > 200
            or not description.isprintable()):
        raise ValueError(f"{where}.description 应为 0 至 200 个可见字符")
    if "game" not in raw:
        raise ValueError(f"{where}.game 必填")
    game_raw = raw["game"]
    _check_keys(game_raw, {"launcher", "args", "working_dir"}, f"{where}.game")
    if "launcher" not in game_raw:
        raise ValueError(f"{where}.game.launcher 必填")
    launcher = _check_exe(game_raw["launcher"], f"{where}.game.launcher")
    launcher_args = (_parse_args(game_raw["args"], f"{where}.game.args")
                     if "args" in game_raw else ())
    game_working_dir = (_check_dir(game_raw["working_dir"], f"{where}.game.working_dir")
                        if "working_dir" in game_raw else None)
    expected_id = library.game_id(launcher)
    if "id" in raw:
        profile_id = raw["id"]
        if not isinstance(profile_id, str) or not library.ID.fullmatch(profile_id):
            raise ValueError(f"{where}.id 格式错误")
        if profile_id != expected_id:
            raise ValueError(f"{where}.id 与启动器不匹配")
    else:
        profile_id = expected_id
    scripts_raw = raw.get("scripts", [])
    if not isinstance(scripts_raw, list):
        raise ValueError(f"{where}.scripts 必须是列表")
    if len(scripts_raw) > MAX_SCRIPTS:
        raise ValueError(f"{where}.scripts 最多 {MAX_SCRIPTS} 项")
    scripts = []
    script_ids = set()
    script_titles = set()
    for index, script_raw in enumerate(scripts_raw):
        script = _parse_script(script_raw, f"{where}.scripts[{index}]")
        if script.id in script_ids:
            raise ValueError(f"{where} 脚本 id 重复：{script.id}")
        if script.title in script_titles:
            raise ValueError(f"{where} 脚本标题重复：{script.title}")
        script_ids.add(script.id)
        script_titles.add(script.title)
        scripts.append(script)
    return Profile(
        id=profile_id, title=title, description=description,
        game=GameConfig(launcher, launcher_args, game_working_dir),
        scripts=tuple(scripts),
    )


def task_id(profile: Profile, script: Script) -> str:
    return f"p-{profile.id[5:13]}-{script.id}"


def _require_file(path, where):
    if not path.is_file():
        raise ValueError(f"{where} 找不到文件：{path}")


def _require_dir(path, where):
    if not path.is_dir():
        raise ValueError(f"{where} 找不到目录：{path}")


def _check_profile_files(profile):
    _require_file(profile.launcher, f"{profile.id}.game.launcher")
    if profile.working_dir is not None:
        _require_dir(profile.working_dir, f"{profile.id}.game.working_dir")
    for script in profile.scripts:
        prefix = f"{profile.id}.{script.id}"
        _require_file(script.exe, f"{prefix}.exe")
        if script.working_dir is not None:
            _require_dir(script.working_dir, f"{prefix}.working_dir")
        if script.update is not None:
            _require_file(script.update.exe, f"{prefix}.update.exe")
            if script.update.working_dir is not None:
                _require_dir(script.update.working_dir, f"{prefix}.update.working_dir")
        for index, root in enumerate(script.cleanup.roots):
            _require_dir(root, f"{prefix}.cleanup.roots[{index}]")
        for index, pattern in enumerate(script.cleanup.patterns):
            _require_dir(pattern.dir, f"{prefix}.cleanup.patterns[{index}].dir")


def parse_document(data, *, check_files=False):
    _check_keys(data, {"schema", "profiles"}, "profiles.json")
    if type(data.get("schema")) is not int or data["schema"] != 1:
        raise ValueError("profiles.json 的 schema 必须是 1")
    profiles_raw = data.get("profiles")
    if not isinstance(profiles_raw, list):
        raise ValueError("profiles.json 的 profiles 必须是列表")
    if len(profiles_raw) > MAX_PROFILES:
        raise ValueError(f"profiles.json 最多 {MAX_PROFILES} 个配置")
    result = {}
    titles = set()
    task_ids = set()
    for index, raw in enumerate(profiles_raw):
        profile = _parse_profile(raw, f"profiles[{index}]")
        if profile.id in result:
            raise ValueError(f"配置 id 重复：{profile.id}")
        if profile.title in titles:
            raise ValueError(f"配置标题重复：{profile.title}")
        for script in profile.scripts:
            tid = task_id(profile, script)
            if tid in task_ids:
                raise ValueError(f"任务 ID 冲突：{tid}")
            task_ids.add(tid)
        titles.add(profile.title)
        result[profile.id] = profile
    if check_files:
        for profile in result.values():
            _check_profile_files(profile)
    return result


def load(root, *, check_files=False):
    root = Path(root)
    file = root / "profiles.json"
    if not file.exists():
        return {}
    if not file.is_file():
        raise ValueError(f"{file} 不是普通文件")
    if file.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("profiles.json 超过 512 KiB")
    try:
        data = json.loads(file.read_bytes().decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"profiles.json 解析失败：{exc}") from exc
    return parse_document(data, check_files=check_files)


def _profile_values(profiles):
    if isinstance(profiles, dict):
        return list(profiles.values())
    if isinstance(profiles, (list, tuple)):
        return list(profiles)
    raise ValueError("profiles 必须是字典或列表")


def to_dict(profile: Profile) -> dict:
    game = {"launcher": str(profile.launcher), "args": list(profile.launcher_args)}
    if profile.working_dir is not None:
        game["working_dir"] = str(profile.working_dir)
    scripts = []
    for script in profile.scripts:
        item = {
            "id": script.id,
            "title": script.title,
            "exe": str(script.exe),
            "args": list(script.args),
            "timeout": script.timeout,
            "run_with_game": script.run_with_game,
            "standalone": script.standalone,
            "background": script.background,
            "pre_delay": script.pre_delay,
            "success": [copy.deepcopy(rule) for rule in script.success],
        }
        if script.working_dir is not None:
            item["working_dir"] = str(script.working_dir)
        if script.update is not None:
            update = {
                "exe": str(script.update.exe),
                "args": list(script.update.args),
                "timeout": script.update.timeout,
                "success_codes": list(script.update.success_codes),
            }
            if script.update.working_dir is not None:
                update["working_dir"] = str(script.update.working_dir)
            item["update"] = update
        item["cleanup"] = {
            "roots": [str(path) for path in script.cleanup.roots],
            "files": [str(path) for path in script.cleanup.files],
            "patterns": [{"dir": str(pattern.dir), "glob": pattern.glob}
                         for pattern in script.cleanup.patterns],
        }
        scripts.append(item)
    return {
        "id": profile.id,
        "title": profile.title,
        "description": profile.description,
        "game": game,
        "scripts": scripts,
    }


def save(root, profiles):
    root = Path(root)
    items = _profile_values(profiles)
    for item in items:
        if not isinstance(item, Profile):
            raise ValueError("save 只接受 Profile 对象")
    document = {"schema": 1, "profiles": [to_dict(profile) for profile in items]}
    parse_document(document)
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / "profiles.tmp"
    tmp.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(root / "profiles.json")


def install(root, new_profiles, *, replace=False):
    root = Path(root)
    existing = load(root)
    incoming = _profile_values(new_profiles)
    seen = set()
    for profile in incoming:
        if not isinstance(profile, Profile):
            raise ValueError("install 只接受 Profile 对象")
        if profile.id in seen:
            raise ValueError(f"待安装配置 id 重复：{profile.id}")
        seen.add(profile.id)
    conflicts = [profile for profile in incoming if profile.id in existing]
    if conflicts and not replace:
        raise ValueError(f"配置已存在 {conflicts[0].id}")
    added = []
    replaced = []
    for profile in incoming:
        if profile.id in existing:
            replaced.append(profile.id)
        else:
            added.append(profile.id)
        existing[profile.id] = profile
    save(root, existing)
    return {"added": added, "replaced": replaced, "count": len(existing)}


def remove(root, profile_id):
    root = Path(root)
    profiles = load(root)
    if profile_id not in profiles:
        raise ValueError(f"配置不存在：{profile_id}")
    title = profiles.pop(profile_id).title
    save(root, profiles)
    return title


def export_profile(root, profile_id):
    profiles = load(root)
    if profile_id not in profiles:
        raise ValueError(f"配置不存在：{profile_id}")
    return to_dict(profiles[profile_id])


def games(profiles):
    return {
        profile.id: catalog.Game(
            profile.title, profile.launcher, profile.description or DEFAULT_DESCRIPTION
        )
        for profile in _profile_values(profiles)
    }


def tasks(profiles):
    result = {}
    for profile in _profile_values(profiles):
        for script in profile.scripts:
            update = partial(run_update, profile, script) if script.update is not None else None
            result[task_id(profile, script)] = AssistantTask(
                title=f"{profile.title} · {script.title}",
                target="Windows",
                background=script.background,
                description=f"自选脚本 · {profile.description or DEFAULT_DESCRIPTION}",
                action=partial(run_script, profile, script),
                timeout=script.timeout,
                update=update,
            )
    return result


def launch_options(profile):
    options = []
    clean_paths = [profile.launcher]
    options.append({
        "id": "clean",
        "label": "仅启动游戏",
        "paths": [str(path) for path in clean_paths],
        "missing": [path.name for path in clean_paths if not path.is_file()],
    })
    for script in profile.scripts:
        if script.run_with_game:
            paths = [profile.launcher, script.exe]
            options.append({
                "id": "both-" + script.id,
                "label": f"游戏 + {script.title}",
                "paths": [str(path) for path in paths],
                "missing": [path.name for path in paths if not path.is_file()],
            })
        if script.standalone:
            paths = [script.exe]
            options.append({
                "id": "script-" + script.id,
                "label": f"仅运行 {script.title}",
                "paths": [str(path) for path in paths],
                "missing": [path.name for path in paths if not path.is_file()],
            })
    return options


def launch_task(profile_id, choice, profile):
    options = {item["id"]: item for item in launch_options(profile)}
    if choice not in options:
        raise ValueError(f"未知启动选项：{choice}")
    option = options[choice]
    if choice == "clean":
        launches = [(profile.launcher, profile.launcher_args, profile.working_dir)]
    elif choice.startswith("both-"):
        script_id = choice[5:]
        script = next((item for item in profile.scripts if item.id == script_id), None)
        if script is None:
            raise ValueError(f"未知启动选项：{choice}")
        launches = [
            (profile.launcher, profile.launcher_args, profile.working_dir),
            (script.exe, script.args, script.working_dir),
        ]
    else:
        script_id = choice[7:]
        script = next((item for item in profile.scripts if item.id == script_id), None)
        if script is None:
            raise ValueError(f"未知启动选项：{choice}")
        launches = [(script.exe, script.args, script.working_dir)]
    missing = [path.name for path, _, _ in launches if not path.is_file()]
    if missing:
        raise ControlError("找不到 " + "、".join(missing))

    def action(ctx):
        ctx.evidence.update(
            launch_only=True, game=profile_id, choice=choice, profile_id=profile_id
        )
        for path, args, cwd in launches:
            ctx.log(f"已请求打开 {path.name}")
            if cwd is None:
                catalog.open_program(path, *args)
            else:
                try:
                    catalog.open_program(path, *args, cwd=cwd)
                except TypeError:
                    catalog.open_program(path, *args)
        return f"{profile.title} · {option['label']}，未执行日常"

    return AssistantTask(
        title=f"{profile.title} · 启动",
        target="Windows",
        background=False,
        description="自选游戏",
        action=action,
        timeout=45,
    )


def _dedupe_paths(paths):
    result = []
    seen = set()
    for path in paths:
        key = _normalized_path(path)
        if key not in seen:
            seen.add(key)
            result.append(path)
    return tuple(result)


def _compiled_patterns(cleanup):
    patterns = []
    seen = set()
    for pattern in cleanup.patterns:
        key = (_normalized_path(pattern.dir), pattern.glob.lower())
        if key in seen:
            continue
        seen.add(key)
        compiled = re.compile(fnmatch.translate(pattern.glob), re.I)
        patterns.append((pattern.dir, compiled))
    return tuple(patterns)


def _find_task(profiles, wanted):
    if not isinstance(wanted, str) or not TASK_ID.fullmatch(wanted):
        return None
    for profile in profiles.values():
        for script in profile.scripts:
            if task_id(profile, script) == wanted:
                return profile, script
    return None


def rules_for(profile, script):
    from lifecycle import ProcessRule

    files = [profile.launcher, script.exe]
    if script.update is not None:
        files.append(script.update.exe)
    files.extend(script.cleanup.files)
    return [ProcessRule(
        roots=tuple(script.cleanup.roots),
        files=_dedupe_paths(files),
        patterns=_compiled_patterns(script.cleanup),
    )]


def task_rules(root, task_id):
    try:
        profiles = load(root)
    except (OSError, ValueError):
        return []
    found = _find_task(profiles, task_id)
    if found is None:
        return []
    profile, script = found
    return rules_for(profile, script)


def game_rules(root, profile_id):
    if isinstance(root, dict):
        profile = root.get(profile_id)
    else:
        try:
            profile = load(root).get(profile_id)
        except (OSError, ValueError):
            return []
    if not isinstance(profile, Profile):
        return []
    from lifecycle import ProcessRule

    files = [profile.launcher]
    roots = []
    patterns = []
    for script in profile.scripts:
        files.append(script.exe)
        if script.update is not None:
            files.append(script.update.exe)
        files.extend(script.cleanup.files)
        roots.extend(script.cleanup.roots)
        patterns.extend(script.cleanup.patterns)
    return [ProcessRule(
        roots=_dedupe_paths(roots),
        files=_dedupe_paths(files),
        patterns=_compiled_patterns(Cleanup(patterns=tuple(patterns))),
    )]


def game_for_task(root, task_id):
    try:
        profiles = load(root)
    except (OSError, ValueError):
        return None
    found = _find_task(profiles, task_id)
    if found is None:
        return None
    profile, _ = found
    return games({profile.id: profile})[profile.id]


def _same_path(left, right):
    return _normalized_path(left) == _normalized_path(right)


def _is_within(path, base):
    left = _normalized_path(path)
    root = _normalized_path(base)
    try:
        return os.path.commonpath((left, root)) == root
    except ValueError:
        return False


def _resolve_file_path(raw, workdir):
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise ValueError("规则路径无效")
    if raw.startswith(("\\\\", "//")):
        raise ValueError("规则路径不支持 UNC")
    if ".." in re.split(r"[\\/]+", raw):
        raise ValueError("规则路径不允许包含 ..")
    path = Path(raw)
    base = Path(workdir).resolve(strict=False)
    if path.is_absolute():
        if path.drive.startswith("\\\\"):
            raise ValueError("规则路径不支持 UNC")
        return path.resolve(strict=False)
    if path.drive or path.anchor:
        raise ValueError("规则路径无效")
    resolved = (base / path).resolve(strict=False)
    if resolved != base and not _is_within(resolved, base):
        raise ValueError("规则路径越出工作目录")
    return resolved


def _resolve_log_pattern(raw, workdir):
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise ValueError("日志路径无效")
    if raw.startswith(("\\\\", "//")):
        raise ValueError("日志路径不支持 UNC")
    if ".." in re.split(r"[\\/]+", raw):
        raise ValueError("日志路径不允许包含 ..")
    path = Path(raw)
    base = Path(workdir).resolve(strict=False)
    if path.is_absolute():
        if path.drive.startswith("\\\\"):
            raise ValueError("日志路径不支持 UNC")
        return path, None
    if path.drive or path.anchor:
        raise ValueError("日志路径无效")
    return base / path, base


def _log_matches(raw, workdir):
    pattern, base = _resolve_log_pattern(raw, workdir)
    matches = []
    for matched in globlib.glob(str(pattern)):
        path = Path(matched)
        if not path.is_file():
            continue
        resolved = path.resolve(strict=False)
        if base is not None and resolved != base and not _is_within(resolved, base):
            continue
        matches.append(resolved)
    unique = {}
    for path in matches:
        unique[_normalized_path(path)] = path
    return sorted(unique.values(), key=lambda item: (item.name.lower(), str(item).lower()))


def _baseline_key(path):
    return _normalized_path(path)


_SIGNATURE_BYTES = 256 * 1024


def _stat_identity(stat_result):
    identity = {}
    for name in ("st_ino", "st_dev", "st_birthtime_ns"):
        value = getattr(stat_result, name, None)
        if value is not None:
            identity[name] = value
    return identity


def _file_signature(path, size):
    """签名只取基线 size 内的前后各 min(size, 256 KiB) 内容。"""
    size = int(size)
    if size <= 0:
        return {"size": 0}
    length = min(size, _SIGNATURE_BYTES)
    with path.open("rb") as stream:
        prefix = stream.read(length)
        stream.seek(max(0, size - length))
        suffix = stream.read(length)
    return {
        "size": size,
        "prefix_sha256": hashlib.sha256(prefix).hexdigest(),
        "suffix_sha256": hashlib.sha256(suffix).hexdigest(),
    }


def _baseline_metadata(path, stat_result=None):
    stat_result = stat_result or path.stat()
    size = int(stat_result.st_size)
    metadata = {"size": size, **_stat_identity(stat_result)}
    try:
        metadata.update(_file_signature(path, size))
    except OSError:
        metadata.update(prefix_sha256=None, suffix_sha256=None)
    return metadata


def _store_baseline(baselines, path, metadata):
    if isinstance(metadata, dict):
        value = dict(metadata)
    else:
        value = {"size": max(0, int(metadata))}
    baselines[_baseline_key(path)] = value
    baselines[str(path)] = value


def _lookup_baseline(baselines, path, workdir):
    if not baselines:
        return None
    target = _normalized_path(path)
    for key, value in baselines.items():
        try:
            candidate = Path(key)
            if not candidate.is_absolute():
                candidate = Path(workdir) / candidate
            if _normalized_path(candidate) == target:
                return value
        except (TypeError, ValueError, OSError):
            continue
    return None


def _get_baseline(baselines, path, workdir):
    value = _lookup_baseline(baselines, path, workdir)
    if value is None:
        return 0
    if isinstance(value, dict):
        try:
            return max(0, int(value.get("size", 0)))
        except (TypeError, ValueError):
            return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _baseline_changed(baseline, path):
    """文件身份、大小或基线内容签名任一变化都表示需要从头读取。"""
    if not isinstance(baseline, dict):
        return False
    try:
        stat_result = path.stat()
    except OSError:
        return True
    size = int(baseline.get("size", 0))
    if int(stat_result.st_size) < size:
        return True
    current_identity = _stat_identity(stat_result)
    for name, current in current_identity.items():
        if name in baseline and baseline[name] != current:
            return True
    if "prefix_sha256" not in baseline and "suffix_sha256" not in baseline:
        return False
    try:
        with path.open("rb") as stream:
            if "prefix_sha256" in baseline and baseline["prefix_sha256"] is not None:
                prefix = stream.read(min(size, _SIGNATURE_BYTES))
                if hashlib.sha256(prefix).hexdigest() != baseline["prefix_sha256"]:
                    return True
            if "suffix_sha256" in baseline and baseline["suffix_sha256"] is not None:
                length = min(size, _SIGNATURE_BYTES)
                stream.seek(max(0, size - length))
                suffix = stream.read(length)
                if hashlib.sha256(suffix).hexdigest() != baseline["suffix_sha256"]:
                    return True
    except OSError:
        return True
    return False


def _baseline_offset(baselines, path, workdir):
    baseline = _lookup_baseline(baselines, path, workdir)
    if baseline is None:
        return 0
    if _baseline_changed(baseline, path):
        return 0
    return _get_baseline(baselines, path, workdir)


def _collect_baselines(rules, workdir):
    baselines = {}

    def collect(rule):
        if not isinstance(rule, dict):
            return
        kind = rule.get("type")
        if kind in ("all", "any"):
            for child in rule.get("rules", []):
                collect(child)
            return
        try:
            if kind == "file" and rule.get("since_start", False):
                path = _resolve_file_path(rule.get("path"), workdir)
                if path.is_file():
                    _store_baseline(baselines, path, _baseline_metadata(path))
                else:
                    _store_baseline(baselines, path, {"size": 0})
            elif kind == "log" and rule.get("since_start", True):
                for path in _log_matches(rule.get("path"), workdir):
                    try:
                        metadata = _baseline_metadata(path)
                    except OSError:
                        metadata = {"size": 0}
                    _store_baseline(baselines, path, metadata)
        except (OSError, ValueError):
            pass

    for rule in rules:
        collect(rule)
    return baselines


def _read_tail(path, offset, max_bytes):
    with path.open("rb") as stream:
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        if offset is None or offset > size:
            start = 0
        else:
            start = max(0, int(offset))
        if max_bytes is not None and size - start > max_bytes:
            start = size - max_bytes
        stream.seek(start)
        return stream.read()


def _decode(data):
    return data.decode("utf-8", "replace")


def _json_equal(left, right):
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, list):
        return len(left) == len(right) and all(_json_equal(a, b) for a, b in zip(left, right))
    if isinstance(left, dict):
        return (left.keys() == right.keys()
                and all(_json_equal(left[key], right[key]) for key in left))
    return left == right


def _json_pointer_value(data, pointer):
    if pointer == "":
        return True, data
    current = data
    for raw_token in pointer[1:].split("/"):
        token = raw_token.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict):
            if token not in current:
                return False, None
            current = current[token]
        elif isinstance(current, list):
            if not re.fullmatch(r"0|[1-9][0-9]*", token):
                return False, None
            index = int(token)
            if index >= len(current):
                return False, None
            current = current[index]
        else:
            return False, None
    return True, current


def _eval_rule(rule, *, exit_code, output, baselines, workdir):
    kind = rule.get("type")
    if kind == "exit_code":
        codes = rule.get("codes", [0])
        ok = exit_code in codes
        return {"type": kind, "ok": ok, "detail": f"退出码 {exit_code}，期望 {codes}"}
    if kind == "output":
        contains = rule.get("contains")
        regex = rule.get("regex")
        failures = []
        if contains is not None and contains not in output:
            failures.append(f"未包含 {contains!r}")
        if regex is not None and re.search(regex, output) is None:
            failures.append(f"未匹配正则 {regex!r}")
        return {
            "type": kind,
            "ok": not failures,
            "detail": "输出满足条件" if not failures else "输出" + "；".join(failures),
        }
    if kind == "file":
        try:
            path = _resolve_file_path(rule.get("path"), workdir)
        except ValueError as exc:
            return {"type": kind, "ok": False, "detail": str(exc)}
        exists = path.is_file()
        expected = rule.get("exists", True)
        if not exists:
            if not expected:
                return {"type": kind, "ok": True, "detail": f"文件不存在（符合预期）：{path}"}
            return {"type": kind, "ok": False, "detail": f"文件不存在：{path}"}
        if not expected:
            return {"type": kind, "ok": False, "detail": f"文件存在（预期不存在）：{path}"}
        try:
            offset = (_baseline_offset(baselines, path, workdir)
                      if rule.get("since_start", False) else None)
            text = _decode(_read_tail(path, offset, None))
        except OSError as exc:
            return {"type": kind, "ok": False, "detail": f"读取文件失败：{exc}"}
        contains = rule.get("contains")
        regex = rule.get("regex")
        failures = []
        if contains is not None and contains not in text:
            failures.append(f"未包含 {contains!r}")
        if regex is not None and re.search(regex, text) is None:
            failures.append(f"未匹配正则 {regex!r}")
        return {
            "type": kind,
            "ok": not failures,
            "detail": "文件内容满足条件" if not failures else "文件内容" + "；".join(failures),
        }
    if kind == "json":
        try:
            path = _resolve_file_path(rule.get("path"), workdir)
        except ValueError as exc:
            return {"type": kind, "ok": False, "detail": str(exc)}
        exists = path.is_file()
        expected = rule.get("exists", True)
        if not exists:
            return {"type": kind, "ok": False, "detail": f"JSON 文件不存在：{path}"}
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return {"type": kind, "ok": False, "detail": f"读取 JSON 失败：{exc}"}
        present, value = _json_pointer_value(data, rule.get("pointer", ""))
        if not present:
            if not expected:
                return {"type": kind, "ok": True, "detail": f"JSON 路径不存在（符合预期）：{rule.get('pointer')}"}
            return {"type": kind, "ok": False, "detail": f"JSON 路径不存在：{rule.get('pointer')}"}
        if not expected:
            return {"type": kind, "ok": False, "detail": f"JSON 路径存在（预期不存在）：{rule.get('pointer')}"}
        failures = []
        if "equals" in rule and not _json_equal(value, rule["equals"]):
            failures.append(f"值不等于 {rule['equals']!r}")
        if "in" in rule and not any(_json_equal(value, item) for item in rule["in"]):
            failures.append(f"值不在 {rule['in']!r} 中")
        if "regex" in rule:
            text = value if isinstance(value, str) else json.dumps(
                value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
            if re.search(rule["regex"], text) is None:
                failures.append(f"值未匹配正则 {rule['regex']!r}")
        return {
            "type": kind,
            "ok": not failures,
            "detail": "JSON 值满足条件" if not failures else "JSON 值" + "；".join(failures),
        }
    if kind == "log":
        try:
            matches = _log_matches(rule.get("path"), workdir)
        except (OSError, ValueError) as exc:
            return {"type": kind, "ok": False, "detail": str(exc)}
        if not matches:
            return {"type": kind, "ok": False, "detail": f"未找到匹配日志：{rule.get('path')}"}
        since_start = rule.get("since_start", True)
        chunks = []
        for path in matches:
            try:
                offset = _baseline_offset(baselines, path, workdir) if since_start else None
                chunks.append(_decode(_read_tail(path, offset, 4 * 1024 * 1024)))
            except OSError:
                continue
        text = "\n".join(chunks)
        contains = rule.get("contains")
        regex = rule.get("regex")
        failures = []
        if contains is not None and contains not in text:
            failures.append(f"未包含 {contains!r}")
        if regex is not None and re.search(regex, text) is None:
            failures.append(f"未匹配正则 {regex!r}")
        return {
            "type": kind,
            "ok": not failures,
            "detail": "日志满足条件" if not failures else "日志" + "；".join(failures),
        }
    if kind in ("all", "any"):
        children = [
            _eval_rule(child, exit_code=exit_code, output=output,
                       baselines=baselines, workdir=workdir)
            for child in rule.get("rules", [])
        ]
        ok = all(item["ok"] for item in children) if kind == "all" else any(
            item["ok"] for item in children
        )
        failed = [item for item in children if not item["ok"]]
        if ok:
            detail = f"{len(children)} 项子规则通过"
        else:
            detail = "；".join(f"{item['type']}: {item['detail']}" for item in failed)
        return {"type": kind, "ok": ok, "detail": detail, "results": children}
    raise ValueError(f"未知规则类型：{kind!r}")


def evaluate_rules(rules, *, exit_code, output, baselines, workdir):
    if isinstance(output, bytes):
        output = output.decode("utf-8", "replace")
    elif output is None:
        output = ""
    return [
        _eval_rule(rule, exit_code=exit_code, output=output,
                   baselines=baselines or {}, workdir=workdir)
        for rule in rules
    ]


def _open_output(ctx, filename):
    folder = getattr(ctx, "folder", None)
    if folder is not None:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / filename
        return path.open("wb"), path
    return tempfile.TemporaryFile(mode="w+b"), None


def _terminate_process_tree(proc):
    if proc is None:
        return
    try:
        if proc.poll() is not None:
            return
    except Exception:
        pass
    pid = getattr(proc, "pid", None)
    if os.name == "nt" and pid is not None:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                creationflags=_CREATE_NO_WINDOW,
            )
        except Exception:
            pass
    try:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=3)
    except Exception:
        try:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=3)
        except Exception:
            pass


def _wait_for_process(proc, ctx, timeout, label):
    started = time.monotonic()
    while proc.poll() is None:
        elapsed = time.monotonic() - started
        if elapsed >= timeout:
            raise TimeoutError(f"{label} 运行超时（{timeout} 秒）")
        left = ctx.clock.remaining()
        delay = min(0.2, max(0.0, float(left) / 4), max(0.0, timeout - elapsed))
        if delay <= 0:
            raise TimeoutError(f"{label} 运行超时（{timeout} 秒）")
        ctx.clock.sleep(delay)
    return proc.returncode


def _validate_success_rules(script):
    for index, rule in enumerate(script.success):
        _validate_rule(rule, 1, f"script.success[{index}]")


def _save_partial_rules(ctx, profile, script, workdir, proc, baselines, log_path):
    """进程被停止或超时时仍保留已完成的条件证据，便于后续核对。"""
    try:
        code = proc.returncode if proc is not None else None
        data = log_path.read_bytes() if log_path is not None and log_path.is_file() else b""
        results = evaluate_rules(
            script.success,
            exit_code=code,
            output=_decode(data[-1024 * 1024:]),
            baselines=baselines,
            workdir=workdir,
        )
        ctx.evidence.update(profile_id=profile.id, script_id=script.id,
                            exit_code=code, rule_results=results)
        logger = getattr(ctx, "log", None)
        if callable(logger):
            logger(f"已保存 {len(results)} 条规则证据，供停止或超时后核对")
    except Exception as exc:
        ctx.evidence["rule_evaluation_error"] = f"{type(exc).__name__}: {exc}"


def run_script(profile, script, ctx):
    _validate_success_rules(script)
    if ctx.preflight:
        if not script.exe.is_file():
            raise ControlError(f"找不到 {script.exe}")
        if script.working_dir is not None and not script.working_dir.is_dir():
            raise ControlError(f"找不到工作目录 {script.working_dir}")
        if script.run_with_game and not profile.launcher.is_file():
            raise ControlError(f"找不到 {profile.launcher}")
        if script.run_with_game and profile.working_dir is not None and not profile.working_dir.is_dir():
            raise ControlError(f"找不到工作目录 {profile.working_dir}")
        if script.update is not None:
            if not script.update.exe.is_file():
                raise ControlError(f"找不到 {script.update.exe}")
            if script.update.working_dir is not None and not script.update.working_dir.is_dir():
                raise ControlError(f"找不到工作目录 {script.update.working_dir}")
        ctx.evidence.update(
            profile_id=profile.id,
            script_id=script.id,
            checked=True,
            success_rules=len(script.success),
        )
        return f"预检通过：{profile.title} · {script.title}"

    if not script.exe.is_file():
        raise ControlError(f"找不到 {script.exe}")
    if script.working_dir is not None and not script.working_dir.is_dir():
        raise ControlError(f"找不到工作目录 {script.working_dir}")
    if script.run_with_game:
        if not profile.launcher.is_file():
            raise ControlError(f"找不到 {profile.launcher}")
        if profile.working_dir is not None and not profile.working_dir.is_dir():
            raise ControlError(f"找不到工作目录 {profile.working_dir}")
    if script.run_with_game:
        ctx.log(f"已请求启动游戏 {profile.title}")
        if profile.working_dir is None:
            catalog.open_program(profile.launcher, *profile.launcher_args)
        else:
            catalog.open_program(profile.launcher, *profile.launcher_args, cwd=profile.working_dir)
        ctx.evidence["game_launched"] = True
    if script.pre_delay > 0:
        ctx.log(f"等待 {script.pre_delay} 秒后启动脚本")
        ctx.clock.sleep(script.pre_delay)

    workdir = script.working_dir or script.exe.parent
    baselines = _collect_baselines(script.success, workdir)
    command = [str(script.exe), *script.args]
    ctx.log(f"启动脚本 {script.title}")
    stream, log_path = _open_output(ctx, "script-output.log")
    proc = None
    data = b""
    with stream:
        try:
            proc = subprocess.Popen(
                command,
                cwd=str(workdir),
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                shell=False,
                creationflags=_CREATE_NO_WINDOW,
            )
            ctx.evidence.update(
                profile_id=profile.id,
                script_id=script.id,
                pid=proc.pid,
                command=command,
                cwd=str(workdir),
                exit_code=None,
            )
            exit_code = _wait_for_process(proc, ctx, script.timeout, f"脚本 {script.title}")
            try:
                stream.flush()
            except (OSError, ValueError):
                pass
        except TaskCancelled:
            _terminate_process_tree(proc)
            if proc is not None:
                ctx.evidence["exit_code"] = proc.returncode
            _save_partial_rules(ctx, profile, script, workdir, proc, baselines, log_path)
            raise
        except TimeoutError as exc:
            _terminate_process_tree(proc)
            if proc is not None:
                ctx.evidence["exit_code"] = proc.returncode
            _save_partial_rules(ctx, profile, script, workdir, proc, baselines, log_path)
            raise TimeoutError(f"脚本 {script.title} 运行超时（{script.timeout} 秒）") from exc
        except BaseException:
            _terminate_process_tree(proc)
            if proc is not None:
                ctx.evidence["exit_code"] = proc.returncode
            _save_partial_rules(ctx, profile, script, workdir, proc, baselines, log_path)
            raise
        if log_path is None:
            stream.seek(0)
            data = stream.read()
    if log_path is not None:
        try:
            data = log_path.read_bytes()
        except OSError:
            data = b""
    output = _decode(data[-1024 * 1024:])
    results = evaluate_rules(
        script.success,
        exit_code=exit_code,
        output=output,
        baselines=baselines,
        workdir=workdir,
    )
    ctx.evidence["exit_code"] = exit_code
    ctx.evidence["rule_results"] = results
    failed = [item for item in results if not item["ok"]]
    if failed:
        detail = "；".join(f"{item['type']}：{item['detail']}" for item in failed)
        raise ControlError("完成条件未满足：" + detail)
    return f"{profile.title} · {script.title} 完成（{len(results)} 条规则通过）"


def run_update(profile, script, ctx):
    update = script.update
    if update is None:
        raise ControlError("该脚本没有配置更新程序")
    if ctx.preflight:
        if not update.exe.is_file():
            raise ControlError(f"找不到 {update.exe}")
        if update.working_dir is not None and not update.working_dir.is_dir():
            raise ControlError(f"找不到工作目录 {update.working_dir}")
        ctx.evidence.update(
            profile_id=profile.id,
            script_id=script.id,
            checked=True,
            update_checked=True,
        )
        return f"更新预检通过：{profile.title} · {script.title}"

    if not update.exe.is_file():
        raise ControlError(f"找不到 {update.exe}")
    if update.working_dir is not None and not update.working_dir.is_dir():
        raise ControlError(f"找不到工作目录 {update.working_dir}")
    workdir = update.working_dir or update.exe.parent
    command = [str(update.exe), *update.args]
    ctx.log(f"启动更新程序 {update.exe.name}")
    stream, log_path = _open_output(ctx, "update-output.log")
    proc = None
    with stream:
        try:
            proc = subprocess.Popen(
                command,
                cwd=str(workdir),
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                shell=False,
                creationflags=_CREATE_NO_WINDOW,
            )
            ctx.evidence.update(
                profile_id=profile.id,
                script_id=script.id,
                update_pid=proc.pid,
                update_command=command,
                update_cwd=str(workdir),
                update_exit_code=None,
            )
            exit_code = _wait_for_process(
                proc, ctx, update.timeout, f"更新程序 {update.exe.name}"
            )
        except TaskCancelled:
            _terminate_process_tree(proc)
            if proc is not None:
                ctx.evidence["update_exit_code"] = proc.returncode
            raise
        except TimeoutError as exc:
            _terminate_process_tree(proc)
            if proc is not None:
                ctx.evidence["update_exit_code"] = proc.returncode
            raise TimeoutError(
                f"更新程序 {update.exe.name} 运行超时（{update.timeout} 秒）"
            ) from exc
        except BaseException:
            _terminate_process_tree(proc)
            if proc is not None:
                ctx.evidence["update_exit_code"] = proc.returncode
            raise
        stream.flush()
    ctx.evidence["update_exit_code"] = exit_code
    if exit_code not in update.success_codes:
        raise ControlError(f"更新程序失败（退出码 {exit_code}）")
    return f"更新程序完成（退出码 {exit_code}）"
