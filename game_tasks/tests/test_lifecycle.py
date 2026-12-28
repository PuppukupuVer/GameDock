"""进程归属与通用清理规则测试。只构造内存进程记录，不结束真实进程。"""
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from catalog import Game
from lifecycle import ProcessLifecycle, ProcessRecord, ProcessRule, game_rules, task_rules


class LifecycleTests(unittest.TestCase):
    def test_rule_matches_roots_exact_files_and_patterns(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "Program"
            file = root / "bin" / "app.exe"
            other = Path(folder) / "Other" / "app.exe"
            pattern_dir = Path(folder) / "Helpers"
            rule = ProcessRule(
                roots=(root,),
                files=(file,),
                patterns=((pattern_dir, re.compile(r"Helper-\d+\.exe", re.I)),),
            )
            self.assertTrue(rule.matches(file))
            self.assertTrue(rule.matches(root / "sub" / "data.bin"))
            self.assertTrue(rule.matches(pattern_dir / "helper-12.exe"))
            self.assertFalse(rule.matches(other))
            self.assertFalse(rule.matches(pattern_dir / "helper-beta.exe"))

    def test_only_new_matching_processes_and_their_children_are_owned(self):
        baseline = {
            10: ProcessRecord(10, 1, r"C:\Programs\Demo\demo.exe", 100),
            20: ProcessRecord(20, 1, r"C:\Windows\System32\unrelated.exe", 100),
        }
        current = {
            10: ProcessRecord(10, 1, r"C:\Programs\Demo\demo.exe", 100),
            11: ProcessRecord(11, 1, r"C:\Programs\Demo\demo.exe", 200),
            12: ProcessRecord(12, 11, r"C:\Temp\child.exe", 210),
            13: ProcessRecord(13, 1, r"C:\Windows\System32\unrelated.exe", 220),
            20: ProcessRecord(20, 1, r"C:\Windows\System32\unrelated.exe", 100),
        }
        rules = [ProcessRule(roots=(Path(r"C:\Programs\Demo"),))]
        owned = ProcessLifecycle._owned(current, baseline, rules, {999})
        self.assertEqual(set(owned), {11, 12})
        # PID 相同但创建时间不同说明旧进程已退出、PID 被复用，属于本轮新进程。
        reused = dict(current)
        reused[10] = ProcessRecord(10, 1, r"C:\Programs\Demo\demo.exe", 300)
        self.assertIn(10, ProcessLifecycle._owned(reused, baseline, rules, {999}))

    def test_protected_process_and_ancestors_are_never_owned(self):
        current = {
            1: ProcessRecord(1, 0, r"C:\Program\launcher.exe", 10),
            2: ProcessRecord(2, 1, r"C:\Program\helper.exe", 20),
        }
        with patch("lifecycle.os.getpid", return_value=2):
            self.assertEqual(ProcessLifecycle._protected(current), {2, 1})

    def test_builtin_task_rules_are_empty_and_custom_game_rules_are_exact(self):
        self.assertEqual(task_rules("sample"), [])
        self.assertEqual(game_rules("sample"), [])
        launcher = Path(r"C:\Programs\Demo\demo-launcher.exe")
        rules = game_rules("user-0123456789abcdef",
                           {"user-0123456789abcdef": Game("示例程序", launcher, "本机程序")})
        self.assertEqual(len(rules), 1)
        self.assertTrue(rules[0].matches(launcher))
        self.assertFalse(rules[0].matches(Path(r"C:\Programs\Other\demo-launcher.exe")))
        self.assertFalse(rules[0].matches(Path(r"C:\Programs\Demo\child.exe")))

    def test_cleanup_without_rules_is_an_error(self):
        result = ProcessLifecycle().cleanup("sample", {})
        self.assertFalse(result.ok)
        self.assertIn("没有可用的进程清理规则", result.error)

    def test_automatic_cleanup_only_terminates_fresh_matching_processes(self):
        folder = Path(r"C:\Users\Example\Programs")
        rule = ProcessRule(patterns=((folder, re.compile(r"Helper-\d+(?:\.\d+)+\.exe", re.I)),))
        exe = str(folder / "Helper-1.7.42.exe")
        baseline = {10: ProcessRecord(10, 1, exe, 100)}
        current = {
            10: ProcessRecord(10, 1, exe, 100),
            11: ProcessRecord(11, 1, exe, 200),
            12: ProcessRecord(12, 11, r"C:\Temp\helper-child.exe", 210),
            13: ProcessRecord(13, 1, r"C:\Other\unrelated.exe", 220),
        }
        lifecycle = ProcessLifecycle()
        snapshots = iter((current, {}, {}))
        run = Mock()
        with patch.object(lifecycle, "snapshot", side_effect=lambda: next(snapshots)), \
                patch("lifecycle.subprocess.run", run), \
                patch("lifecycle.time.sleep"):
            result = lifecycle._cleanup_rules([rule], baseline)

        killed = [call.args[0][2] for call in run.call_args_list]
        self.assertEqual(killed, ["12", "11"])
        self.assertTrue(result.ok)
        self.assertCountEqual([row["pid"] for row in result.terminated], [11, 12])

    def test_manual_cleanup_terminates_all_matching_but_not_unrelated_processes(self):
        folder = Path(r"C:\Users\Example\Programs")
        rule = ProcessRule(patterns=((folder, re.compile(r"Helper-\d+(?:\.\d+)+\.exe", re.I)),))
        exe = str(folder / "Helper-1.7.42.exe")
        current = {
            10: ProcessRecord(10, 1, exe, 100),
            11: ProcessRecord(11, 1, exe, 200),
            12: ProcessRecord(12, 11, r"C:\Temp\helper-child.exe", 210),
            13: ProcessRecord(13, 1, r"C:\Other\unrelated.exe", 220),
        }
        lifecycle = ProcessLifecycle()
        snapshots = iter((current, {}, {}))
        run = Mock()
        with patch.object(lifecycle, "snapshot", side_effect=lambda: next(snapshots)), \
                patch("lifecycle.subprocess.run", run), \
                patch("lifecycle.time.sleep"):
            result = lifecycle._cleanup_rules([rule], {})

        killed = [call.args[0][2] for call in run.call_args_list]
        self.assertEqual(killed, ["12", "11", "10"])
        self.assertTrue(result.ok)
        self.assertCountEqual([row["pid"] for row in result.terminated], [10, 11, 12])

    def test_staged_names_kill_primary_before_companion(self):
        folder = Path(r"C:\Programs\Demo")
        primary = str(folder / "Primary.exe")
        companion = str(folder / "Companion.exe")
        rule = ProcessRule(
            roots=(folder,),
            primary_names=("Primary.exe",),
            companion_names=("Companion.exe",),
            grace_seconds=3.0,
        )
        first = ProcessRecord(33740, 1, primary, 1000)
        newer = ProcessRecord(40380, 1, primary, 2000)
        other = ProcessRecord(36384, 1, companion, 1000)
        lifecycle = ProcessLifecycle()
        snapshots = iter((
            {33740: first, 40380: newer, 36384: other},
            {36384: other},
            {},
            {},
        ))
        run = Mock()
        sleep = Mock()
        logs = []
        with patch.object(lifecycle, "snapshot", side_effect=lambda: next(snapshots)), \
                patch("lifecycle.subprocess.run", run), \
                patch("lifecycle.time.sleep", sleep):
            result = lifecycle._cleanup_rules([rule], {}, logs.append)

        self.assertEqual([call.args[0][2] for call in run.call_args_list],
                         ["40380", "33740", "36384"])
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [3.0, 0.35])
        self.assertTrue(result.ok)
        self.assertEqual(result.terminated, [
            {"pid": 33740, "path": primary},
            {"pid": 36384, "path": companion},
            {"pid": 40380, "path": primary},
        ])
        self.assertTrue(any("尝试结束本轮进程 Primary.exe（PID 40380）" in line
                            for line in logs))

    def test_companion_exiting_during_grace_is_not_reported_terminated(self):
        folder = Path(r"C:\Programs\Demo")
        primary = str(folder / "Primary.exe")
        companion = str(folder / "Companion.exe")
        rule = ProcessRule(
            roots=(folder,),
            primary_names=("Primary.exe",),
            companion_names=("Companion.exe",),
            grace_seconds=3.0,
        )
        first = ProcessRecord(33740, 1, primary, 1000)
        other = ProcessRecord(36384, 1, companion, 1000)
        lifecycle = ProcessLifecycle()
        snapshots = iter(({33740: first, 36384: other}, {}, {}))
        run = Mock()
        sleep = Mock()
        with patch.object(lifecycle, "snapshot", side_effect=lambda: next(snapshots)), \
                patch("lifecycle.subprocess.run", run), \
                patch("lifecycle.time.sleep", sleep):
            result = lifecycle._cleanup_rules([rule], {})

        self.assertEqual([call.args[0][2] for call in run.call_args_list], ["33740"])
        sleep.assert_called_once_with(3.0)
        self.assertTrue(result.ok)
        self.assertEqual(result.terminated, [{"pid": 33740, "path": primary}])

    def test_staged_cleanup_preserves_baseline_processes_and_children(self):
        folder = Path(r"C:\Programs\Demo")
        primary = str(folder / "Primary.exe")
        companion = str(folder / "Companion.exe")
        rule = ProcessRule(
            roots=(folder,),
            primary_names=("Primary.exe",),
            companion_names=("Companion.exe",),
            grace_seconds=3.0,
        )
        old_main = ProcessRecord(10, 1, primary, 100)
        old_companion = ProcessRecord(20, 1, companion, 100)
        old_child = ProcessRecord(21, 10, r"C:\Temp\preexisting-child.exe", 110)
        baseline = {10: old_main, 20: old_companion, 21: old_child}
        new_main = ProcessRecord(30, 1, primary, 200)
        new_companion = ProcessRecord(40, 1, companion, 200)
        current = {**baseline, 30: new_main, 40: new_companion}
        lifecycle = ProcessLifecycle()
        snapshots = iter((current, baseline, baseline))
        run = Mock()
        with patch.object(lifecycle, "snapshot", side_effect=lambda: next(snapshots)), \
                patch("lifecycle.subprocess.run", run), \
                patch("lifecycle.time.sleep"):
            result = lifecycle._cleanup_rules([rule], baseline)

        self.assertEqual([call.args[0][2] for call in run.call_args_list], ["30"])
        self.assertTrue(result.ok)
        self.assertEqual(result.terminated, [{"pid": 30, "path": primary}])
        self.assertEqual(result.remaining, [])

    def test_taskkill_failures_produce_readable_diagnostics_and_keep_remaining(self):
        folder = Path(r"C:\Programs\Demo")
        exe = str(folder / "Primary.exe")
        rule = ProcessRule(roots=(folder,))
        row = ProcessRecord(4321, 1, exe, 500)
        cases = (
            ("return code",
             subprocess.CompletedProcess([], 5, b"stdout detail", b"stderr detail"),
             ("taskkill 返回码 5", "stderr detail", "stdout detail", "仍残留进程")),
            ("timeout",
             subprocess.TimeoutExpired(["taskkill"], 15, output=b"out detail",
                                       stderr=b"err detail"),
             ("超时（15 秒）", "err detail", "out detail", "仍残留进程")),
            ("oserror", FileNotFoundError("taskkill missing"),
             ("无法运行 taskkill", "taskkill missing", "仍残留进程")),
        )
        for name, effect, expected in cases:
            with self.subTest(name=name):
                lifecycle = ProcessLifecycle()
                snapshots = iter(({4321: row}, {4321: row}, {4321: row}, {4321: row}))
                run = Mock(side_effect=effect) if isinstance(effect, BaseException) else Mock(
                    return_value=effect)
                logs = []
                with patch.object(lifecycle, "snapshot", side_effect=lambda: next(snapshots)), \
                        patch("lifecycle.subprocess.run", run), \
                        patch("lifecycle.time.sleep"):
                    result = lifecycle._cleanup_rules([rule], {}, logs.append)

                self.assertEqual(run.call_count, 3)
                self.assertFalse(result.ok)
                self.assertEqual(result.terminated, [])
                self.assertEqual(result.remaining, [{"pid": 4321, "path": exe}])
                for text in expected:
                    self.assertIn(text, result.error)
                self.assertTrue(any("尝试结束本轮进程 Primary.exe（PID 4321）" in line
                                    for line in logs))
                self.assertTrue(any("未能结束的进程" in line for line in logs))

    def test_taskkill_zero_exit_with_surviving_process_is_not_reported_terminated(self):
        folder = Path(r"C:\Programs\Demo")
        exe = str(folder / "Primary.exe")
        row = ProcessRecord(4321, 1, exe, 500)
        lifecycle = ProcessLifecycle()
        snapshots = iter(({4321: row}, {4321: row}, {4321: row}, {4321: row}))
        run = Mock(return_value=subprocess.CompletedProcess([], 0, b"SUCCESS", b""))
        with patch.object(lifecycle, "snapshot", side_effect=lambda: next(snapshots)), \
                patch("lifecycle.subprocess.run", run), \
                patch("lifecycle.time.sleep"):
            result = lifecycle._cleanup_rules([ProcessRule(roots=(folder,))], {})

        self.assertFalse(result.ok)
        self.assertEqual(result.terminated, [])
        self.assertEqual(result.remaining, [{"pid": 4321, "path": exe}])
        self.assertIn("taskkill 返回码 0，但进程仍存活", result.error)
        self.assertIn("仍残留进程", result.error)

    def test_transient_taskkill_failure_does_not_fail_cleanup_after_process_exits(self):
        folder = Path(r"C:\Programs\Demo")
        exe = str(folder / "Primary.exe")
        row = ProcessRecord(4321, 1, exe, 500)
        lifecycle = ProcessLifecycle()
        snapshots = iter(({4321: row}, {4321: row}, {}, {}))
        run = Mock(side_effect=(
            subprocess.CompletedProcess([], 1, b"", b"first attempt failed"),
            subprocess.CompletedProcess([], 0, b"", b""),
        ))
        logs = []
        with patch.object(lifecycle, "snapshot", side_effect=lambda: next(snapshots)), \
                patch("lifecycle.subprocess.run", run), \
                patch("lifecycle.time.sleep"):
            result = lifecycle._cleanup_rules([ProcessRule(roots=(folder,))], {}, logs.append)

        self.assertEqual(run.call_count, 2)
        self.assertTrue(result.ok)
        self.assertEqual(result.error, "")
        self.assertEqual(result.remaining, [])
        self.assertEqual(result.terminated, [{"pid": 4321, "path": exe}])
        self.assertTrue(any("taskkill 返回码 1" in line and "first attempt failed" in line
                            for line in logs))


if __name__ == "__main__":
    unittest.main()
