"""桌面版与程序库隔离测试；使用临时文件和本地临时端口，不启动任何目标程序。"""
import json
from pathlib import Path
import re
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import catalog
from controllers import ControlError
import library
import panel


class TempRoot(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def write(self, relative, value):
        file = self.root / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return file


class ConsoleLayoutTests(unittest.TestCase):
    def test_task_list_layout_handles_narrow_panels(self):
        css = (panel.WEB / "style.css").read_text(encoding="utf-8")
        html = (panel.WEB / "index.html").read_text(encoding="utf-8")
        script = (panel.WEB / "app.js").read_text(encoding="utf-8")

        panel_rule = re.search(r"\.task-panel\{([^}]*)\}", css).group(1)
        self.assertIn("container-type:inline-size", panel_rule)
        cols_rule = re.search(r"\.cols\{([^}]*)\}", css).group(1)
        self.assertIn("align-items:stretch", cols_rule)
        task_rule = re.search(r"\.task\{([^}]*)\}", css).group(1)
        self.assertRegex(task_rule, r"flex:0 0 auto")
        title_rule = re.search(r"\.task h3\{([^}]*)\}", css).group(1)
        self.assertIn("white-space:nowrap", title_rule)
        self.assertIn("text-overflow:ellipsis", title_rule)
        meta_rule = re.search(r"\.task \.meta\{([^}]*)\}", css).group(1)
        self.assertIn("-webkit-line-clamp:2", meta_rule)
        self.assertRegex(css, r"@container\s+task-panel\s+\(max-width:\s*760px\)")
        tasks_rule = re.search(r"#tasks\{([^}]*)\}", css).group(1)
        self.assertIn("overflow-y:auto", tasks_rule)
        self.assertRegex(css, r"@media\(max-width:900px\)\{[^}]*\.cols\{grid-template-columns:1fr\}")
        self.assertIn("@media(max-width:640px)", css)
        tasks_tag = re.search(r'<div id="tasks"[^>]*>', html).group(0)
        self.assertIn('tabindex="0"', tasks_tag)
        self.assertIn('aria-label="任务列表"', tasks_tag)
        task = re.search(r"function taskRow\(.*?\n\}", script, re.S).group(0)
        self.assertIn('class="task-copy"', task)
        self.assertIn('title="${esc(task.title || task.name)}"', task)
        self.assertIn('title="${esc(desc)}"', task)


class LibraryTests(TempRoot):
    def setUp(self):
        super().setUp()
        self.binary = self.root / "模拟程序.exe"
        self.binary.touch()
        self.command = {"op": "add", "path": str(self.binary), "title": "测试程序"}
        self.key = library.game_id(self.binary)

    def test_native_registration_is_persistent_and_does_not_launch(self):
        with patch.object(catalog, "open_program") as launch:
            library.change(self.root, self.command)
            p = panel.Panel(self.root / "targets.json", self.root, {})
            row = p.state()["board"]["games"][-1]
            self.assertEqual(row["title"], "测试程序")
            self.assertTrue(row["custom"])
            self.assertEqual(row["options"][0]["paths"], [str(self.binary)])
            self.assertEqual(row["options"][0]["missing"], [])
            self.assertIsNone(row["marked"])
            launch.assert_not_called()

    def test_user_game_launch_only_from_saved_choice(self):
        library.change(self.root, self.command)
        extra = library.load(self.root)
        with self.assertRaises(ValueError):
            catalog.launch_task(self.key, str(self.binary), extra=extra)
        task = catalog.launch_task(self.key, "clean", extra=extra)
        with patch.object(catalog, "open_program") as launch:
            task.action(Mock(evidence={}))
            launch.assert_called_once_with(self.binary)
        self.assertEqual(catalog.read_marks(self.root), {})
        self.binary.unlink()
        with self.assertRaises(ControlError):
            task.action(Mock(evidence={}))

    def test_forgotten_game_keeps_exe_and_mark_on_readd(self):
        library.change(self.root, self.command)
        when = datetime(2026, 12, 22, 10, 20)
        catalog.mark(self.root, self.key, catalog.game_day(when), True, when,
                     extra=library.load(self.root))
        library.change(self.root, {"op": "forget", "key": self.key})
        self.assertTrue(self.binary.exists())
        self.assertFalse(library.load(self.root))
        self.assertNotIn(self.key, catalog.board(self.root, [], when)["week"][-1]["done"])
        library.change(self.root, self.command)
        board = catalog.board(self.root, [], when, extra=library.load(self.root))
        self.assertIn(self.key, board["week"][-1]["done"])
        self.assertEqual(board["games"][-1]["marked"], when.isoformat())

    def test_http_cannot_register_paths_or_forget_games(self):
        p = panel.Panel(self.root / "devices.json", self.root, {})
        for name in ("add", "forget", "add-game", "pick"):
            with self.assertRaises(ValueError):
                p.dispatch(dict(self.command, action=name))
        self.assertFalse(library.load(self.root))

    def test_rejects_bad_paths_bad_names_and_duplicates(self):
        for op in ({"path": "not-absolute.exe"}, {"path": r"\\server\share\app.exe"},
                   {"path": str(self.root / "file.cmd")},
                   {"path": str(self.root / "absent.exe")},
                   {"title": " "}, {"title": "a\nb"}, {"title": "x" * 37},
                   {"op": "forget", "key": "user-0000000000000000"}):
            with self.subTest(op=op), self.assertRaises(ValueError):
                library.change(self.root, dict(self.command, **op))
        library.change(self.root, self.command)
        with self.assertRaises(ValueError):
            library.change(self.root, self.command)

    def test_corrupt_custom_library_does_not_hide_other_games(self):
        self.write("library.json", {"user-bad": {"path": "other.exe"}})
        p = panel.Panel(self.root / "devices.json", self.root, {})
        self.assertIn("library.json", p.state()["error"])
        self.assertEqual(p.state()["board"]["games"], [])

    def test_assets_and_icon_routes_do_not_export_private_files(self):
        p = panel.Panel(self.root / "devices.json", self.root, {})
        server = panel.serve(p, 0)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        origin = "http://" + server.address
        for path in ("/desktop", "/app.js", "/style.css", "/logo.svg", "/desktop-version"):
            with urlopen(origin + path, timeout=5) as response:
                payload = response.read()
                self.assertGreater(len(payload), 0)
        with patch.object(panel.game_icons, "icon_png", return_value=b"icon"):
            with urlopen(origin + "/icons/user-0123456789abcdef.png", timeout=5) as response:
                self.assertEqual(response.read(), b"icon")
        for path in ("/icons/../targets.local.json", "/icons/%2f.png",
                     "/library.json", "/desktop/worker.py"):
            with self.assertRaises(HTTPError) as err:
                urlopen(origin + path, timeout=3)
            self.assertEqual(err.exception.code, 404)
            err.exception.close()


class BoardTests(TempRoot):
    def test_board_starts_empty_and_shows_manual_marks(self):
        when = datetime(2026, 12, 22, 10, 15)
        board = catalog.board(self.root, [], when)
        self.assertEqual(board["games"], [])
        self.assertEqual(board["automatic"], [])
        self.assertEqual(len(board["week"]), 7)

    def test_board_ignores_preflight_update_launch_and_incomplete_records(self):
        when = datetime(2026, 12, 22, 10, 15)
        records = [
            dict(task="sample", started_at=when.isoformat(timespec="seconds"),
                 status="done", preflight=True),
            dict(task="sample", started_at=when.isoformat(timespec="seconds"),
                 status="done", update_only=True),
            dict(task="launch-sample", started_at=when.isoformat(timespec="seconds"),
                 status="done"),
            dict(task="sample", started_at=when.isoformat(timespec="seconds"),
                 status="failed"),
        ]
        board = catalog.board(self.root, records, when)
        self.assertEqual(board["automatic"], [])
        self.assertFalse(any(row["done"] for row in board["week"]))


if __name__ == "__main__":
    unittest.main()
