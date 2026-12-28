"""Profile 与 Panel 的离线集成测试。"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import catalog
import panel as panel_module
import profiles as profile_store
from lifecycle import CleanupResult
from panel import Panel
from runtime import Task


class ProfilePanelTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.game_dir = self.base / "game"
        self.tool_dir = self.base / "tool"
        self.game_dir.mkdir()
        self.tool_dir.mkdir()
        self.launcher = self.game_dir / "alpha.exe"
        self.launcher.write_bytes(b"")
        self.script_exe = Path(sys.executable)
        self.run_root = self.base / "run"
        self.lifecycle = Mock()
        self.lifecycle.snapshot.return_value = {}
        self.lifecycle.cleanup_rules.return_value = CleanupResult()

    def make_document(
        self,
        *,
        title="离线游戏",
        script_id="daily",
        script_title="离线脚本",
        code="print('READY 42')",
        run_with_game=False,
        standalone=True,
        args_extra=(),
        success=None,
        script_working_dir=None,
        cleanup=None,
        game_args=("--game",),
        game_working_dir=None,
        update=None,
    ):
        script = {
            "id": script_id,
            "title": script_title,
            "exe": str(self.script_exe),
            "args": ["-c", code, *args_extra],
            "timeout": 30,
            "run_with_game": run_with_game,
            "standalone": standalone,
            "background": False,
            "success": success if success is not None else [{"type": "exit_code", "codes": [0]}],
        }
        if script_working_dir is not None:
            script["working_dir"] = str(script_working_dir)
        if cleanup is not None:
            script["cleanup"] = cleanup
        if update is not None:
            script["update"] = update
        game = {"launcher": str(self.launcher), "args": list(game_args)}
        if game_working_dir is not None:
            game["working_dir"] = str(game_working_dir)
        return {
            "schema": 1,
            "profiles": [{
                "title": title,
                "description": "离线测试",
                "game": game,
                "scripts": [script],
            }],
        }

    def make_panel(self, tasks=None, lifecycle=None):
        return Panel(
            self.base / "targets.local.json",
            self.run_root,
            {} if tasks is None else tasks,
            lifecycle=lifecycle or self.lifecycle,
        )

    def save_document(self, document, panel=None):
        parsed = profile_store.parse_document(document)
        profile_store.save((panel or self.make_panel()).root, parsed)
        return next(iter(parsed.values()))

    def wait_idle(self, panel, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with panel.lock:
                if not panel.jobs:
                    return
            time.sleep(0.01)
        self.fail("Panel 任务未在限定时间内结束")

    def test_profiles_load_into_board_tasks_and_launch_options(self):
        document = self.make_document(
            run_with_game=True,
            game_args=("--game",),
            game_working_dir=self.game_dir,
            script_working_dir=self.tool_dir,
        )
        profile = self.save_document(document)
        task_id = profile_store.task_id(profile, profile.scripts[0])
        base_task = Task("Windows", lambda ctx: "base")
        panel = self.make_panel(tasks={"custom": base_task})

        state = panel.dispatch({"action": "state"})

        board_game = next(game for game in state["board"]["games"]
                          if game["id"] == profile.id)
        self.assertTrue(board_game["profile"])
        self.assertEqual(board_game["title"], "离线游戏")
        self.assertEqual([option["id"] for option in board_game["options"]],
                         ["clean", "both-daily", "script-daily"])
        self.assertEqual(board_game["options"][0]["paths"], [str(self.launcher)])
        self.assertEqual(board_game["options"][1]["paths"],
                         [str(self.launcher), str(self.script_exe)])
        self.assertEqual(board_game["options"][2]["paths"], [str(self.script_exe)])
        self.assertTrue(all(not option["missing"] for option in board_game["options"]))

        rows = {row["name"]: row for row in state["tasks"]}
        self.assertIs(panel.tasks["custom"], base_task)
        self.assertIn(task_id, rows)
        self.assertEqual(rows[task_id]["profile_id"], profile.id)
        self.assertEqual(rows[task_id]["script_id"], "daily")
        self.assertEqual(rows[task_id]["title"], "离线游戏 · 离线脚本")
        self.assertTrue(rows[task_id]["assistant"])
        self.assertEqual(rows[task_id]["options"], board_game["options"])
        self.assertEqual(state["queue_order"], list(panel_module.QUEUE_ORDER))

    def test_import_profiles_success_conflict_replace_errors_and_sync(self):
        panel = self.make_panel()
        document = self.make_document()
        profile = next(iter(profile_store.parse_document(document).values()))
        old_task = profile_store.task_id(profile, profile.scripts[0])

        result = panel.dispatch({"action": "import_profiles", "document": document})
        self.assertEqual(result["added"], [profile.id])
        self.assertEqual(result["replaced"], [])
        self.assertEqual(result["profiles"], 1)
        self.assertIn(old_task, panel.tasks)
        state = panel.dispatch({"action": "state"})
        self.assertIn(old_task, {row["name"] for row in state["tasks"]})

        with self.assertRaisesRegex(ValueError, "配置已存在"):
            panel.dispatch({"action": "import_profiles", "document": document})
        self.assertIn(old_task, panel.tasks)

        replacement = self.make_document(title="离线游戏新版", script_id="nightly")
        replaced = panel.dispatch({
            "action": "import_profiles",
            "document": replacement,
            "replace": True,
        })
        self.assertEqual(replaced["replaced"], [profile.id])
        replaced_profile = next(iter(profile_store.parse_document(replacement).values()))
        new_task = profile_store.task_id(replaced_profile, replaced_profile.scripts[0])
        self.assertNotIn(old_task, panel.tasks)
        self.assertIn(new_task, panel.tasks)
        state = panel.dispatch({"action": "state"})
        rows = {row["name"]: row for row in state["tasks"]}
        self.assertNotIn(old_task, rows)
        self.assertEqual(rows[new_task]["profile_id"], profile.id)
        self.assertEqual(rows[new_task]["script_id"], "nightly")

        profile_store.remove(panel.root, profile.id)
        self.assertTrue(panel.refresh_profiles())
        self.assertNotIn(new_task, panel.tasks)
        state = panel.dispatch({"action": "state"})
        self.assertNotIn(profile.id, {game["id"] for game in state["board"]["games"]})
        self.assertNotIn(new_task, {row["name"] for row in state["tasks"]})

        for invalid in ("not a dict", ["bad"], None):
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(ValueError, "请提供 profiles.json 文档"):
                    panel.dispatch({"action": "import_profiles", "document": invalid})
        with self.assertRaisesRegex(ValueError, "schema"):
            panel.dispatch({
                "action": "import_profiles",
                "document": {"schema": 2, "profiles": []},
            })

    def test_refresh_profiles_respects_busy_and_updates_removed_tasks(self):
        document = self.make_document(script_id="daily")
        profile = self.save_document(document)
        old_task = profile_store.task_id(profile, profile.scripts[0])
        panel = self.make_panel()
        self.assertTrue(panel.refresh_profiles())
        self.assertIn(old_task, panel.tasks)

        changed = self.make_document(script_id="nightly")
        profile_store.save(panel.root, profile_store.parse_document(changed))
        panel.jobs["busy"] = {"task": "placeholder"}
        self.assertFalse(panel.refresh_profiles())
        self.assertIn(old_task, panel.tasks)
        self.assertNotIn(
            f"p-{profile.id[5:13]}-nightly",
            panel.tasks,
        )

        panel.jobs.clear()
        self.assertTrue(panel.refresh_profiles())
        self.assertNotIn(old_task, panel.tasks)
        self.assertIn(f"p-{profile.id[5:13]}-nightly", panel.tasks)

    def test_profile_mark_updates_board(self):
        document = self.make_document()
        profile = self.save_document(document)
        panel = self.make_panel()
        state = panel.dispatch({"action": "state"})
        day = state["board"]["day"]

        marked = panel.dispatch({
            "action": "mark",
            "game": profile.id,
            "day": day,
            "done": True,
        })
        self.assertEqual(marked, {"game": profile.id, "day": day, "done": True})
        state = panel.dispatch({"action": "state"})
        row = next(game for game in state["board"]["games"] if game["id"] == profile.id)
        self.assertTrue(row["marked"])

        unmarked = panel.dispatch({
            "action": "mark",
            "game": profile.id,
            "day": day,
            "done": False,
        })
        self.assertEqual(unmarked, {"game": profile.id, "day": day, "done": False})
        state = panel.dispatch({"action": "state"})
        row = next(game for game in state["board"]["games"] if game["id"] == profile.id)
        self.assertFalse(row["marked"])

    def test_profile_launch_options_call_open_program_in_order(self):
        document = self.make_document(
            run_with_game=True,
            standalone=True,
            game_args=("--game-arg",),
            game_working_dir=self.game_dir,
            script_working_dir=self.tool_dir,
        )
        profile = self.save_document(document)
        panel = self.make_panel()
        panel.dispatch({"action": "state"})

        expected_calls = {
            "clean": [
                (self.launcher, ("--game-arg",), {"cwd": self.game_dir}),
            ],
            "both-daily": [
                (self.launcher, ("--game-arg",), {"cwd": self.game_dir}),
                (self.script_exe, ("-c", "print('READY 42')"), {"cwd": self.tool_dir}),
            ],
            "script-daily": [
                (self.script_exe, ("-c", "print('READY 42')"), {"cwd": self.tool_dir}),
            ],
        }
        for choice, expected in expected_calls.items():
            with self.subTest(choice=choice):
                calls = []
                with patch.object(
                    catalog,
                    "open_program",
                    side_effect=lambda path, *args, **kwargs: calls.append((path, args, kwargs)),
                ):
                    reply = panel.dispatch({
                        "action": "start",
                        "mode": "launch",
                        "game": profile.id,
                        "choice": choice,
                        "execute": True,
                    })
                    self.assertEqual(reply, {"started": True})
                    self.wait_idle(panel)
                self.assertEqual(calls, expected)

    def test_profile_script_runs_with_rules_and_profile_cleanup(self):
        code = "print('READY 42')"
        success = [
            {"type": "exit_code", "codes": [0]},
            {"type": "output", "contains": "READY 42"},
            {"type": "output", "regex": r"READY\s+\d+"},
        ]
        document = self.make_document(
            code=code,
            success=success,
            script_working_dir=self.tool_dir,
        )
        profile = self.save_document(document)
        task_id = profile_store.task_id(profile, profile.scripts[0])
        self.lifecycle.cleanup_rules.return_value = CleanupResult(
            terminated=[{"pid": 4321, "path": str(self.tool_dir / "cleanup.exe")}],
        )
        panel = self.make_panel()

        reply = panel.dispatch({
            "action": "start",
            "mode": "run",
            "task": task_id,
            "target": "Windows",
            "execute": True,
        })
        self.assertEqual(reply, {"started": True})
        self.wait_idle(panel)

        state = panel.dispatch({"action": "state"})
        record = state["records"][0]
        self.assertEqual(record["task"], task_id)
        self.assertEqual(record["status"], "done")
        self.assertEqual(state["counts"]["done"], 1)
        report_path = panel.root / record["id"] / "report.json"
        report = json.loads(report_path.read_text(encoding="utf-8"))
        evidence = report["evidence"]
        self.assertEqual(evidence["profile_id"], profile.id)
        self.assertEqual(evidence["script_id"], "daily")
        self.assertEqual(evidence["exit_code"], 0)
        self.assertEqual(evidence["command"], [str(self.script_exe), "-c", code])
        self.assertEqual(evidence["cwd"], str(self.tool_dir))
        self.assertEqual(len(evidence["rule_results"]), 3)
        self.assertEqual([item["type"] for item in evidence["rule_results"]],
                         ["exit_code", "output", "output"])
        self.assertTrue(all(item["ok"] for item in evidence["rule_results"]))
        output_log = (panel.root / record["id"] / "script-output.log").read_text(encoding="utf-8")
        self.assertIn("READY 42", output_log)

        self.lifecycle.snapshot.assert_called_once_with()
        self.lifecycle.cleanup_rules.assert_called_once()
        cleanup_args, cleanup_kwargs = self.lifecycle.cleanup_rules.call_args
        rules, baseline = cleanup_args
        self.assertEqual(baseline, {})
        self.assertEqual(rules, profile_store.task_rules(panel.root, task_id))
        self.assertTrue(callable(cleanup_kwargs["log"]))
        self.lifecycle.cleanup.assert_not_called()
        self.lifecycle.cleanup_game.assert_not_called()

    def test_busy_state_keeps_loaded_profile_tasks_when_manifest_changes(self):
        document = self.make_document(script_id="daily")
        profile = self.save_document(document)
        task_id = profile_store.task_id(profile, profile.scripts[0])
        panel = self.make_panel()
        panel.dispatch({"action": "state"})
        old_task = panel.tasks[task_id]

        entered = threading.Event()
        release = threading.Event()
        original_execute = panel_module.execute

        def blocking_execute(*args, **kwargs):
            entered.set()
            release.wait(5)
            return original_execute(*args, **kwargs)

        try:
            with patch.object(panel_module, "execute", side_effect=blocking_execute):
                reply = panel.dispatch({
                    "action": "start",
                    "mode": "run",
                    "task": task_id,
                    "target": "Windows",
                    "execute": True,
                })
                self.assertEqual(reply, {"started": True})
                self.assertTrue(entered.wait(5))
                self.assertTrue(panel.busy)
                manifest = panel.root / "profiles.json"
                manifest.unlink()
                panel.refresh_profiles()
                state = panel.dispatch({"action": "state"})
                self.assertIs(panel.tasks[task_id], old_task)
                self.assertIn(task_id, {row["name"] for row in state["tasks"]})
                manifest.write_text("{bad", encoding="utf-8")
                state = panel.dispatch({"action": "state"})
                self.assertIs(panel.tasks[task_id], old_task)
                self.assertIn(task_id, {row["name"] for row in state["tasks"]})
                self.assertIn(profile.id, {game["id"] for game in state["board"]["games"]})
                release.set()
            self.wait_idle(panel)
        finally:
            release.set()
            self.wait_idle(panel)

    def test_busy_profile_cleanup_uses_startup_rule_snapshot(self):
        update_exe = self.tool_dir / "snapshot-updater.exe"
        update_exe.write_bytes(b"")
        document = self.make_document(
            update={"exe": str(update_exe), "args": ["--update"]},
        )
        profile = self.save_document(document)
        task_id = profile_store.task_id(profile, profile.scripts[0])
        panel = self.make_panel()
        panel.dispatch({"action": "state"})
        old_rule = profile_store.rules_for(profile, profile.scripts[0])
        entered = threading.Event()
        release = threading.Event()

        def blocking_snapshot():
            entered.set()
            release.wait(5)
            return {}

        self.lifecycle.snapshot.side_effect = blocking_snapshot
        try:
            reply = panel.dispatch({
                "action": "start",
                "mode": "run",
                "task": task_id,
                "target": "Windows",
                "execute": True,
            })
            self.assertEqual(reply, {"started": True})
            self.assertTrue(entered.wait(5))
            replacement = self.make_document(script_id="nightly")
            profile_store.save(panel.root, profile_store.parse_document(replacement))
            panel.dispatch({"action": "state"})
            self.assertIn(task_id, panel.tasks)
            release.set()
            self.wait_idle(panel)
        finally:
            release.set()
            self.wait_idle(panel)

        self.lifecycle.cleanup_rules.assert_called_once()
        rules, baseline = self.lifecycle.cleanup_rules.call_args.args
        self.assertEqual(rules, old_rule)
        self.assertEqual(baseline, {})
        self.assertTrue(rules[0].matches(update_exe))

    def test_profile_update_enables_auto_cleanup_with_update_exe_rule(self):
        shell = Path(os.environ.get("ComSpec", r"C:\Windows\System32\cmd.exe"))
        if not shell.is_file():
            self.skipTest("需要可执行的更新程序用于自动清理测试")
        update_exe = self.tool_dir / "updater.exe"
        shutil.copy2(shell, update_exe)
        document = self.make_document(
            update={"exe": str(update_exe), "args": ["/c", "exit 0"]},
        )
        profile = self.save_document(document)
        task_id = profile_store.task_id(profile, profile.scripts[0])
        panel = self.make_panel()
        panel.dispatch({"action": "state"})

        reply = panel.dispatch({
            "action": "start",
            "mode": "update",
            "task": task_id,
            "target": "Windows",
            "execute": True,
        })
        self.assertEqual(reply, {"started": True})
        self.wait_idle(panel)

        self.lifecycle.snapshot.assert_called_once()
        self.lifecycle.cleanup_rules.assert_called_once()
        rules, baseline = self.lifecycle.cleanup_rules.call_args.args
        self.assertEqual(baseline, {})
        self.assertTrue(rules[0].matches(update_exe))
        self.assertTrue(rules[0].matches(profile.launcher))
        self.assertTrue(rules[0].matches(profile.scripts[0].exe))

    def test_profile_preflight_checks_update_working_dir(self):
        missing_dir = self.base / "missing-update-dir"
        update_exe = self.tool_dir / "update.exe"
        update_exe.write_bytes(b"")
        document = self.make_document(
            update={"exe": str(update_exe), "args": ["--update"],
                    "working_dir": str(missing_dir)},
        )
        profile = self.save_document(document)
        task_id = profile_store.task_id(profile, profile.scripts[0])
        panel = self.make_panel()
        panel.dispatch({"action": "state"})

        reply = panel.dispatch({
            "action": "start",
            "mode": "preflight",
            "task": task_id,
            "target": "Windows",
        })
        self.assertEqual(reply, {"started": True})
        self.wait_idle(panel)
        state = panel.dispatch({"action": "state"})
        record = state["records"][0]
        self.assertTrue(record["preflight"])
        self.assertEqual(record["status"], "failed")
        self.assertIn("missing-update-dir", record["reason"])
        self.lifecycle.snapshot.assert_not_called()
        self.lifecycle.cleanup_rules.assert_not_called()

        document = self.make_document(
            update={"exe": str(update_exe), "args": ["--update"],
                    "working_dir": str(self.base)},
        )
        profile = self.save_document(document)
        task_id = profile_store.task_id(profile, profile.scripts[0])
        self.assertTrue(panel.refresh_profiles())
        reply = panel.dispatch({
            "action": "start",
            "mode": "preflight",
            "task": task_id,
            "target": "Windows",
        })
        self.assertEqual(reply, {"started": True})
        self.wait_idle(panel)
        state = panel.dispatch({"action": "state"})
        record = next(item for item in state["records"]
                      if item["preflight"] and item["status"] == "done")
        self.assertTrue(record["preflight"])
        self.assertNotIn("update_pid", record["evidence"])

    def test_profile_update_start_failure_does_not_cleanup(self):
        missing_dir = self.base / "missing-update-dir"
        update_exe = self.tool_dir / "update.exe"
        update_exe.write_bytes(b"")
        document = self.make_document(
            update={"exe": str(update_exe), "args": ["--update"],
                    "working_dir": str(missing_dir)},
        )
        profile = self.save_document(document)
        task_id = profile_store.task_id(profile, profile.scripts[0])
        panel = self.make_panel()
        panel.dispatch({"action": "state"})

        reply = panel.dispatch({
            "action": "start",
            "mode": "update",
            "task": task_id,
            "target": "Windows",
            "execute": True,
        })
        self.assertEqual(reply, {"started": True})
        self.wait_idle(panel)
        state = panel.dispatch({"action": "state"})
        record = state["records"][0]
        self.assertTrue(record["update_only"])
        self.assertEqual(record["status"], "failed")
        self.assertIn("找不到工作目录", record["reason"])
        self.assertIn("missing-update-dir", record["reason"])
        self.assertNotIn("NotADirectoryError", record["reason"])
        self.assertNotIn("update_pid", record["evidence"])
        self.assertNotIn("update_command", record["evidence"])
        self.lifecycle.snapshot.assert_called_once_with()
        self.lifecycle.cleanup_rules.assert_not_called()

    def test_builtin_update_keeps_existing_auto_cleanup_behavior(self):
        builtin = panel_module.AssistantTask(
            title="内置更新", target="Windows", background=False,
            description="内置", action=lambda ctx: "ok", timeout=30,
            update=lambda ctx: "updated",
        )
        panel = self.make_panel(tasks={"builtin_update": builtin})
        panel.dispatch({"action": "state"})
        reply = panel.dispatch({
            "action": "start",
            "mode": "update",
            "task": "builtin_update",
            "target": "Windows",
            "execute": True,
        })
        self.assertEqual(reply, {"started": True})
        self.wait_idle(panel)
        self.lifecycle.snapshot.assert_not_called()
        self.lifecycle.cleanup.assert_not_called()
        self.lifecycle.cleanup_rules.assert_not_called()

    def test_kill_processes_uses_profile_game_rules(self):
        cleanup = {
            "roots": [str(self.tool_dir)],
            "files": [str(self.launcher)],
            "patterns": [{"dir": str(self.tool_dir), "glob": "*.tmp"}],
        }
        document = self.make_document(cleanup=cleanup)
        profile = self.save_document(document)
        self.lifecycle.cleanup_rules.return_value = CleanupResult(
            terminated=[{"pid": 99, "path": str(self.launcher)}],
        )
        panel = self.make_panel()
        panel.dispatch({"action": "state"})

        reply = panel.dispatch({"action": "kill", "game": profile.id})

        self.assertTrue(reply["ok"])
        self.assertEqual(reply["terminated"], [{"pid": 99, "path": str(self.launcher)}])
        self.assertEqual(reply["message"], "已结束 1 个相关进程")
        self.lifecycle.cleanup_rules.assert_called_once()
        cleanup_args, cleanup_kwargs = self.lifecycle.cleanup_rules.call_args
        self.assertEqual(len(cleanup_args), 1)
        self.assertEqual(cleanup_kwargs, {"baseline": {}})
        self.assertEqual(
            cleanup_args[0],
            profile_store.game_rules(panel.root, profile.id),
        )
        self.lifecycle.cleanup_game.assert_not_called()

    def test_dynamic_tasks_survive_state_refresh_and_profile_collisions(self):
        document = self.make_document()
        profile = self.save_document(document)
        task_id = profile_store.task_id(profile, profile.scripts[0])
        dynamic = Task("Windows", lambda ctx: "dynamic")
        base = Task("Windows", lambda ctx: "base")
        panel = self.make_panel(tasks={"custom": base})
        panel.tasks["dynamic_task"] = dynamic

        state = panel.dispatch({"action": "state"})
        rows = {row["name"]: row for row in state["tasks"]}
        self.assertIs(panel.tasks["dynamic_task"], dynamic)
        self.assertIn("dynamic_task", rows)
        self.assertIn(task_id, panel.tasks)

        self.assertTrue(panel.refresh_profiles())
        self.assertIs(panel.tasks["dynamic_task"], dynamic)
        self.assertIn(task_id, panel.tasks)

        collision_panel = self.make_panel(tasks={})
        collision_dynamic = Task("Windows", lambda ctx: "dynamic collision")
        collision_panel.tasks[task_id] = collision_dynamic
        self.assertTrue(collision_panel.refresh_profiles())
        self.assertIs(collision_panel.tasks[task_id], collision_dynamic)

        base_panel = self.make_panel(tasks={task_id: base})
        self.assertTrue(base_panel.refresh_profiles())
        self.assertIs(base_panel.tasks[task_id], base)
        self.assertNotIn(task_id, base_panel.profile_tasks)


if __name__ == "__main__":
    unittest.main()
