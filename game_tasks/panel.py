"""GameDock 通用本机网页服务。

只监听回环地址。项目本身不内置任何游戏；游戏与脚本全部来自用户安装的
profiles.json，桌面版自选 EXE 由本机桌面宿主的私有管道登记。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen

import catalog
import game_icons
import input_policy
import lifecycle as process_lifecycle
import library
import profiles as profile_store
from controllers import ControlError, Deadline, controller
from controllers.adb import devices
from controllers.windows import native
from input_policy import (INPUT_MODES, apply_input, from_targets, public_games,
                          target_with_input, validate_games)
from main import LOCAL
from runtime import RUN, AssistantTask, Task, execute
from tasks import TASKS

WEB = Path(__file__).resolve().parent / "web"
PORT = 18765
QUEUE_ORDER: tuple[str, ...] = ()
DEMO_TASKS: frozenset[str] = frozenset()
STATIC = {
    "/": "index.html",
    "/desktop": "index.html",
    "/style.css": "style.css",
    "/app.js": "app.js",
    "/logo.svg": "logo.svg",
}
STATIC_MIME = {
    ".js": "text/javascript",
    ".css": "text/css",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".html": "text/html; charset=utf-8",
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def tail(folder):
    try:
        with (folder / "run.log").open("rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - 64000))
            return f.read().decode("utf-8", "replace").splitlines()[-300:]
    except FileNotFoundError:
        return []


def capture(ctx):
    ctx.save(ctx.initial_frame)
    return "画面检查通过，已保存截图"


class Panel:
    def __init__(self, local=LOCAL, root=RUN, tasks=TASKS, lifecycle=None):
        self.local = Path(local)
        self.root = Path(root)
        self.tasks = dict(tasks)
        self.base_tasks = dict(tasks)
        self.base_queue_order = QUEUE_ORDER
        self.profile_tasks = {}
        self.profile_ids = set()
        self._profiles_loaded = False
        self.profile_config = {}
        self.profile_error = ""
        self.profile_games = {}
        self.profile_options = {}
        self.lifecycle = lifecycle or process_lifecycle.ProcessLifecycle()
        self.lock = threading.RLock()
        self.jobs = {}
        self.latest = []
        self.queue = None
        self.error = ""
        self.cached_reports = {}
        self.started = datetime.now().isoformat(timespec="seconds")
        self.closing = False

    @property
    def active(self):
        jobs = list(self.jobs.values())
        return jobs[0] if jobs else None

    @property
    def busy(self):
        return bool(self.jobs)

    def _profiles(self):
        if self.busy and self._profiles_loaded:
            return self.profile_config
        try:
            result = profile_store.load(self.root)
            self.profile_error = ""
            return result
        except (OSError, ValueError) as exc:
            self.profile_error = f"无法读取自定义清单，请检查 profiles.json。{exc}"
            return {}

    def refresh_profiles(self):
        """重新读取 profiles.json，并把其中的游戏和脚本同步到当前任务表。"""
        with self.lock:
            if self.busy:
                return False
            configured = self._profiles()
            self._apply_profile_tasks(profile_store.tasks(configured))
            self.profile_config = configured
            self.profile_games = profile_store.games(configured)
            self.profile_options = {
                key: profile_store.launch_options(profile)
                for key, profile in configured.items()
            }
            self.profile_ids = set(configured)
            self._profiles_loaded = True
            return True

    def _apply_profile_tasks(self, profile_tasks):
        """只替换旧的 profile 任务，保留运行时注入的任务。"""
        with self.lock:
            for name, old_task in self.profile_tasks.items():
                if name not in self.base_tasks and self.tasks.get(name) is old_task:
                    self.tasks.pop(name, None)
            effective = {}
            for name, task in profile_tasks.items():
                if name in self.base_tasks or name in self.tasks:
                    continue
                self.tasks[name] = task
                effective[name] = task
            self.profile_tasks = effective

    def _profile_for(self, key):
        return self._profiles().get(key)

    @staticmethod
    def _profile_script(name, configured):
        for profile in configured.values():
            for script in profile.scripts:
                if profile_store.task_id(profile, script) == name:
                    return profile, script
        return None

    def _ensure_profiles(self):
        if not self._profiles_loaded:
            self.refresh_profiles()

    def _profile_task(self, name):
        return self._profile_script(name, self._profiles())

    def import_profiles(self, data):
        """导入一份 profiles.json 文档；replace=True 才覆盖同编号配置。"""
        if self.busy:
            raise ValueError("控制台忙，请稍后重试")
        document = data.get("document")
        if (not isinstance(document, dict)
                or "schema" not in document or "profiles" not in document):
            raise ValueError("请提供 profiles.json 文档")
        incoming = profile_store.parse_document(document)
        replace = data.get("replace") is True
        result = profile_store.install(self.root, incoming, replace=replace)
        self.refresh_profiles()
        return {**result, "profiles": len(self._profiles())}

    def targets(self):
        targets = read_json(self.local) if self.local.exists() else {}
        if (not isinstance(targets, dict)
                or not all(isinstance(v, dict) for name, v in targets.items()
                           if name != "game_input")):
            raise ValueError("targets.local.json 格式错误，请检查本地配置")
        if "game_input" in targets:
            validate_games(targets["game_input"], ignore_unknown=True)
        return targets

    def input_state(self, targets):
        """返回当前动态条目（profile 与自选程序）的输入偏好。"""
        saved = validate_games(targets.get("game_input", {}), ignore_unknown=True)
        rows = []
        seen = set()
        for game in public_games():
            key = game["key"]
            if key in seen:
                continue
            seen.add(key)
            task = self.tasks.get(key)
            target = getattr(task, "target", "Windows")
            target_config = targets.get(target, {})
            if key in saved:
                value, source = saved[key], "game"
            elif isinstance(target_config, dict) and "input" in target_config:
                value, source = from_targets(targets, key, target), "target"
            else:
                value, source = from_targets(
                    targets, key, target, getattr(task, "input", None)
                ), "default"
            rows.append({
                **game,
                "saved": value,
                "effective": apply_input(key, value),
                "source": source,
            })
        for key, profile in self._profiles().items():
            if key in seen:
                continue
            seen.add(key)
            value = saved.get(key, "front")
            rows.append({
                "key": key,
                "name": profile.title,
                "controller": "用户清单",
                "managed": False,
                "note": profile.description or "本机游戏",
                "saved": value,
                "effective": apply_input(key, value),
                "source": "game" if key in saved else "default",
            })
        try:
            custom_games = library.load(self.root)
        except (OSError, ValueError):
            custom_games = {}
        for key, game in custom_games.items():
            if key in seen:
                continue
            seen.add(key)
            value = saved.get(key, "front")
            rows.append({
                "key": key,
                "name": game.title,
                "controller": "自选程序",
                "managed": False,
                "note": game.detail,
                "saved": value,
                "effective": apply_input(key, value),
                "source": "game" if key in saved else "default",
            })
        return rows

    def input_config(self, key, task):
        targets = self.targets()
        return target_with_input(
            targets, key, task.target, getattr(task, "input", "front")
        )

    def update(self, data, delete=False):
        targets = self.targets()
        name = data["name"].strip()
        if not name or len(name) > 80 or not name.isprintable():
            raise ValueError("设备名称应为 1 至 80 个可见字符")
        if name == "game_input":
            raise ValueError("game_input 是保留配置名，请使用输入方式设置")
        if any(j["target"] == name and not j["assistant"] for j in self.jobs.values()):
            raise ValueError("该设备正在运行，请先停止任务")
        if delete:
            if any(t.target == name and isinstance(t, Task) for t in self.tasks.values()):
                raise ValueError("已注册任务仍在使用该设备")
            targets.pop(name)
        else:
            if data.get("edit") != (name in targets):
                raise ValueError("设备名称已存在或配置已更改，请刷新后重试")
            config = dict(data["config"])
            if "adb" in config:
                raise ValueError("请在本地配置文件指定 adb 路径")
            old = targets.get(name, {})
            if config.get("type") == "adb" and "adb" in old:
                config["adb"] = old["adb"]
            controller(config, clock=Deadline(5))
            targets[name] = config
        tmp = self.local.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(targets, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        tmp.replace(self.local)
        return {"name": name}

    def save_inputs(self, data):
        targets = self.targets()
        inputs = validate_games(data.get("inputs"))
        merged = validate_games(targets.get("game_input", {}), ignore_unknown=True)
        merged.update(inputs)
        targets["game_input"] = merged
        tmp = self.local.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(targets, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        tmp.replace(self.local)
        return {"inputs": self.input_state(targets)}

    def discover(self, data):
        if data["type"] == "windows":
            return [{"title": title, "pid": pid} for _, title, pid in native().windows()]
        if data["type"] != "adb":
            raise ValueError("未知平台")
        config = self.targets().get(data.get("name"), {})
        output = devices(config.get("adb", "adb"))
        rows = []
        for line in output.splitlines():
            fields = line.split()
            if len(fields) >= 2 and fields[1] in (
                    "device", "offline", "unauthorized", "recovery"):
                rows.append({"serial": fields[0], "state": fields[1]})
        return rows

    def start(self, data):
        mode = data["mode"]
        self._ensure_profiles()
        if self.closing or self.busy:
            raise ValueError("控制台忙，请稍后重试")
        if mode in ("run", "update", "launch") and data.get("execute") is not True:
            raise ValueError("未确认执行")
        if mode == "launch":
            key = data["game"]
            profile = self._profile_for(key)
            if profile is not None:
                task = profile_store.launch_task(key, data["choice"], profile)
            else:
                extra = library.load(self.root) if library.ID.fullmatch(key) else None
                if not extra or key not in extra:
                    raise ValueError("未知程序")
                task = catalog.launch_task(key, data["choice"], extra=extra)
            self.launch("launch-" + key, task, self.input_config(key, task))
            return {"started": True}
        profile_rules = None
        if mode == "check":
            name = "check"
            task = Task(data["target"], capture, 45)
        elif mode in ("run", "preflight", "update"):
            name = data["task"]
            if name not in self.tasks:
                raise ValueError("未知任务")
            task = self.tasks[name]
            if name in self.profile_tasks:
                profile_script = self._profile_script(name, self.profile_config)
                if profile_script is not None:
                    profile_rules = profile_store.rules_for(*profile_script)
        else:
            raise ValueError("未知运行方式")
        if data.get("target") != task.target:
            raise ValueError("任务与设备不匹配")
        if mode == "update" and not (isinstance(task, AssistantTask) and task.update):
            raise ValueError("该任务没有独立的更新入口")
        if isinstance(task, AssistantTask):
            config = self.input_config(name, task)
            auto_cleanup = mode == "run" or (mode == "update" and profile_rules is not None)
            baseline = self.lifecycle.snapshot() if auto_cleanup else None
            self.launch(
                name, task, config, preflight=mode == "preflight",
                update_only=mode == "update", auto_cleanup=auto_cleanup,
                baseline=baseline, profile_rules=profile_rules,
            )
            return {"started": True}
        if mode == "preflight":
            raise ValueError("仅外部助手支持预检")
        config = self.targets()[task.target]
        delay = float(data.get("delay", 0))
        if not math.isfinite(delay) or not 0 <= delay <= 30:
            raise ValueError("延时范围为 0 至 30 秒")
        focus = data.get("focus") is True
        controller(config, clock=Deadline(task.timeout), focus=focus)
        self.launch(name, task, config, focus=focus, delay=delay)
        return {"started": True}

    def launch(self, name, task, config=None, *, focus=False, delay=0, preflight=False,
               update_only=False, keep_log=False, auto_cleanup=False, baseline=None,
               profile_rules=None):
        cancel = threading.Event()
        if not self.jobs and not keep_log:
            self.error = ""
            self.latest = []
        job = {
            "task": name,
            "target": task.target,
            "started": time.time(),
            "title": getattr(task, "title", ""),
            "assistant": isinstance(task, AssistantTask),
            "preflight": preflight,
            "update_only": update_only,
            "id": "",
            "cancel": cancel,
            "ready": threading.Event(),
            "finished": threading.Event(),
            "result": None,
            "auto_cleanup": auto_cleanup,
            "baseline": baseline or {},
            "cleaning": False,
            "cleanup": None,
            "profile_rules": profile_rules,
        }
        self.jobs[name] = job
        self.latest.append(job)

        def created(path):
            with self.lock:
                job["id"] = path.name

        def run():
            try:
                execute(
                    name, task, config, focus=focus, delay=delay, root=self.root,
                    cancel=cancel, on_create=created, ready=job["ready"],
                    preflight=preflight, update_only=update_only,
                )
            except Exception as exc:
                with self.lock:
                    self.error = str(exc)
            finally:
                result = None
                if job["id"]:
                    try:
                        result = read_json(self.root / job["id"] / "report.json")
                    except (OSError, ValueError):
                        pass
                cleanup = None
                if auto_cleanup and job["id"]:
                    status = result.get("status") if isinstance(result, dict) else None
                    evidence = result.get("evidence") if isinstance(result, dict) else None
                    update_started = isinstance(evidence, dict) and bool(
                        evidence.get("update_pid") or evidence.get("update_command")
                    )
                    if update_only and not update_started:
                        self._append_job_log(job, "更新程序尚未启动，跳过自动清理")
                    else:
                        with self.lock:
                            job["cleaning"] = True
                        try:
                            if job.get("profile_rules") is not None:
                                cleanup = self.lifecycle.cleanup_rules(
                                    job["profile_rules"],
                                    job["baseline"],
                                    log=lambda message: self._append_job_log(job, message),
                                )
                            else:
                                profile_script = self._profile_task(name)
                                if profile_script is not None:
                                    cleanup = self.lifecycle.cleanup_rules(
                                        profile_store.task_rules(self.root, name),
                                        job["baseline"],
                                        log=lambda message: self._append_job_log(job, message),
                                    )
                                else:
                                    cleanup = self.lifecycle.cleanup(
                                        name, job["baseline"],
                                        log=lambda message: self._append_job_log(job, message),
                                    )
                        except Exception as exc:
                            cleanup = process_lifecycle.CleanupResult(error=str(exc))
                        with self.lock:
                            job["cleaning"] = False
                            job["cleanup"] = cleanup
                        if cleanup.ok:
                            self._append_job_log(
                                job,
                                "本轮没有发现需要结束的新进程" if not cleanup.terminated
                                else f"已结束 {len(cleanup.terminated)} 个本轮相关进程",
                            )
                        else:
                            detail = cleanup.error or "仍有进程未能结束"
                            self._append_job_log(job, "自动清理失败：" + detail)
                            with self.lock:
                                self.error = f"{name} 自动清理失败：{detail}"
                with self.lock:
                    job["result"] = result
                    job["finished"].set()
                    if self.jobs.get(name) is job:
                        del self.jobs[name]

        thread = threading.Thread(target=run, name="gamedock-task", daemon=False)
        try:
            thread.start()
        except RuntimeError:
            del self.jobs[name]
            self.latest.remove(job)
            raise
        return job

    def _append_job_log(self, job, message, prefix="自动清理"):
        if not job or not job.get("id"):
            return
        try:
            path = self.root / job["id"] / "run.log"
            with path.open("a", encoding="utf-8") as stream:
                stream.write(f"[{datetime.now():%H:%M:%S}] {prefix}：{message}\n")
        except OSError:
            pass

    def folder(self, key):
        if not re.fullmatch(r"\d{8}-\d{6}-[a-z0-9_-]+", key):
            raise ValueError("记录编号无效")
        path = self.root / key
        if not path.is_dir() or path.resolve().parent != self.root.resolve():
            raise ValueError("运行记录不存在")
        return path

    def detail(self, key):
        path = self.folder(key)
        frames = sorted(
            (f for f in path.glob("*.png") if f.is_file() and not f.is_symlink()),
            key=lambda p: p.stat().st_mtime, reverse=True,
        )
        return {"logs": tail(path), "frames": [f.name for f in frames]}

    def image(self, key, filename):
        folder = self.folder(key)
        if not re.fullmatch(r"[\w-]+\.png", filename):
            raise ValueError("截图名称无效")
        path = folder / filename
        if not path.is_file() or path.resolve().parent != folder.resolve():
            raise ValueError("截图不存在")
        return path.read_bytes()

    def state(self):
        targets = self.targets()
        self._ensure_profiles()
        records = []
        preview = None
        now = datetime.now()
        today = now.strftime("%Y-%m-%d")
        current_cache = {}
        for path in sorted(self.root.glob("*/report.json"), reverse=True):
            if path.is_symlink() or path.parent.is_symlink():
                continue
            try:
                meta = path.stat()
                stamp = (meta.st_mtime_ns, meta.st_size)
                cached = self.cached_reports.get(path)
                record = cached[1] if cached and cached[0] == stamp else read_json(path)
                if (not isinstance(record, dict)
                        or not isinstance(record.get("started_at"), str)
                        or not isinstance(record.get("elapsed_sec"), (int, float))
                        or not all(isinstance(record.get(k), str)
                                   for k in ("task", "target", "status"))):
                    continue
                self.folder(path.parent.name)
                current_cache[path] = (stamp, record)
                records.append({**record, "id": path.parent.name})
            except (OSError, ValueError):
                continue
        self.cached_reports = current_cache
        records.sort(key=lambda r: r.get("finished_at", r["started_at"]), reverse=True)
        for record in records[:100]:
            folder = self.root / record["id"]
            if record["status"] == "done" and (folder / "screen.png").is_file():
                preview = record
                break
        daily = [
            r for r in records
            if r["started_at"].startswith(today)
            and not r.get("preflight")
            and not r.get("update_only")
            and not r["task"].startswith("launch-")
        ]
        counts = {
            "total": len(daily),
            "done": sum(r["status"] == "done" for r in daily),
            "failed": sum(r["status"] in ("failed", "timeout") for r in daily),
            "seconds": round(sum(r.get("elapsed_sec", 0) for r in daily)),
        }
        running = []
        for job in self.jobs.values():
            item = {
                k: job[k] for k in
                ("id", "task", "target", "started", "title", "preflight", "update_only")
            }
            item.update(
                stopping=job["cancel"].is_set(),
                ready=job["ready"].is_set(),
                waiting=False,
                cleaning=job.get("cleaning", False),
            )
            running.append(item)
        active = running[0] if running else None
        logs = []
        if self.latest:
            for job in self.latest:
                if job["id"]:
                    lines = tail(self.root / job["id"])
                    if len(self.latest) > 1:
                        lines = [f"{s[:11]}[{job['target']}] {s[11:]}" for s in lines]
                    logs.extend(lines)
            if len(self.latest) > 1:
                start = time.strftime("[%H:%M:%S]", time.localtime(self.latest[0]["started"]))
                logs.sort(key=lambda s: (s[:10] < start, s[:10]))
        elif records:
            logs = tail(self.root / records[0]["id"])
        try:
            extra, library_error = library.load(self.root), ""
        except (OSError, ValueError) as exc:
            extra, library_error = {}, f"无法读取自选程序，请检查 library.json。{exc}"
        if self.busy and self._profiles_loaded:
            configured = self.profile_config
            profile_games = self.profile_games
            profile_options = self.profile_options
            profile_tasks = self.profile_tasks
            extra = {**extra, **profile_games}
        else:
            configured = self._profiles()
            try:
                profile_games = profile_store.games(configured)
                profile_options = {
                    key: profile_store.launch_options(profile)
                    for key, profile in configured.items()
                }
                generated_tasks = profile_store.tasks(configured)
                self._apply_profile_tasks(generated_tasks)
                profile_tasks = self.profile_tasks
                self.profile_config = configured
                self.profile_games = profile_games
                self.profile_options = profile_options
                self.profile_ids = set(configured)
                self._profiles_loaded = True
                extra = {**extra, **profile_games}
            except (OSError, ValueError) as exc:
                self.profile_error = f"无法读取自定义清单，请检查 profiles.json。{exc}"
                profile_games, profile_options, profile_tasks = {}, {}, {}
                self._apply_profile_tasks({})
                self.profile_config = {}
                self.profile_games = {}
                self.profile_options = {}
                self.profile_ids = set()
                self._profiles_loaded = True
        return {
            "targets": [
                {"name": name, "config": {k: v for k, v in config.items() if k != "adb"}}
                for name, config in targets.items() if name != "game_input"
            ],
            "game_inputs": self.input_state(targets),
            "input_modes": list(INPUT_MODES),
            "tasks": [
                self._task_state(n, t, profile_tasks, configured)
                for n, t in self.tasks.items()
            ],
            "board": catalog.board(
                self.root, records, now, extra=extra,
                profile_options=profile_options,
            ),
            "active": active,
            "running": running,
            "queue": None,
            "queue_order": list(self.base_queue_order),
            "records": records[:100],
            "counts": counts,
            "preview": preview,
            "logs": logs[-300:],
            "started": self.started,
            "error": self.error or library_error or self.profile_error,
        }

    def _task_state(self, name, task, profile_tasks, configured):
        row = {
            "name": name,
            "target": task.target,
            "timeout": task.timeout,
            "assistant": isinstance(task, AssistantTask),
            "title": getattr(task, "title", name),
            "manual_finish": False,
            "demo": False,
            "can_update": bool(getattr(task, "update", None)),
            "description": getattr(task, "description", ""),
        }
        if name in profile_tasks:
            for profile in configured.values():
                for script in profile.scripts:
                    if profile_store.task_id(profile, script) == name:
                        row.update(
                            profile_id=profile.id,
                            script_id=script.id,
                            options=profile_store.launch_options(profile),
                        )
                        return row
        if name in catalog.LAUNCH_ONLY:
            row["options"] = catalog.launch_options(name)
        return row

    def kill_processes(self, data):
        key = data.get("game")
        if not isinstance(key, str) or not key:
            raise ValueError("请指定要清理进程的程序")
        if self.busy:
            raise ValueError("请先停止当前任务再手动结束相关进程")
        self._ensure_profiles()
        configured = self._profiles()
        extra = library.load(self.root) if library.ID.fullmatch(key) else {}
        if key not in self.tasks and key not in configured and key not in extra:
            raise ValueError("未知程序")
        try:
            if key in configured:
                rules = profile_store.game_rules(configured, key)
                result = self.lifecycle.cleanup_rules(rules, baseline={})
            elif key in extra:
                result = self.lifecycle.cleanup_game(key, extra=extra, baseline={})
            else:
                rules = profile_store.task_rules(self.root, key)
                if rules:
                    result = self.lifecycle.cleanup_rules(rules, baseline={})
                else:
                    result = self.lifecycle.cleanup(key, baseline={})
        except Exception as exc:
            result = process_lifecycle.CleanupResult(error=str(exc))
        if result.ok:
            message = (
                f"已结束 {len(result.terminated)} 个相关进程"
                if result.terminated else "没有发现正在运行的相关进程"
            )
        else:
            message = result.error or f"仍有 {len(result.remaining)} 个进程未能结束"
        return {
            "ok": result.ok,
            "terminated": result.terminated,
            "remaining": result.remaining,
            "error": "" if result.ok else message,
            "message": message,
        }

    def dispatch(self, data):
        action = data["action"]
        if action == "discover":
            return self.discover(data)
        with self.lock:
            if action == "state":
                return self.state()
            if action == "detail":
                return self.detail(data["id"])
            if action == "mark":
                self._ensure_profiles()
                configured = self._profiles()
                extra = library.load(self.root)
                if data["game"] in configured:
                    extra = {**extra, **profile_store.games(configured)}
                return catalog.mark(
                    self.root, data["game"], data["day"], data["done"], extra=extra
                )
            if action == "kill":
                return self.kill_processes(data)
            if action in ("save", "delete"):
                return self.update(data, action == "delete")
            if action == "save_inputs":
                return self.save_inputs(data)
            if action == "import_profiles":
                return self.import_profiles(data)
            if action == "start":
                return self.start(data)
            if action in ("stop_queue", "pair"):
                return {}
            if action == "stop":
                for job in self.jobs.values():
                    if job["id"] and job["id"] == data["id"]:
                        job["cancel"].set()
                        return {}
                raise ValueError("任务已结束或已切换")
            if action == "shutdown":
                if self.busy:
                    raise ValueError("任务尚未结束，暂时无法关闭服务")
                self.closing = True
                return {}
        raise ValueError("未知操作")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_data(self, code, body, mime="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' blob:; frame-ancestors 'none'; "
            "object-src 'none'; base-uri 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def local(self):
        return self.headers.get("Host") == self.server.address

    def do_GET(self):
        if not self.local():
            return self.send_data(403, {})
        if self.path in STATIC:
            file = WEB / STATIC[self.path]
            return self.send_data(200, file.read_bytes(), STATIC_MIME[file.suffix])
        if self.path == "/health":
            return self.send_data(200, {"app": "GameDock"})
        if self.path == "/desktop-version":
            return self.send_data(200, {"app": "GameDock", "protocol": 1})
        match = re.fullmatch(r"/icons/([a-z0-9-]{1,32})\.png", self.path)
        if match:
            key = match[1]
            try:
                extra = library.load(self.server.panel.root).get(key) \
                    if library.ID.fullmatch(key) else None
                data = game_icons.icon_png(key, extra)
                if data:
                    return self.send_data(200, data, "image/png")
            except (ValueError, OSError):
                pass
            return self.send_data(200, (WEB / "logo.svg").read_bytes(), "image/svg+xml")
        return self.send_data(404, {})

    def do_POST(self):
        # 浏览器只允许本机面板同源调用，禁止跨站表单操作用户设备。
        if (self.path != "/api" or not self.local()
                or self.headers.get("Origin") != "http://" + self.server.address
                or self.headers.get("X-GameDock") != "1"
                or self.headers.get_content_type() != "application/json"):
            return self.send_data(403, {})
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n <= 524288:
                raise ValueError("请求大小无效")
            data = json.loads(self.rfile.read(n))
            if data["action"] == "image":
                body = self.server.panel.image(data["id"], data["frame"])
                return self.send_data(200, body, "image/png")
            result = self.server.panel.dispatch(data)
        except (ValueError, KeyError, TypeError, AttributeError, OSError, ControlError) as exc:
            return self.send_data(400, {"error": str(exc)})
        self.send_data(200, result)
        if data["action"] == "shutdown":
            threading.Thread(target=self.server.shutdown, daemon=True).start()


def serve(panel, port):
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.address = f"127.0.0.1:{httpd.server_port}"
    httpd.panel = panel
    return httpd


def main():
    parser = argparse.ArgumentParser(description="启动 GameDock 本机控制台")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    url = f"http://127.0.0.1:{PORT}"
    try:
        httpd = serve(Panel(), PORT)
    except OSError:
        with urlopen(url + "/health", timeout=2) as resp:
            if json.load(resp) != {"app": "GameDock"}:
                raise RuntimeError("控制台端口已占用")
        if not args.no_browser:
            webbrowser.open(url)
        return

    with httpd:
        if sys.stdout is not None:
            print(url, flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            with httpd.panel.lock:
                for job in httpd.panel.jobs.values():
                    job["cancel"].set()


if __name__ == "__main__":
    main()
