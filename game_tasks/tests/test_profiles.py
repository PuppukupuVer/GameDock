"""自选游戏/脚本清单的离线测试，不启动真实游戏或界面。"""
from __future__ import annotations

import importlib.util
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Event, Lock
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import catalog
import library
import profiles
from controllers import ControlError, Deadline
from controllers.base import TaskCancelled
from runtime import AssistantContext

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parent
CLI = HERE / "profile_cli.py"
PYTHON = Path(sys.executable)


def make_script(exe, **overrides):
    script = {
        "id": "daily",
        "title": "日常脚本",
        "exe": str(exe),
        "run_with_game": False,
    }
    script.update(overrides)
    return script


def make_doc(launcher=r"C:\Games\Example\Alpha\alpha.exe", scripts=None, **overrides):
    profile = {
        "title": "阿尔法",
        "description": "测试游戏",
        "game": {"launcher": launcher},
        "scripts": scripts if scripts is not None else [],
    }
    profile.update(overrides)
    return {"schema": 1, "profiles": [profile]}


def make_ctx(folder, *, timeout=20, preflight=False, clock=None):
    return AssistantContext(
        clock or Deadline(timeout),
        lambda message: None,
        Event(),
        {},
        preflight,
        Path(folder),
        "front",
    )


class ValidationTests(unittest.TestCase):
    def test_parse_normal_and_auto_id(self):
        doc = make_doc(
            scripts=[make_script(r"C:\Tools\Example\run.exe", args=["--one", "two"],
                                 background=True, pre_delay=1.5)],
            description="",
        )
        parsed = profiles.parse_document(doc)
        expected_id = library.game_id(Path(r"C:\Games\Example\Alpha\alpha.exe"))
        self.assertEqual(list(parsed), [expected_id])
        profile = parsed[expected_id]
        self.assertEqual(profile.title, "阿尔法")
        self.assertEqual(profile.description, "")
        self.assertEqual(profile.scripts[0].timeout, 1800)
        self.assertEqual(profile.scripts[0].success, ({"type": "exit_code", "codes": [0]},))
        self.assertTrue(profile.scripts[0].run_with_game is False)
        self.assertTrue(profile.scripts[0].background)

    def test_explicit_id_must_match_launcher(self):
        launcher = r"C:\Games\Example\Alpha\alpha.exe"
        expected = library.game_id(Path(launcher))
        parsed = profiles.parse_document(make_doc(launcher=launcher, id=expected))
        self.assertIn(expected, parsed)
        with self.assertRaises(ValueError):
            profiles.parse_document(make_doc(launcher=launcher, id="user-0000000000000000"))
        with self.assertRaises(ValueError):
            profiles.parse_document(make_doc(launcher=launcher, id="bad"))

    def test_duplicate_ids_titles_scripts(self):
        first = make_doc(launcher=r"C:\Games\Example\A\a.exe", title="甲")
        with self.assertRaises(ValueError):
            profiles.parse_document({"schema": 1, "profiles": [
                first["profiles"][0],
                dict(first["profiles"][0], title="乙"),
            ]})
        with self.assertRaises(ValueError):
            profiles.parse_document({"schema": 1, "profiles": [
                first["profiles"][0],
                make_doc(launcher=r"C:\Games\Example\B\b.exe", title="甲")["profiles"][0],
            ]})
        scripts = [
            make_script(r"C:\Tools\Example\a.exe", id="same", title="一"),
            make_script(r"C:\Tools\Example\b.exe", id="same", title="二"),
        ]
        with self.assertRaises(ValueError):
            profiles.parse_document(make_doc(scripts=scripts))
        scripts = [
            make_script(r"C:\Tools\Example\a.exe", id="one", title="同名"),
            make_script(r"C:\Tools\Example\b.exe", id="two", title="同名"),
        ]
        with self.assertRaises(ValueError):
            profiles.parse_document(make_doc(scripts=scripts))

    def test_schema_limits_and_unknown_fields(self):
        for bad in (
            {"schema": 2, "profiles": []},
            {"schema": True, "profiles": []},
            {"schema": 1, "profiles": {}},
            {"schema": 1, "profiles": [], "extra": 1},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                profiles.parse_document(bad)
        too_many_profiles = []
        for index in range(65):
            too_many_profiles.append(
                make_doc(launcher=rf"C:\Games\Example\G{index}\game.exe", title=f"游戏{index}")["profiles"][0]
            )
        with self.assertRaises(ValueError):
            profiles.parse_document({"schema": 1, "profiles": too_many_profiles})
        too_many_scripts = [
            make_script(rf"C:\Tools\Example\s{index}.exe", id=f"s{index}", title=f"脚本{index}")
            for index in range(17)
        ]
        with self.assertRaises(ValueError):
            profiles.parse_document(make_doc(scripts=too_many_scripts))
        with self.assertRaises(ValueError):
            profiles.parse_document(make_doc(scripts=[make_script(r"C:\Tools\Example\a.exe", unknown=1)]))

    def test_invalid_paths(self):
        bad_launchers = [
            "relative\\game.exe",
            r"\\server\share\game.exe",
            r"//server/share/game.exe",
            r"C:\Games\Example\..\game.exe",
            r"C:\Games\Example\game.txt",
            "C:\\Games\\Example\\bad\x00.exe",
        ]
        for launcher in bad_launchers:
            with self.subTest(launcher=launcher), self.assertRaises(ValueError):
                profiles.parse_document(make_doc(launcher=launcher))
        for exe in bad_launchers:
            with self.subTest(exe=exe), self.assertRaises(ValueError):
                profiles.parse_document(make_doc(scripts=[make_script(exe)]))
        for directory in ("relative", r"\\server\share", r"C:\Games\Example\..\work"):
            with self.subTest(directory=directory), self.assertRaises(ValueError):
                profiles.parse_document(make_doc(scripts=[
                    make_script(r"C:\Tools\Example\a.exe", working_dir=directory)
                ]))

    def test_invalid_args_timeouts_and_bools(self):
        bad_args = [
            "--single",
            [1],
            ["bad\x00arg"],
            ["x" * 1025],
            ["x"] * 33,
        ]
        for args in bad_args:
            with self.subTest(args=args), self.assertRaises(ValueError):
                profiles.parse_document(make_doc(scripts=[make_script(r"C:\Tools\Example\a.exe", args=args)]))
        for timeout in (True, False, 0, 86401, math.nan, math.inf, "10"):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                profiles.parse_document(make_doc(scripts=[
                    make_script(r"C:\Tools\Example\a.exe", timeout=timeout)
                ]))
        for delay in (-1, 61, True, math.inf):
            with self.subTest(delay=delay), self.assertRaises(ValueError):
                profiles.parse_document(make_doc(scripts=[
                    make_script(r"C:\Tools\Example\a.exe", pre_delay=delay)
                ]))
        with self.assertRaises(ValueError):
            profiles.parse_document(make_doc(scripts=[
                make_script(r"C:\Tools\Example\a.exe", background=1)
            ]))

    def test_invalid_success_rules(self):
        bad_success = [
            [],
            [{"type": "unknown"}],
            [{"type": "output", "regex": "["}],
            [{"type": "output"}],
            [{"type": "exit_code", "codes": []}],
            [{"type": "exit_code", "codes": [True]}],
            [{"type": "file", "path": "../escape.txt", "exists": True}],
            [{"type": "file", "path": "result.txt"}],
            [{"type": "file", "path": "result.txt", "exists": True}],
            [{"type": "json", "path": "a.json", "pointer": "bad"}],
            [{"type": "json", "path": "a.json", "pointer": "/x", "in": []}],
            [{"type": "log", "path": "logs/*.log"}],
            [{"type": "all", "rules": []}],
            [{"type": "all", "rules": [{"type": "all", "rules": [
                {"type": "all", "rules": [{"type": "all", "rules": [
                    {"type": "exit_code"}
                ]}]}
            ]}]}],
        ]
        for success in bad_success:
            with self.subTest(success=success), self.assertRaises(ValueError):
                profiles.parse_document(make_doc(scripts=[
                    make_script(r"C:\Tools\Example\a.exe", success=success)
                ]))
        nested = {"type": "all", "rules": [{"type": "any", "rules": [
            {"type": "all", "rules": [{"type": "output", "contains": "ok"}]}
        ]}]}
        profiles.parse_document(make_doc(scripts=[make_script(r"C:\Tools\Example\a.exe", success=[nested])]))
        profiles.parse_document(make_doc(scripts=[make_script(
            r"C:\Tools\Example\a.exe",
            success=[
                {"type": "file", "path": "result.txt", "exists": False},
                {"type": "json", "path": "state.json", "pointer": "/x", "exists": False},
            ],
        )]))

    def test_invalid_cleanup_and_dangerous_roots(self):
        bad_roots = [
            "C:\\",
            r"C:\Windows",
            r"C:\Program Files",
            r"C:\Program Files (x86)",
            r"C:\Users",
            str(Path.home()),
            r"\\server\share\game",
        ]
        for root in bad_roots:
            with self.subTest(root=root), self.assertRaises(ValueError):
                profiles.parse_document(make_doc(scripts=[
                    make_script(r"C:\Tools\Example\a.exe", cleanup={"roots": [root]})
                ]))
        for pattern in (
            {"dir": r"C:\Games\Example\Alpha", "glob": "**/*.exe"},
            {"dir": r"C:\Games\Example\Alpha", "glob": ""},
            {"dir": r"C:\Games\Example\Alpha", "glob": "x" * 65},
            {"dir": r"C:\Windows", "glob": "*.exe"},
        ):
            with self.subTest(pattern=pattern), self.assertRaises(ValueError):
                profiles.parse_document(make_doc(scripts=[
                    make_script(r"C:\Tools\Example\a.exe", cleanup={"patterns": [pattern]})
                ]))
        good = profiles.parse_document(make_doc(scripts=[make_script(
            r"C:\Tools\Example\a.exe",
            cleanup={
                "roots": [r"C:\Games\Example\Alpha"],
                "files": [r"C:\Tools\Example\cleanup.exe"],
                "patterns": [{"dir": r"C:\Games\Example\Alpha", "glob": "*.exe"}],
            },
        )]))
        self.assertEqual(len(next(iter(good.values())).scripts[0].cleanup.roots), 1)

    def test_update_validation(self):
        bad_updates = [
            {},
            {"exe": "relative.exe"},
            {"exe": r"C:\Tools\Example\up.exe", "timeout": 0},
            {"exe": r"C:\Tools\Example\up.exe", "success_codes": []},
            {"exe": r"C:\Tools\Example\up.exe", "success_codes": [True]},
            {"exe": r"C:\Tools\Example\up.exe", "args": ["x" * 1025]},
        ]
        for update in bad_updates:
            with self.subTest(update=update), self.assertRaises(ValueError):
                profiles.parse_document(make_doc(scripts=[
                    make_script(r"C:\Tools\Example\a.exe", update=update)
                ]))
        parsed = profiles.parse_document(make_doc(scripts=[make_script(
            r"C:\Tools\Example\a.exe", update={"exe": r"C:\Tools\Example\up.exe"}
        )]))
        update = next(iter(parsed.values())).scripts[0].update
        self.assertEqual(update.timeout, 600)
        self.assertEqual(update.success_codes, (0,))

    def test_global_task_id_collision(self):
        doc = {"schema": 1, "profiles": [
            make_doc(launcher=r"C:\Games\Example\A\a.exe", title="甲",
                     scripts=[make_script(r"C:\Tools\Example\a.exe")])["profiles"][0],
            make_doc(launcher=r"C:\Games\Example\B\b.exe", title="乙",
                     scripts=[make_script(r"C:\Tools\Example\b.exe")])["profiles"][0],
        ]}
        with patch.object(
            profiles.library, "game_id",
            side_effect=["user-0123456789abcdef", "user-01234567fedcba99"],
        ):
            with self.assertRaises(ValueError):
                profiles.parse_document(doc)

    def test_load_check_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            game_dir = root / "game"
            tools_dir = root / "tools"
            game_dir.mkdir()
            tools_dir.mkdir()
            launcher = game_dir / "launch.exe"
            script_exe = tools_dir / "run.exe"
            updater = tools_dir / "update.exe"
            launcher.write_bytes(b"")
            script_exe.write_bytes(b"")
            updater.write_bytes(b"")
            doc = make_doc(
                launcher=str(launcher),
                scripts=[make_script(
                    script_exe, working_dir=str(game_dir),
                    update={"exe": str(updater)},
                    cleanup={
                        "roots": [str(game_dir)],
                        "patterns": [{"dir": str(tools_dir), "glob": "*.exe"}],
                    },
                )],
            )
            profiles.save(root, profiles.parse_document(doc))
            loaded = profiles.load(root, check_files=True)
            self.assertEqual(len(loaded), 1)
            updater.unlink()
            with self.assertRaises(ValueError):
                profiles.load(root, check_files=True)
            self.assertEqual(len(profiles.load(root)), 1)

    def test_load_missing_and_oversized(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(profiles.load(root), {})
            (root / "profiles.json").write_bytes(b" " * (profiles.MAX_FILE_BYTES + 1))
            with self.assertRaises(ValueError):
                profiles.load(root)
            (root / "profiles.json").write_text("{bad", encoding="utf-8")
            with self.assertRaises(ValueError):
                profiles.load(root)


class CatalogIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.doc = make_doc(
            scripts=[
                make_script(
                    r"C:\Tools\Example\one.exe", id="one", title="脚本一",
                    background=True, timeout=120, run_with_game=True,
                    update={"exe": r"C:\Tools\Example\up.exe"},
                ),
                make_script(
                    r"C:\Tools\Example\two.exe", id="two", title="脚本二",
                    run_with_game=True, standalone=False,
                ),
            ],
        )
        self.profile = next(iter(profiles.parse_document(self.doc).values()))

    def test_games_tasks_and_launch_options(self):
        mapped = profiles.games({self.profile.id: self.profile})
        game = mapped[self.profile.id]
        self.assertIsInstance(game, catalog.Game)
        self.assertEqual(game.title, "阿尔法")
        self.assertEqual(game.detail, "测试游戏")
        generated = profiles.tasks({self.profile.id: self.profile})
        first_id = f"p-{self.profile.id[5:13]}-one"
        second_id = f"p-{self.profile.id[5:13]}-two"
        self.assertEqual(set(generated), {first_id, second_id})
        self.assertEqual(generated[first_id].title, "阿尔法 · 脚本一")
        self.assertTrue(generated[first_id].background)
        self.assertEqual(generated[first_id].timeout, 120)
        self.assertIsNotNone(generated[first_id].update)
        self.assertIsNone(generated[second_id].update)
        options = profiles.launch_options(self.profile)
        self.assertEqual(
            [item["id"] for item in options],
            ["clean", "both-one", "script-one", "both-two"],
        )
        self.assertEqual(options[0]["label"], "仅启动游戏")
        self.assertEqual(options[1]["label"], "游戏 + 脚本一")
        self.assertEqual(options[2]["label"], "仅运行 脚本一")
        self.assertEqual(options[0]["missing"], ["alpha.exe"])
        self.assertEqual(options[1]["missing"], ["alpha.exe", "one.exe"])

    def test_launch_task_validates_and_starts_in_order(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            launcher = root / "game.exe"
            script_exe = root / "tool.exe"
            launcher.write_bytes(b"")
            script_exe.write_bytes(b"")
            profile = next(iter(profiles.parse_document(make_doc(
                launcher=str(launcher),
                scripts=[make_script(
                    script_exe, run_with_game=True, standalone=True,
                    args=["--flag"], working_dir=str(root),
                )],
                game={"launcher": str(launcher), "args": ["--game"],
                      "working_dir": str(root)},
            )).values()))
            with self.assertRaises(ValueError):
                profiles.launch_task(profile.id, "bad", profile)
            task = profiles.launch_task(profile.id, "both-daily", profile)
            self.assertEqual(task.title, "阿尔法 · 启动")
            self.assertEqual(task.timeout, 45)
            ctx = make_ctx(root / "report")
            calls = []
            with patch.object(catalog, "open_program",
                              side_effect=lambda path, *args, **kw: calls.append((path, args, kw))):
                result = task.action(ctx)
            self.assertEqual(
                calls,
                [(launcher, ("--game",), {"cwd": root}),
                 (script_exe, ("--flag",), {"cwd": root})],
            )
            self.assertIn("未执行日常", result)
            self.assertEqual(ctx.evidence["profile_id"], profile.id)
            self.assertTrue(ctx.evidence["launch_only"])
            script_exe.unlink()
            with self.assertRaises(ControlError):
                profiles.launch_task(profile.id, "both-daily", profile)


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.folder = self.root / "report"

    def make_profile(self, code, *, args_extra=(), success=None, timeout=20,
                     working_dir=None, update=None, run_with_game=False,
                     game_working_dir=None):
        script = make_script(
            PYTHON,
            args=["-c", code, *args_extra],
            run_with_game=run_with_game,
            timeout=timeout,
        )
        if success is not None:
            script["success"] = success
        if working_dir is not None:
            script["working_dir"] = str(working_dir)
        if update is not None:
            script["update"] = update
        doc = make_doc(scripts=[script])
        if game_working_dir is not None:
            doc["profiles"][0]["game"]["working_dir"] = str(game_working_dir)
        profile = next(iter(profiles.parse_document(doc).values()))
        return profile, profile.scripts[0]

    def test_exit_code_success_and_failure(self):
        profile, script = self.make_profile("import sys; print('ok'); sys.exit(0)")
        ctx = make_ctx(self.folder)
        result = profiles.run_script(profile, script, ctx)
        self.assertEqual(result, "阿尔法 · 日常脚本 完成（1 条规则通过）")
        self.assertEqual(ctx.evidence["exit_code"], 0)
        self.assertTrue(ctx.evidence["rule_results"][0]["ok"])
        self.assertTrue((self.folder / "script-output.log").is_file())
        profile, script = self.make_profile(
            "import sys; print('bad'); sys.exit(7)",
            success=[{"type": "exit_code", "codes": [0]}],
        )
        ctx = make_ctx(self.folder / "failure")
        with self.assertRaises(ControlError) as caught:
            profiles.run_script(profile, script, ctx)
        self.assertIn("完成条件未满足", str(caught.exception))
        self.assertEqual(ctx.evidence["exit_code"], 7)
        self.assertFalse(ctx.evidence["rule_results"][0]["ok"])

    def test_output_contains_and_regex(self):
        profile, script = self.make_profile(
            "print('READY 42')",
            success=[
                {"type": "output", "contains": "READY"},
                {"type": "output", "regex": r"READY\s+\d+"},
            ],
        )
        ctx = make_ctx(self.folder)
        result = profiles.run_script(profile, script, ctx)
        self.assertIn("2 条规则通过", result)
        self.assertTrue(all(item["ok"] for item in ctx.evidence["rule_results"]))

    def test_file_since_start_and_all_any(self):
        result_file = self.root / "result.txt"
        result_file.write_text("old\n", encoding="utf-8")
        code = (
            "from pathlib import Path; "
            f"p=Path({str(result_file)!r}); "
            "p.open('a', encoding='utf-8').write('NEW_VALUE\\n'); "
            "print('done')"
        )
        success = [
            {"type": "all", "rules": [
                {"type": "file", "path": "result.txt", "contains": "NEW_VALUE",
                 "since_start": True},
                {"type": "file", "path": "result.txt", "regex": r"^NEW_", "since_start": True},
            ]},
            {"type": "any", "rules": [
                {"type": "exit_code", "codes": [9]},
                {"type": "output", "contains": "done"},
            ]},
        ]
        profile, script = self.make_profile(code, success=success, working_dir=self.root)
        ctx = make_ctx(self.folder)
        profiles.run_script(profile, script, ctx)
        self.assertTrue(all(item["ok"] for item in ctx.evidence["rule_results"]))
        self.assertEqual(len(ctx.evidence["rule_results"][0]["results"]), 2)

    def test_json_pointer_equals_and_in(self):
        data_file = self.root / "state.json"
        code = (
            "import json; from pathlib import Path; "
            f"Path({str(data_file)!r}).write_text("
            "json.dumps({'result': {'ok': True, 'code': 7}}), encoding='utf-8')"
        )
        success = [
            {"type": "json", "path": "state.json", "pointer": "/result/ok", "equals": True},
            {"type": "json", "path": "state.json", "pointer": "/result/code", "in": [6, 7]},
            {"type": "json", "path": "state.json", "pointer": "", "regex": r'"code":7'},
        ]
        profile, script = self.make_profile(code, success=success, working_dir=self.root)
        ctx = make_ctx(self.folder)
        profiles.run_script(profile, script, ctx)
        self.assertTrue(all(item["ok"] for item in ctx.evidence["rule_results"]))

    def test_log_since_start_and_glob(self):
        log_dir = self.root / "logs"
        log_dir.mkdir()
        log_file = log_dir / "game.log"
        log_file.write_text("OLD_LINE\n", encoding="utf-8")
        code = (
            "from pathlib import Path; "
            f"p=Path({str(log_file)!r}); "
            "p.open('a', encoding='utf-8').write('NEW_OK\\n')"
        )
        success = [{
            "type": "log", "path": "logs/*.log", "since_start": True,
            "contains": "NEW_OK", "regex": r"^NEW_OK\s*$",
        }]
        profile, script = self.make_profile(code, success=success, working_dir=self.root)
        ctx = make_ctx(self.folder)
        profiles.run_script(profile, script, ctx)
        self.assertTrue(ctx.evidence["rule_results"][0]["ok"])

    def test_evaluate_rules_returns_each_result(self):
        results = profiles.evaluate_rules(
            [{"type": "exit_code", "codes": [0]}, {"type": "output", "contains": "no"}],
            exit_code=0, output="yes", baselines={}, workdir=self.root,
        )
        self.assertEqual(len(results), 2)
        self.assertEqual([item["ok"] for item in results], [True, False])
        self.assertEqual(set(results[0]), {"type", "ok", "detail"})

    def test_json_exists_false_semantics(self):
        data_file = self.root / "state.json"

        def evaluate(rule):
            return profiles.evaluate_rules(
                [rule], exit_code=0, output="", baselines={}, workdir=self.root
            )[0]["ok"]

        data_file.write_text('{"present": 1}', encoding="utf-8")
        missing_rule = {
            "type": "json", "path": "state.json", "pointer": "/missing", "exists": False,
        }
        self.assertTrue(evaluate(missing_rule))
        data_file.unlink()
        self.assertFalse(evaluate(missing_rule))
        data_file.write_text("{bad", encoding="utf-8")
        self.assertFalse(evaluate(missing_rule))
        data_file.write_text('{"present": 1}', encoding="utf-8")
        present_rule = {
            "type": "json", "path": "state.json", "pointer": "/present", "exists": False,
        }
        self.assertFalse(evaluate(present_rule))
        existing_rule = {
            "type": "json", "path": "state.json", "pointer": "/present", "equals": 1,
        }
        self.assertTrue(evaluate(existing_rule))

    def test_since_start_replacement_truncation_and_append(self):
        result_file = self.root / "result.txt"
        result_file.write_text("OLD_BASE\n", encoding="utf-8")
        baselines = profiles._collect_baselines(
            [{"type": "file", "path": "result.txt", "contains": "NEW", "since_start": True}],
            self.root,
        )
        rule = {
            "type": "file", "path": "result.txt", "contains": "NEW",
            "since_start": True,
        }

        def evaluate():
            return profiles.evaluate_rules(
                [rule], exit_code=0, output="", baselines=baselines, workdir=self.root
            )[0]["ok"]

        with result_file.open("a", encoding="utf-8") as stream:
            stream.write("NEW_APPEND\n")
        self.assertTrue(evaluate())

        replacement = self.root / "replacement.tmp"
        replacement.write_text("NEW_REPLACED_LONGER_CONTENT\n", encoding="utf-8")
        os.replace(replacement, result_file)
        self.assertTrue(evaluate())

        result_file.write_text("x", encoding="utf-8")
        with result_file.open("a", encoding="utf-8") as stream:
            stream.write("NEW_AFTER_TRUNCATE\n")
        self.assertTrue(evaluate())

        baselines = profiles._collect_baselines(
            [rule], self.root,
        )
        result_file.write_text("OLD_BASE\nNEW_ONLY\n", encoding="utf-8")
        self.assertTrue(evaluate())

        legacy = {str(result_file): len("OLD_BASE\n")}
        results = profiles.evaluate_rules(
            [{"type": "file", "path": "result.txt", "contains": "OLD_BASE",
              "since_start": True}],
            exit_code=0, output="", baselines=legacy, workdir=self.root,
        )
        self.assertFalse(results[0]["ok"])

    def test_since_start_content_signature_with_same_size(self):
        result_file = self.root / "result.txt"
        result_file.write_text("AAAA\n", encoding="utf-8")
        baselines = profiles._collect_baselines(
            [{"type": "file", "path": "result.txt", "contains": "BBBB",
              "since_start": True}],
            self.root,
        )
        metadata = baselines[str(result_file)]
        self.assertIn("prefix_sha256", metadata)
        self.assertIn("suffix_sha256", metadata)
        result_file.write_text("BBBB\n", encoding="utf-8")
        results = profiles.evaluate_rules(
            [{"type": "file", "path": "result.txt", "contains": "BBBB",
              "since_start": True}],
            exit_code=0, output="", baselines=baselines, workdir=self.root,
        )
        self.assertTrue(results[0]["ok"])

    def test_since_start_signature_does_not_detect_middle_change_over_512_kib(self):
        result_file = self.root / "large.bin"
        prefix = b"A" * (256 * 1024)
        middle = b"M" * (1024 * 1024)
        suffix = b"Z" * (256 * 1024)
        result_file.write_bytes(prefix + middle + suffix)
        baseline = profiles._collect_baselines(
            [{"type": "file", "path": "large.bin", "contains": "NEVER",
              "since_start": True}],
            self.root,
        )
        offset = 256 * 1024 + 100
        with result_file.open("r+b") as stream:
            stream.seek(offset)
            stream.write(b"X" * 16)
        self.assertFalse(profiles._baseline_changed(baseline[str(result_file)], result_file))
        results = profiles.evaluate_rules(
            [{"type": "file", "path": "large.bin", "contains": "X" * 16,
              "since_start": True}],
            exit_code=0, output="", baselines=baseline, workdir=self.root,
        )
        self.assertFalse(results[0]["ok"])

    def test_log_since_start_replacement_truncation_and_append(self):
        log_dir = self.root / "logs"
        log_dir.mkdir()
        log_file = log_dir / "game.log"
        log_file.write_text("OLD_LINE\n", encoding="utf-8")
        rule = {
            "type": "log", "path": "logs/*.log", "since_start": True,
            "contains": "NEW_OK",
        }
        baselines = profiles._collect_baselines([rule], self.root)

        def evaluate():
            return profiles.evaluate_rules(
                [rule], exit_code=0, output="", baselines=baselines, workdir=self.root
            )[0]["ok"]

        with log_file.open("a", encoding="utf-8") as stream:
            stream.write("NEW_OK\n")
        self.assertTrue(evaluate())

        replacement = log_dir / "replacement.tmp"
        replacement.write_text("NEW_OK_REPLACED_LONGER\n", encoding="utf-8")
        os.replace(replacement, log_file)
        self.assertTrue(evaluate())

        log_file.write_text("z", encoding="utf-8")
        with log_file.open("a", encoding="utf-8") as stream:
            stream.write("NEW_OK_AFTER_TRUNCATE\n")
        self.assertTrue(evaluate())

    def test_preflight_checks_update_working_dir(self):
        missing_dir = self.root / "missing-update-dir"
        update = {
            "exe": str(PYTHON),
            "args": ["-c", "print('never')"],
            "working_dir": str(missing_dir),
        }
        profile, script = self.make_profile("print('never')", update=update)
        with self.assertRaisesRegex(ControlError, "工作目录"):
            profiles.run_script(
                profile, script, make_ctx(self.folder / "update-preflight", preflight=True)
            )
        existing_update = dict(update, working_dir=str(self.root))
        profile, script = self.make_profile("print('never')", update=existing_update)
        result = profiles.run_script(
            profile, script, make_ctx(self.folder / "update-preflight-ok", preflight=True)
        )
        self.assertTrue(result.startswith("预检通过："))

    def test_preflight_checks_game_working_dir(self):
        missing_dir = self.root / "missing-game-dir"
        launcher = self.root / "alpha.exe"
        launcher.write_bytes(b"")
        doc = make_doc(launcher=str(launcher), scripts=[make_script(
            PYTHON,
            args=["-c", "print('never')"],
            run_with_game=True,
        )])
        doc["profiles"][0]["game"]["working_dir"] = str(missing_dir)
        profile = next(iter(profiles.parse_document(doc).values()))
        script = profile.scripts[0]
        with patch.object(profiles.subprocess, "Popen") as popen:
            with self.assertRaisesRegex(ControlError, "找不到工作目录"):
                profiles.run_script(
                    profile, script,
                    make_ctx(self.folder / "game-preflight", preflight=True),
                )
        popen.assert_not_called()
        doc["profiles"][0]["game"]["working_dir"] = str(self.root)
        profile = next(iter(profiles.parse_document(doc).values()))
        script = profile.scripts[0]
        result = profiles.run_script(
            profile, script,
            make_ctx(self.folder / "game-preflight-ok", preflight=True),
        )
        self.assertTrue(result.startswith("预检通过："))

    def test_file_since_start_created_after_start(self):
        result_file = self.root / "created.txt"
        rule = {
            "type": "file", "path": "created.txt", "contains": "FIRST",
            "since_start": True,
        }
        baselines = profiles._collect_baselines([rule], self.root)
        self.assertIn(str(result_file), baselines)
        result_file.write_text("FIRST\n", encoding="utf-8")
        results = profiles.evaluate_rules(
            [rule], exit_code=0, output="", baselines=baselines, workdir=self.root
        )
        self.assertTrue(results[0]["ok"])

    def test_log_since_start_created_after_start(self):
        log_dir = self.root / "logs"
        log_dir.mkdir()
        rule = {
            "type": "log", "path": "logs/*.log", "since_start": True,
            "contains": "FIRST",
        }
        baselines = profiles._collect_baselines([rule], self.root)
        self.assertEqual(baselines, {})
        (log_dir / "new.log").write_text("FIRST\n", encoding="utf-8")
        results = profiles.evaluate_rules(
            [rule], exit_code=0, output="", baselines=baselines, workdir=self.root
        )
        self.assertTrue(results[0]["ok"])

    def test_timeout_terminates_script(self):
        profile, script = self.make_profile(
            "import time; print('started', flush=True); time.sleep(10)", timeout=1
        )
        ctx = make_ctx(self.folder, timeout=20)
        with self.assertRaises(TimeoutError) as caught:
            profiles.run_script(profile, script, ctx)
        self.assertIn("运行超时", str(caught.exception))
        self.assertIsNotNone(ctx.evidence.get("exit_code"))

    def test_cancellation_terminates_script(self):
        class CancellingClock:
            def remaining(self):
                raise TaskCancelled("stop")

            def sleep(self, seconds):
                raise AssertionError("取消后不应继续睡眠")

        profile, script = self.make_profile("import time; time.sleep(10)")
        ctx = make_ctx(self.folder, clock=CancellingClock())
        with self.assertRaises(TaskCancelled):
            profiles.run_script(profile, script, ctx)

    def test_preflight_does_not_start_program(self):
        profile, script = self.make_profile("print('never')")
        ctx = make_ctx(self.folder, preflight=True)
        with patch.object(profiles.subprocess, "Popen") as popen:
            result = profiles.run_script(profile, script, ctx)
        popen.assert_not_called()
        self.assertTrue(result.startswith("预检通过："))
        self.assertTrue(ctx.evidence["checked"])
        self.assertEqual(ctx.evidence["success_rules"], 1)
        missing_profile, missing_script = self.make_profile("print('never')")
        missing_script = profiles.Script(
            id=missing_script.id, title=missing_script.title,
            exe=self.root / "missing.exe", args=missing_script.args,
            run_with_game=False, success=missing_script.success,
        )
        with patch.object(profiles.subprocess, "Popen") as popen:
            with self.assertRaises(ControlError):
                profiles.run_script(missing_profile, missing_script,
                                    make_ctx(self.folder / "missing", preflight=True))
        popen.assert_not_called()

    def test_run_script_checks_working_dir_before_start(self):
        missing_dir = self.root / "missing-script-dir"
        profile, script = self.make_profile(
            "print('never')", working_dir=missing_dir
        )
        ctx = make_ctx(self.folder / "script-missing-dir")
        with patch.object(profiles.subprocess, "Popen") as popen:
            with self.assertRaisesRegex(ControlError, r"找不到工作目录.*missing-script-dir"):
                profiles.run_script(profile, script, ctx)
        popen.assert_not_called()

    def test_run_update_success_and_failure(self):
        update = {
            "exe": str(PYTHON),
            "args": ["-c", "import sys; sys.exit(3)"],
            "success_codes": [3],
            "timeout": 20,
        }
        profile, script = self.make_profile("print('main')", update=update)
        ctx = make_ctx(self.folder)
        result = profiles.run_update(profile, script, ctx)
        self.assertEqual(result, "更新程序完成（退出码 3）")
        self.assertEqual(ctx.evidence["update_exit_code"], 3)
        self.assertEqual(ctx.evidence["update_command"][0], str(PYTHON))
        failing = dict(update, args=["-c", "import sys; sys.exit(5)"], success_codes=[0])
        profile, script = self.make_profile("print('main')", update=failing)
        with self.assertRaises(ControlError):
            profiles.run_update(profile, script, make_ctx(self.folder / "update-fail"))
        no_update_profile, no_update_script = self.make_profile("print('main')")
        with self.assertRaises(ControlError):
            profiles.run_update(no_update_profile, no_update_script, make_ctx(self.folder / "none"))

    def test_run_update_checks_missing_working_dir_before_start(self):
        missing_dir = self.root / "missing-update-dir"
        update = {
            "exe": str(PYTHON),
            "args": ["-c", "print('never')"],
            "working_dir": str(missing_dir),
        }
        profile, script = self.make_profile("print('never')", update=update)
        ctx = make_ctx(self.folder / "update-missing-dir")
        with patch.object(profiles.subprocess, "Popen") as popen:
            with self.assertRaisesRegex(ControlError, r"找不到工作目录.*missing-update-dir"):
                profiles.run_update(profile, script, ctx)
        popen.assert_not_called()
        self.assertNotIn("update_pid", ctx.evidence)
        self.assertNotIn("update_command", ctx.evidence)

    def test_run_update_checks_missing_exe_before_start(self):
        missing_exe = self.root / "missing-update.exe"
        update = {
            "exe": str(missing_exe),
            "args": ["--update"],
        }
        profile, script = self.make_profile("print('never')", update=update)
        ctx = make_ctx(self.folder / "update-missing-exe")
        with patch.object(profiles.subprocess, "Popen") as popen:
            with self.assertRaisesRegex(ControlError, r"找不到.*missing-update\.exe"):
                profiles.run_update(profile, script, ctx)
        popen.assert_not_called()
        self.assertNotIn("update_pid", ctx.evidence)
        self.assertNotIn("update_command", ctx.evidence)


class PersistenceAndRulesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.game_dir = self.root / "game"
        self.tool_dir = self.root / "tools"
        self.clean_dir = self.root / "clean"
        self.pattern_dir = self.root / "patterns"
        for directory in (self.game_dir, self.tool_dir, self.clean_dir, self.pattern_dir):
            directory.mkdir()
        self.launcher = self.game_dir / "launch.exe"
        self.script_exe = self.tool_dir / "run.exe"
        self.extra_file = self.tool_dir / "extra.exe"
        for path in (self.launcher, self.script_exe, self.extra_file):
            path.write_bytes(b"")
        self.doc = make_doc(
            launcher=str(self.launcher),
            scripts=[make_script(
                self.script_exe,
                args=["--x", "y"],
                working_dir=str(self.game_dir),
                success=[
                    {"type": "exit_code", "codes": [0, 2]},
                    {"type": "json", "path": "state.json", "pointer": "/a~1b",
                     "equals": {"n": 1}},
                ],
                update={"exe": str(self.script_exe), "args": ["--update"],
                        "success_codes": [0, 4]},
                cleanup={
                    "roots": [str(self.clean_dir)],
                    "files": [str(self.extra_file)],
                    "patterns": [{"dir": str(self.pattern_dir), "glob": "*.exe"}],
                },
            )],
        )

    def test_save_load_roundtrip_and_export(self):
        original = profiles.parse_document(self.doc)
        profiles.save(self.root, original)
        raw = (self.root / "profiles.json").read_text(encoding="utf-8")
        self.assertTrue(raw.endswith("\n"))
        self.assertIn('"glob": "*.exe"', raw)
        loaded = profiles.load(self.root)
        self.assertEqual(loaded, original)
        exported = profiles.export_profile(self.root, next(iter(original)))
        self.assertEqual(exported["id"], next(iter(original)))
        self.assertEqual(exported["scripts"][0]["cleanup"]["patterns"][0]["glob"], "*.exe")
        self.assertEqual(profiles.to_dict(loaded[next(iter(loaded))]), exported)
        json.dumps(exported)

    def test_install_conflict_replace_remove_only_manifest(self):
        first = profiles.parse_document(self.doc)
        result = profiles.install(self.root, first)
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["added"], list(first))
        self.assertEqual(result["replaced"], [])
        marker = self.root / "library.json"
        marker.write_text("{}", encoding="utf-8")
        report = self.root / "report.txt"
        report.write_text("keep", encoding="utf-8")
        changed_doc = make_doc(
            launcher=str(self.launcher),
            title="新标题",
            scripts=[make_script(self.script_exe, title="新脚本")],
        )
        changed = profiles.parse_document(changed_doc)
        with self.assertRaises(ValueError) as caught:
            profiles.install(self.root, changed)
        self.assertIn("配置已存在", str(caught.exception))
        result = profiles.install(self.root, changed, replace=True)
        self.assertEqual(result["replaced"], list(first))
        self.assertEqual(result["added"], [])
        self.assertEqual(profiles.load(self.root)[next(iter(first))].title, "新标题")
        title = profiles.remove(self.root, next(iter(first)))
        self.assertEqual(title, "新标题")
        self.assertEqual(profiles.load(self.root), {})
        self.assertTrue(self.launcher.is_file())
        self.assertTrue(self.script_exe.is_file())
        self.assertEqual(marker.read_text(encoding="utf-8"), "{}")
        self.assertEqual(report.read_text(encoding="utf-8"), "keep")
        with self.assertRaises(ValueError):
            profiles.remove(self.root, next(iter(first)))

    def test_task_rules_and_game_rules(self):
        original = profiles.parse_document(self.doc)
        profiles.save(self.root, original)
        profile = next(iter(original.values()))
        script = profile.scripts[0]
        tid = profiles.task_id(profile, script)
        rules = profiles.task_rules(self.root, tid)
        self.assertEqual(len(rules), 1)
        rule = rules[0]
        self.assertEqual(rule.roots, (self.clean_dir,))
        self.assertTrue(rule.matches(self.launcher))
        self.assertTrue(rule.matches(self.script_exe))
        self.assertTrue(rule.matches(self.extra_file))
        self.assertTrue(rule.matches(self.clean_dir / "Sub" / "child.exe"))
        self.assertTrue(rule.matches(self.clean_dir / "readme.txt"))
        self.assertTrue(rule.matches(self.pattern_dir / "Tool.EXE"))
        self.assertFalse(rule.matches(self.pattern_dir / "readme.txt"))
        self.assertEqual(profiles.task_rules(self.root, "bad!"), [])
        self.assertEqual(profiles.task_rules(self.root, "p-00000000-missing"), [])

        default_doc = make_doc(launcher=str(self.launcher),
                               scripts=[make_script(self.script_exe)])
        default_profile = next(iter(profiles.parse_document(default_doc).values()))
        profiles.save(self.root, {default_profile.id: default_profile})
        default_rule = profiles.task_rules(
            self.root, profiles.task_id(default_profile, default_profile.scripts[0])
        )[0]
        self.assertEqual(default_rule.roots, ())
        self.assertEqual(default_rule.patterns, ())
        self.assertTrue(default_rule.matches(self.launcher))
        self.assertTrue(default_rule.matches(self.script_exe))
        self.assertFalse(default_rule.matches(self.game_dir / "other.exe"))
        self.assertFalse(default_rule.matches(self.tool_dir / "other.exe"))

        update_exe = self.tool_dir / "update.exe"
        update_exe.write_bytes(b"")
        update_doc = make_doc(
            launcher=str(self.launcher),
            scripts=[make_script(
                self.script_exe,
                update={"exe": str(update_exe), "args": ["--update"]},
            )],
        )
        update_profile = next(iter(profiles.parse_document(update_doc).values()))
        update_script = update_profile.scripts[0]
        self.assertTrue(
            profiles.rules_for(update_profile, update_script)[0].matches(update_exe)
        )
        profiles.save(self.root, {update_profile.id: update_profile})
        update_task_rule = profiles.task_rules(
            self.root, profiles.task_id(update_profile, update_script)
        )[0]
        self.assertTrue(update_task_rule.matches(update_exe))
        update_game_rule = profiles.game_rules(self.root, update_profile.id)[0]
        self.assertTrue(update_game_rule.matches(update_exe))

        profiles.save(self.root, original)
        game_rule = profiles.game_rules(self.root, profile.id)[0]
        self.assertIn(self.launcher, game_rule.files)
        self.assertIn(self.script_exe, game_rule.files)
        self.assertIn(self.extra_file, game_rule.files)
        self.assertEqual(game_rule.roots, (self.clean_dir,))
        self.assertTrue(game_rule.matches(self.clean_dir / "Anything.exe"))
        self.assertEqual(profiles.game_rules(self.root, "missing"), [])
        self.assertEqual(profiles.game_rules(original, profile.id)[0].files, game_rule.files)
        mapped = profiles.game_for_task(self.root, tid)
        self.assertEqual(mapped.title, "阿尔法")
        self.assertIsNone(profiles.game_for_task(self.root, "p-00000000-missing"))
        (self.root / "profiles.json").write_text("{bad", encoding="utf-8")
        self.assertEqual(profiles.task_rules(self.root, tid), [])
        self.assertEqual(profiles.game_rules(self.root, profile.id), [])
        self.assertIsNone(profiles.game_for_task(self.root, tid))


class CliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.run_root = self.root / "run"
        self.game_dir = self.root / "game"
        self.game_dir.mkdir()
        self.launcher = self.game_dir / "launch.exe"
        self.script_exe = self.game_dir / "run.exe"
        self.launcher.write_bytes(b"")
        self.script_exe.write_bytes(b"")
        self.doc = make_doc(
            launcher=str(self.launcher),
            scripts=[make_script(self.script_exe, title="命令行脚本")],
        )
        self.source = self.root / "import.json"
        self.source.write_text(json.dumps(self.doc, ensure_ascii=False), encoding="utf-8")

    def cli(self, *args, env=None, cwd=None):
        command = [str(PYTHON), "-B", str(CLI), *args]
        merged = os.environ.copy()
        if env:
            merged.update(env)
        return subprocess.run(
            command, cwd=str(cwd or self.root), env=merged,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30,
        )

    def test_cli_full_workflow(self):
        validated = self.cli("--root", str(self.run_root), "validate", str(self.source))
        self.assertEqual(validated.returncode, 0, validated.stderr)
        self.assertIn("脚本 1 个", validated.stdout)
        self.assertFalse((self.run_root / "profiles.json").exists())

        installed = self.cli("--root", str(self.run_root), "--json",
                             "install", str(self.source), "--check-files")
        self.assertEqual(installed.returncode, 0, installed.stderr)
        payload = json.loads(installed.stdout)
        self.assertEqual(payload["count"], 1)
        self.assertEqual(len(payload["added"]), 1)

        conflict = self.cli("--root", str(self.run_root), "install", str(self.source))
        self.assertEqual(conflict.returncode, 2)
        self.assertIn("配置已存在", conflict.stderr)

        replaced = self.cli("--root", str(self.run_root), "install", str(self.source),
                            "--replace")
        self.assertEqual(replaced.returncode, 0, replaced.stderr)
        self.assertIn("替换 1 个", replaced.stdout)

        listed = self.cli("--root", str(self.run_root), "--json", "list")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        listing = json.loads(listed.stdout)
        self.assertEqual(listing["count"], 1)
        task_id = listing["profiles"][0]["paths"][1]["task_id"]
        self.assertTrue(task_id.startswith("p-"))
        self.assertIn("run.exe", listed.stdout)

        doctor = self.cli("--root", str(self.run_root), "doctor")
        self.assertEqual(doctor.returncode, 0, doctor.stderr)
        self.assertIn("检查通过", doctor.stdout)

        exported_path = self.root / "exported.json"
        exported = self.cli("--root", str(self.run_root), "export",
                            listing["profiles"][0]["id"], str(exported_path))
        self.assertEqual(exported.returncode, 0, exported.stderr)
        data = json.loads(exported_path.read_text(encoding="utf-8"))
        self.assertEqual(data["id"], listing["profiles"][0]["id"])
        self.assertIn("scripts", data)
        again = self.cli("--root", str(self.run_root), "export",
                         listing["profiles"][0]["id"], str(exported_path))
        self.assertEqual(again.returncode, 2)
        forced = self.cli("--root", str(self.run_root), "export",
                          listing["profiles"][0]["id"], str(exported_path), "--force")
        self.assertEqual(forced.returncode, 0, forced.stderr)

        self.script_exe.unlink()
        bad_doctor = self.cli("--root", str(self.run_root), "doctor")
        self.assertEqual(bad_doctor.returncode, 2)
        bad_validate = self.cli("--root", str(self.run_root), "validate",
                                str(self.source), "--check-files")
        self.assertEqual(bad_validate.returncode, 2)
        self.assertIn("run.exe", bad_validate.stderr)

        removed = self.cli("--root", str(self.run_root), "remove",
                           listing["profiles"][0]["id"])
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assertTrue(self.launcher.exists())
        empty = self.cli("--root", str(self.run_root), "list")
        self.assertEqual(empty.returncode, 0, empty.stderr)
        self.assertIn("没有自选配置", empty.stdout)
        missing = self.cli("--root", str(self.run_root), "remove",
                           listing["profiles"][0]["id"])
        self.assertEqual(missing.returncode, 2)

    def test_cli_invalid_files_and_env_root(self):
        missing = self.cli("--root", str(self.run_root), "validate",
                           str(self.root / "none.json"))
        self.assertEqual(missing.returncode, 2)
        broken = self.root / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        result = self.cli("--root", str(self.run_root), "--json", "validate", str(broken))
        self.assertEqual(result.returncode, 2)
        self.assertFalse(json.loads(result.stderr)["ok"])
        invalid = self.root / "invalid.json"
        invalid.write_text(json.dumps(make_doc(launcher="relative.exe")), encoding="utf-8")
        result = self.cli("--root", str(self.run_root), "validate", str(invalid))
        self.assertEqual(result.returncode, 2)
        env_list = self.cli("list", env={"GAMEDOCK_RUN_DIR": str(self.root / "envrun")})
        self.assertEqual(env_list.returncode, 0, env_list.stderr)
        self.assertIn("没有自选配置", env_list.stdout)

    def test_cli_execute_profile_in_isolated_root(self):
        script = make_script(
            PYTHON, args=["-c", "print('CLI_RULE_OK')"],
            success=[{"type": "output", "contains": "CLI_RULE_OK"}],
            update={"exe": str(PYTHON), "args": ["-c", "raise SystemExit(3)"],
                    "success_codes": [3]},
        )
        source = self.root / "execute.json"
        source.write_text(json.dumps(make_doc(launcher=str(self.launcher), scripts=[script])),
                          encoding="utf-8")
        self.assertEqual(self.cli("--root", str(self.run_root), "install", str(source)).returncode, 0)
        listing = json.loads(self.cli("--root", str(self.run_root), "--json", "list").stdout)
        task_id = listing["profiles"][0]["paths"][1]["task_id"]
        denied = self.cli("preflight", task_id)
        self.assertEqual(denied.returncode, 2)
        self.assertIn("隔离实测", denied.stderr)
        for command, expected in (("preflight", 0), ("run", 0), ("update", 0)):
            with self.subTest(command=command):
                result = self.cli("--root", str(self.run_root), "--json", command, task_id)
                self.assertEqual(result.returncode, expected, result.stderr)
                payload = json.loads(result.stdout)
                report = json.loads(Path(payload["report"]).read_text(encoding="utf-8"))
                self.assertEqual(report["status"], "done")
                self.assertEqual(report["preflight"], command == "preflight")
                self.assertEqual(report["update_only"], command == "update")
                if command == "run":
                    self.assertTrue(report["evidence"]["rule_results"][0]["ok"])

        failed_doc = make_doc(launcher=str(self.launcher), scripts=[make_script(
            PYTHON, args=["-c", "raise SystemExit(7)"]
        )])
        source.write_text(json.dumps(failed_doc), encoding="utf-8")
        self.cli("--root", str(self.run_root), "install", str(source), "--replace")
        failed = self.cli("--root", str(self.run_root), "--json", "run", task_id)
        self.assertEqual(failed.returncode, 1)
        report = json.loads(Path(json.loads(failed.stdout)["report"]).read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["evidence"]["exit_code"], 7)


class WorkerModeTests(unittest.TestCase):
    def test_source_and_packaged_lock_paths(self):
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        worker_source = (Path(__file__).resolve().parents[1] / "desktop" / "worker.py").read_text(
            encoding="utf-8"
        )
        with tempfile.TemporaryDirectory(prefix="gamedock-worker-") as temp:
            base = Path(temp).resolve()
            self.assertIn(Path(tempfile.gettempdir()).resolve(), base.parents)
            source_worker = base / "source" / "game_tasks" / "desktop" / "worker.py"
            source_worker.parent.mkdir(parents=True)
            source_worker.write_text(worker_source, encoding="utf-8")
            source_root = source_worker.resolve().parents[1]
            self.assertNotEqual(source_root.parents[2].name.lower(), "runtime")
            packaged_worker = base / "runtime" / "digest" / "app" / "game_tasks" / "desktop" / "worker.py"
            packaged_worker.parent.mkdir(parents=True)
            packaged_worker.write_text(worker_source, encoding="utf-8")
            packaged_root = packaged_worker.resolve().parents[1]
            self.assertEqual(packaged_root.parents[2].name.lower(), "runtime")

            for worker_file, expected_base in (
                (source_worker, source_root),
                (packaged_worker, packaged_root),
            ):
                with self.subTest(worker_file=str(worker_file)):
                    spec = importlib.util.spec_from_file_location("worker_mode_test", worker_file)
                    module = importlib.util.module_from_spec(spec)
                    self.assertIsNotNone(spec.loader)
                    with patch.dict(sys.modules, {"library": Mock(), "panel": Mock()}):
                        spec.loader.exec_module(module)
                    fake_panel = SimpleNamespace(lock=Lock(), active=False)
                    class FakeStdin:
                        def reconfigure(self, **kwargs):
                            return None

                        def __iter__(self):
                            return iter(())

                    fake_stdin = FakeStdin()
                    with patch.object(sys, "stdin", fake_stdin), \
                            patch.object(module, "data_path", return_value=expected_base), \
                            patch.object(module, "connect", return_value=Mock(server_port=18765)), \
                            patch.object(module, "Panel", return_value=fake_panel) as panel_cls:
                        module.main()
                        panel_cls.assert_called_once_with(
                            local=expected_base / "targets.local.json",
                            root=expected_base / "run",
                        )
        self.assertFalse(base.exists())


if __name__ == "__main__":
    unittest.main()
