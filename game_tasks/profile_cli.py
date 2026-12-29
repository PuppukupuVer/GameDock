"""GameDock 自选游戏/脚本清单命令行工具。"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import profiles as profile_store
import runtime


def _default_root():
    local = os.environ.get("LOCALAPPDATA")
    if local:
        data_root = Path(local) / "GameDock" / "data" / "game_tasks"
        if data_root.is_dir():
            return data_root / "run"
    return _HERE / "run"


def _read_document(path):
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"找不到文件：{path}")
    if path.stat().st_size > profile_store.MAX_FILE_BYTES:
        raise ValueError("配置文件超过 512 KiB")
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"JSON 解析失败：{exc}") from exc
    return profile_store.parse_document(data)


def _missing_paths(profile):
    missing = []
    if not profile.launcher.is_file():
        missing.append(str(profile.launcher))
    if profile.working_dir is not None and not profile.working_dir.is_dir():
        missing.append(str(profile.working_dir))
    for script in profile.scripts:
        if not script.exe.is_file():
            missing.append(str(script.exe))
        if script.working_dir is not None and not script.working_dir.is_dir():
            missing.append(str(script.working_dir))
        if script.update is not None:
            if not script.update.exe.is_file():
                missing.append(str(script.update.exe))
            if script.update.working_dir is not None and not script.update.working_dir.is_dir():
                missing.append(str(script.update.working_dir))
        for root in script.cleanup.roots:
            if not root.is_dir():
                missing.append(str(root))
        for pattern in script.cleanup.patterns:
            if not pattern.dir.is_dir():
                missing.append(str(pattern.dir))
    return missing


def _print_result(args, payload, text):
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(text)


def _error(args, message):
    if args.json:
        print(json.dumps({"ok": False, "error": message}, ensure_ascii=False, indent=2),
              file=sys.stderr)
    else:
        print(f"错误：{message}", file=sys.stderr)
    return 2


def _cmd_validate(args):
    document = _read_document(args.file)
    rows = []
    all_missing = []
    for profile in document.values():
        missing = _missing_paths(profile)
        all_missing.extend(missing)
        rows.append({
            "id": profile.id,
            "title": profile.title,
            "script_count": len(profile.scripts),
            "missing": missing,
        })
    lines = [
        f"{row['id']} | {row['title']} | 脚本 {row['script_count']} 个 | "
        + ("缺失：" + "、".join(row["missing"]) if row["missing"] else "路径完整")
        for row in rows
    ]
    if not rows:
        lines.append("配置有效（0 个配置）")
    payload = {"ok": True, "profiles": rows, "count": len(rows)}
    if args.check_files and all_missing:
        payload["ok"] = False
        payload["error"] = "缺少路径：" + "、".join(all_missing)
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print("\n".join(lines))
            print(f"错误：{payload['error']}", file=sys.stderr)
        return 2
    _print_result(args, payload, "\n".join(lines))
    return 0


def _cmd_install(args):
    document = _read_document(args.file)
    if args.check_files:
        for profile in document.values():
            missing = _missing_paths(profile)
            if missing:
                raise ValueError("缺少路径：" + "、".join(missing))
    result = profile_store.install(args.root, document, replace=args.replace)
    payload = {"ok": True, **result}
    text = (
        f"已安装：新增 {len(result['added'])} 个，替换 {len(result['replaced'])} 个，"
        f"当前共 {result['count']} 个"
    )
    if result["added"]:
        text += "\n新增：" + "、".join(result["added"])
    if result["replaced"]:
        text += "\n替换：" + "、".join(result["replaced"])
    _print_result(args, payload, text)
    return 0


def _cmd_remove(args):
    title = profile_store.remove(args.root, args.profile_id)
    payload = {"ok": True, "removed": args.profile_id, "title": title}
    _print_result(args, payload, f"已移除配置：{title}（{args.profile_id}）")
    return 0


def _cmd_list(args):
    current = profile_store.load(args.root)
    rows = []
    for profile in current.values():
        entries = [{
            "kind": "launcher",
            "path": str(profile.launcher),
            "exists": profile.launcher.is_file(),
        }]
        for script in profile.scripts:
            entries.append({
                "kind": "script",
                "script_id": script.id,
                "task_id": profile_store.task_id(profile, script),
                "path": str(script.exe),
                "exists": script.exe.is_file(),
            })
        rows.append({
            "id": profile.id,
            "title": profile.title,
            "scripts": len(profile.scripts),
            "paths": entries,
        })
    payload = {"ok": True, "count": len(rows), "profiles": rows}
    if not rows:
        _print_result(args, payload, "当前没有自选配置")
        return 0
    lines = []
    for row in rows:
        lines.append(f"{row['id']} | {row['title']}")
        for entry in row["paths"]:
            mark = "存在" if entry["exists"] else "缺失"
            if entry["kind"] == "launcher":
                lines.append(f"  [启动器] {entry['path']} ({mark})")
            else:
                lines.append(
                    f"  [{entry['task_id']}] {entry['path']} ({mark})"
                )
    _print_result(args, payload, "\n".join(lines))
    return 0


def _atomic_write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=str(path.parent),
            prefix=path.name + ".", suffix=".tmp", delete=False
        ) as stream:
            tmp_path = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        tmp_path.replace(path)
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _cmd_export(args):
    outfile = Path(args.outfile)
    if outfile.exists() and not args.force:
        raise ValueError(f"目标文件已存在，使用 --force 覆盖：{outfile}")
    data = profile_store.export_profile(args.root, args.profile_id)
    _atomic_write_json(outfile, data)
    payload = {"ok": True, "id": args.profile_id, "outfile": str(outfile)}
    _print_result(args, payload, f"已导出 {data['title']} 到 {outfile}")
    return 0


def _cmd_doctor(args):
    current = profile_store.load(args.root, check_files=True)
    rows = []
    for profile in current.values():
        rows.append({
            "id": profile.id,
            "title": profile.title,
            "script_count": len(profile.scripts),
            "missing": _missing_paths(profile),
        })
    payload = {"ok": True, "count": len(current), "profiles": rows}
    text = f"检查通过：{len(current)} 个配置，路径均有效"
    _print_result(args, payload, text)
    return 0


def _cmd_execute(args):
    if not args.root_explicit and not args.allow_default_root:
        raise ValueError("执行命令默认只用于隔离实测：请显式指定 --root；确需使用默认目录时加 --allow-default-root")
    current = profile_store.load(args.root)
    found = None
    for profile in current.values():
        for script in profile.scripts:
            if profile_store.task_id(profile, script) == args.task_id:
                found = profile, script
                break
    if found is None:
        raise ValueError(f"找不到 profile 任务：{args.task_id}")
    profile, script = found
    if args.command == "update" and script.update is None:
        raise ValueError("该脚本没有独立更新入口")
    task = profile_store.tasks({profile.id: profile})[args.task_id]
    logs = io.StringIO()
    with contextlib.redirect_stdout(logs):
        result = runtime.execute(
            args.task_id, task, {}, preflight=args.command == "preflight",
            update_only=args.command == "update", root=args.root,
        )
    folder = logs.getvalue().split("报告目录 ", 1)[-1].splitlines()[0].strip()
    report = Path(folder) / "report.json"
    if not report.is_file():
        raise ValueError("任务未生成报告")
    _print_result(args, {"ok": result == 0, "report": str(report)},
                  logs.getvalue() + f"报告：{report}\n退出码：{result}")
    return result


def _build_parser():
    parser = argparse.ArgumentParser(description="GameDock 自选游戏/脚本清单工具")
    parser.add_argument("--root", type=Path, default=None, help="run 数据目录")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_json_option(command):
        command.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                             help="以 JSON 输出")

    validate = sub.add_parser("validate", help="校验单个 profiles.json 文件")
    validate.add_argument("file")
    validate.add_argument("--check-files", action="store_true", help="同时检查路径存在")
    add_json_option(validate)
    validate.set_defaults(handler=_cmd_validate)

    install = sub.add_parser("install", help="安装或合并清单")
    install.add_argument("file")
    install.add_argument("--replace", action="store_true", help="覆盖同 ID 配置")
    install.add_argument("--check-files", action="store_true", help="同时检查路径存在")
    add_json_option(install)
    install.set_defaults(handler=_cmd_install)

    remove = sub.add_parser("remove", help="从清单移除一个配置")
    remove.add_argument("profile_id")
    add_json_option(remove)
    remove.set_defaults(handler=_cmd_remove)

    listing = sub.add_parser("list", help="列出当前配置")
    add_json_option(listing)
    listing.set_defaults(handler=_cmd_list)

    export = sub.add_parser("export", help="导出单个配置")
    export.add_argument("profile_id")
    export.add_argument("outfile")
    export.add_argument("--force", action="store_true", help="覆盖已有文件")
    add_json_option(export)
    export.set_defaults(handler=_cmd_export)

    doctor = sub.add_parser("doctor", help="校验当前清单和路径")
    add_json_option(doctor)
    doctor.set_defaults(handler=_cmd_doctor)

    for name in ("run", "preflight", "update"):
        execute = sub.add_parser(name, help="执行已安装 profile 任务；建议使用隔离 --root")
        execute.add_argument("task_id")
        execute.add_argument("--allow-default-root", action="store_true",
                             help="确认允许读写默认数据目录")
        add_json_option(execute)
        execute.set_defaults(handler=_cmd_execute)
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, OSError, ValueError):
                pass
    parser = _build_parser()
    args = parser.parse_args(argv)
    args.root_explicit = args.root is not None
    if args.root is None:
        env_root = os.environ.get("GAMEDOCK_RUN_DIR")
        args.root = Path(env_root) if env_root else _default_root()
    try:
        return args.handler(args)
    except (OSError, ValueError) as exc:
        return _error(args, str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
