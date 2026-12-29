"""使用临时目录和模拟画面，覆盖注册、入口、互斥和报告。"""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from functools import partial
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main
from controllers import ControlError, Deadline
from runtime import Context, Task, execute, exclusive


class Runtime(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = {"type": "adb", "serial": "fake", "size": [10, 20]}
        self.path = self.root / "targets.json"
        self.path.write_text(json.dumps({"phone": self.config}), encoding="utf-8-sig")
        fake = patch("controllers.adb.AdbController._grab", return_value=Image.new("RGB", (10, 20)))
        self.grab = fake.start()
        self.addCleanup(fake.stop)
        for redirect in (redirect_stdout, redirect_stderr):
            cm = redirect(io.StringIO())
            cm.__enter__()
            self.addCleanup(cm.__exit__, None, None, None)

    def test_source_paths_honor_environment(self):
        command = (
            "import os; from pathlib import Path; import main, runtime; "
            "assert main.LOCAL == Path(os.environ['GAMEDOCK_DATA_DIR']) / 'targets.local.json'; "
            "assert runtime.RUN == Path(os.environ['GAMEDOCK_RUN_DIR'])"
        )
        environment = os.environ.copy()
        environment.update(GAMEDOCK_DATA_DIR=str(self.root / "data"),
                           GAMEDOCK_RUN_DIR=str(self.root / "custom-run"))
        result = subprocess.run(
            [sys.executable, "-B", "-c", command], env=environment,
            cwd=main.LOCAL.parent, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def report(self):
        [report] = self.root.glob("*/report.json")
        return json.loads(report.read_text("utf-8"))

    def run_action(self, action):
        return execute("test", Task("phone", action), self.config, root=self.root)

    def test_check_saves_only_requested_image(self):
        with patch.object(main, "execute", partial(execute, root=self.root)):
            self.assertEqual(main.main(["check", "phone", "--config", str(self.path), "--save"]), 0)
        self.assertEqual(self.report()["size"], [10, 20])
        self.assertEqual(self.report()["status"], "done")
        self.assertEqual(len(list(self.root.glob("*/screen.png"))), 1)
        self.grab.assert_called_once()

    def test_execute_requires_flag(self):
        action = Mock(return_value="识别到目标")
        args = ["run", "task1", "--config", str(self.path)]
        with patch.dict(main.TASKS, {"task1": Task("phone", action)}), \
                patch.object(main, "execute", partial(execute, root=self.root)):
            self.assertEqual(main.main(args), 0)
            action.assert_not_called()
            self.grab.assert_not_called()
            self.assertEqual(main.main([*args, "--execute"]), 0)
            action.assert_called_once()
        self.assertEqual(self.report()["reason"], "识别到目标")
        self.assertFalse(list(self.root.glob("*/*.png")))

    def test_missing_or_unknown_target(self):
        for args in [["run", "unknown", "--execute"], ["check", "abc", "--config", str(self.path)],
                     ["check", "abc", "--config", str(self.root / "missing")]]:
            self.assertEqual(main.main(args), 2)
        self.grab.assert_not_called()

    def test_wait_for_uses_matching_frame(self):
        red = Image.new("RGB", (10, 20), "red")
        self.grab.side_effect = [self.grab.return_value, self.grab.return_value, red]
        def action(ctx):
            hit = ctx.wait_for("红色", lambda im: im.getpixel((1, 1))[0] == 255, interval=0.001)
            self.assertEqual(hit.getpixel((1, 1)), (255, 0, 0))
            return "ok"
        self.assertEqual(self.run_action(action), 0)
        self.assertEqual(self.grab.call_count, 3)

    def test_timeout_report(self):
        def action(ctx):
            ctx.wait_for("不会出现", lambda im: False, timeout=0.01)
        self.assertEqual(self.run_action(action), 124)
        self.assertEqual(self.report()["status"], "timeout")
        self.assertIn("不会出现", self.report()["reason"])

    def test_stage_restores_clock(self):
        device = Mock(clock=Deadline(10))
        device.screenshot.side_effect = ControlError("断开")
        original = device.clock
        with self.assertRaises(ControlError):
            Context(device, self.root, Image.new("RGB", (1, 1))).wait_for("断开", bool)
        self.assertIs(device.clock, original)

    def test_no_silent_success(self):
        self.assertEqual(self.run_action(lambda ctx: None), 1)
        self.assertEqual(self.report()["status"], "failed")
        self.assertTrue(list(self.root.glob("*/run.log")))

    def test_interrupt_and_release(self):
        self.assertEqual(self.run_action(Mock(side_effect=KeyboardInterrupt)), 130)
        self.assertEqual(self.report()["status"], "cancelled")
        with exclusive(self.root, self.config):
            pass

    def test_wrong_size_never_starts_task(self):
        self.grab.return_value = Image.new("RGB", (20, 10))
        action = Mock()
        self.assertEqual(self.run_action(action), 1)
        action.assert_not_called()
        self.assertEqual(self.report()["status"], "failed")

    def test_locks_by_target(self):
        other = dict(self.config, serial="other")
        with exclusive(self.root, self.config), exclusive(self.root, other):
            with self.assertRaises(ControlError), exclusive(self.root, self.config):
                self.fail("同一台设备不能同时运行")
        with exclusive(self.root, {"type": "windows", "title": "one"}):
            with self.assertRaises(ControlError), exclusive(self.root, {"type": "windows", "title": "two"}):
                self.fail("桌面鼠标不能并用")
        with exclusive(self.root, self.config):
            pass

    def test_assistant_context_reads_target_input_and_defaults_to_front(self):
        from runtime import AssistantContext

        seen = []

        def action(ctx):
            seen.append(ctx.input)
            return "ok"

        task = main.AssistantTask("示例", "Window", False, "test", action, 10)
        path = self.root / "assistants.json"
        path.write_text(json.dumps({
            "Window": {"type": "windows", "title": "窗口", "input": "postmessage"},
        }), encoding="utf-8")
        with patch.object(main, "execute", partial(execute, root=self.root)), \
                redirect_stdout(io.StringIO()):
            with patch.dict(main.TASKS, {"sample": task}):
                self.assertEqual(main.main(["run", "sample", "--config", str(path),
                                            "--execute"]), 0)
                path.write_text("{}", encoding="utf-8")
                self.assertEqual(main.main(["run", "sample", "--config", str(path),
                                            "--execute"]), 0)
        self.assertEqual(seen, ["postmessage", "front"])
        self.assertEqual(AssistantContext(Mock(), Mock(), Mock(), {}, False).input, "front")

    def test_assistant_context_prefers_target_input_and_ignores_unknown_keys(self):
        seen = []

        def action(ctx):
            seen.append(ctx.input)
            return "ok"

        task = main.AssistantTask("示例", "Window", False, "test", action, 10)
        path = self.root / "game-inputs.json"
        path.write_text(json.dumps({
            "game_input": {"sample": "postmessage"},
            "Window": {"type": "windows", "title": "窗口", "input": "front"},
        }), encoding="utf-8")
        with patch.object(main, "execute", partial(execute, root=self.root)), \
                redirect_stdout(io.StringIO()):
            with patch.dict(main.TASKS, {"sample": task}):
                self.assertEqual(main.main(["run", "sample", "--config", str(path),
                                            "--execute"]), 0)
        self.assertEqual(seen, ["postmessage"])

    def test_runtime_keeps_postmessage_for_generic_assistant(self):
        seen = []

        def action(ctx):
            seen.append(ctx.input)
            return "ok"

        task = main.AssistantTask("示例", "Window", True, "test", action, 10)
        self.assertEqual(execute("sample", task, {"input": "postmessage"}, root=self.root), 0)
        self.assertEqual(seen, ["postmessage"])
