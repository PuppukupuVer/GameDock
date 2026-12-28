"""通用程序目录测试；只使用临时目录和模拟调用，不启动真实程序。"""
import json
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import catalog
from controllers import ControlError
from panel import Panel
from runtime import AssistantTask


class BoardTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.panel = Panel(self.root / "targets.json", self.root / "run", {})

    def test_catalog_is_empty_and_custom_game_choices_are_generic(self):
        self.assertEqual(catalog.GAMES, {})
        self.assertEqual(catalog.LAUNCH_ONLY, {})
        self.assertEqual(catalog.DEMO_TASKS, frozenset())
        custom = catalog.Game("示例程序", Path("Example.exe"))
        self.assertEqual(list(catalog.choices("sample", custom)), ["clean"])
        self.assertEqual(catalog.choices("sample", custom)["clean"],
                         ("仅启动程序", (Path("Example.exe"),)))
        with self.assertRaises(KeyError):
            catalog.launch_options("sample")
        with self.assertRaises(ValueError):
            catalog.launch_task("sample", "clean")

    def test_mark_persists_is_reversible_and_day_scoped(self):
        before = datetime(2026, 12, 22, 3, 59)
        after = datetime(2026, 12, 22, 4)
        day = catalog.game_day(before)
        self.assertEqual(day, "2026-12-21")

        class Custom:
            title = "示例程序"
            launcher = Path(r"C:\Games\Example\Example.exe")
            detail = ""
            helpers = ()

        extra = {"sample": Custom()}

        def selected(at):
            return next(g for g in catalog.board(self.root, [], at, extra=extra)["games"]
                        if g["id"] == "sample")

        self.assertFalse(selected(before)["marked"])
        catalog.mark(self.root, "sample", day, True, before, extra=extra)
        self.assertEqual(selected(before)["marked"], before.isoformat(timespec="seconds"))
        self.assertFalse(selected(after)["marked"])
        with self.assertRaises(ValueError):
            catalog.mark(self.root, "sample", day, True, after, extra=extra)
        catalog.mark(self.root, "sample", day, False, before, extra=extra)
        self.assertFalse(selected(before)["marked"])

    def test_board_excludes_update_launch_preflight_and_check_records(self):
        rows = [dict(task="sample", update_only=True), dict(task="sample", preflight=True),
                dict(task="launch-sample"), dict(task="sample", status="cancelled")]
        records = [{**dict(started_at="2026-12-21T23:00:00", status="done"), **row}
                   for row in rows]
        now = datetime(2026, 12, 22, 2)
        self.assertEqual(catalog.board(self.root, records, now)["automatic"], [])

    def test_api_rejects_unlisted_launch_and_invalid_marks(self):
        start = dict(action="start", mode="launch", game="sample", choice="clean")
        with patch.object(catalog, "open_program") as opening:
            for bad in [start, dict(start, execute=True, choice="../other.exe"),
                        dict(start, execute=True, game="not-a-game")]:
                with self.assertRaises(ValueError):
                    self.panel.dispatch(bad)
            opening.assert_not_called()
        for key, done in [("sample", True), ("other", "false")]:
            with self.assertRaises(ValueError):
                self.panel.dispatch(dict(action="mark", game=key,
                                         day=catalog.game_day(datetime.now()), done=done))

    def test_launch_does_not_mark_done(self):
        class Custom:
            title = "示例程序"
            launcher = Path(r"C:\Games\Example\Example.exe")
            detail = ""
            helpers = ()

        with patch.object(catalog, "open_program") as opening, \
                patch.object(catalog, "required", return_value=()):
            task = catalog.launch_task("sample", "clean", extra={"sample": Custom()})
            task.action(Mock(evidence={}))
            opening.assert_called_once_with(Custom.launcher)
        state = self.panel.dispatch({"action": "state"})
        self.assertFalse(any(g["marked"] for g in state["board"]["games"]))
        self.assertEqual(state["counts"]["total"], 0)

    def test_update_has_separate_handler(self):
        daily, update = Mock(), Mock(return_value="updated")
        self.panel.tasks["sample"] = AssistantTask("助手", "Windows", True, "", daily, 60, update)
        request = dict(action="start", mode="update", target="Windows", task="sample")
        with self.assertRaises(ValueError):
            self.panel.dispatch(request)
        self.panel.dispatch(dict(request, execute=True))
        self.wait()
        daily.assert_not_called()
        update.assert_called_once()
        state = self.panel.dispatch({"action": "state"})
        self.assertTrue(state["records"][0]["update_only"])
        self.assertEqual(state["counts"]["total"], 0)
        self.assertFalse(state["board"]["automatic"])

    def test_cannot_launch_during_update_only(self):
        import threading

        hold, entered = threading.Event(), threading.Event()

        def update(ctx):
            entered.set()
            hold.wait(4)
            return "updated"

        daily = Mock()
        self.panel.tasks["sample"] = AssistantTask("助手", "Windows", True, "", daily, 60, update)
        try:
            self.panel.dispatch(dict(action="start", mode="update", target="Windows",
                                     task="sample", execute=True))
            self.assertTrue(entered.wait(2))
            with patch.object(self.panel, "launch") as launch:
                with self.assertRaisesRegex(ValueError, "控制台忙"):
                    self.panel.dispatch(dict(action="start", mode="run", target="Windows",
                                             task="sample", execute=True))
                launch.assert_not_called()
        finally:
            hold.set()
            self.wait()
        daily.assert_not_called()

    def wait(self):
        end = time.monotonic() + 4
        while self.panel.active and time.monotonic() < end:
            time.sleep(.01)
        self.assertIsNone(self.panel.active)


class LaunchTests(unittest.TestCase):
    def setUp(self):
        self.ctx = Mock(evidence={})

    def test_custom_program_launch_reports_sent_and_missing_file(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            launcher = base / "Example.exe"
            launcher.touch()
            custom = catalog.Game("示例程序", launcher, "仅启动")
            with patch.object(catalog, "open_program") as opening:
                message = catalog.launch_game("sample", "clean", self.ctx,
                                              custom=custom)
                opening.assert_called_once_with(launcher)
            self.assertIn("启动指令已发送", message)
            self.assertEqual(self.ctx.evidence["choice"], "clean")
            launcher.unlink()
            with self.assertRaises(ControlError):
                catalog.launch_game("sample", "clean", self.ctx, custom=custom)

    def test_missing_required_path_prevents_partial_launch(self):
        with patch.object(catalog, "open_program") as opening, \
                patch.object(catalog, "required",
                             return_value=(Path("missing-file-test.exe"),)):
            with self.assertRaises(ControlError):
                catalog.launch_game("sample", "clean", self.ctx,
                                    custom=catalog.Game("示例", Path("Example.exe")))
            opening.assert_not_called()


if __name__ == "__main__":
    unittest.main()
