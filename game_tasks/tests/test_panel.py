"""本机服务通用测试；使用临时目录和模拟设备，不接触真实窗口或设备。"""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from panel import Panel, serve
from runtime import Task


class PanelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.panel = Panel(self.root / "targets.json", self.root / "run", {})
        self.save = dict(action="save", name="phone", edit=False,
                         config={"type": "adb", "serial": "fake"})
        self.panel.dispatch(self.save)
        self.start = dict(action="start", target="phone", mode="check")
        mock = patch("controllers.adb.AdbController._grab",
                     return_value=Image.new("RGB", (40, 30), "navy"))
        self.grab = mock.start()
        self.addCleanup(mock.stop)

    def wait_idle(self):
        stop = time.monotonic() + 3
        while time.monotonic() < stop:
            data = self.panel.dispatch({"action": "state"})
            if not data["active"]:
                return data
            time.sleep(.02)
        self.fail("运行器没有结束")

    def test_config_write_and_preserve(self):
        with self.assertRaises(ValueError):
            self.panel.dispatch(self.save)
        with self.assertRaises(ValueError):
            self.panel.dispatch(dict(self.save, edit=True,
                                     config=dict(self.save["config"], adb="other")))
        self.panel.dispatch(dict(self.save, name="pc",
                                 config={"type": "windows", "title": "窗口"}))
        self.panel.dispatch(dict(action="delete", name="pc"))
        self.assertEqual(self.panel.targets(), {"phone": self.save["config"]})

    def test_windows_input_is_validated_and_persisted(self):
        config = {"type": "windows", "title": "窗口", "input": "postmessage"}
        self.panel.dispatch(dict(action="save", name="pc", edit=False, config=config))
        self.assertEqual(self.panel.targets()["pc"], config)
        with self.assertRaises(ValueError):
            self.panel.dispatch(dict(action="save", name="bad", edit=False,
                                     config=dict(config, input="unknown")))

    def test_input_state_is_empty_and_game_input_is_not_a_device(self):
        state = self.panel.dispatch({"action": "state"})
        self.assertEqual(state["game_inputs"], [])
        self.assertNotIn("game_input", [row["name"] for row in state["targets"]])
        self.assertEqual(state["input_modes"], ["front", "postmessage"])

    def test_save_inputs_validates_keys_and_values(self):
        import library
        binary = self.root / "Example.exe"
        binary.touch()
        library.change(self.panel.root, {"op": "add", "path": str(binary), "title": "示例程序"})
        key = library.game_id(binary)
        reply = self.panel.dispatch(dict(action="save_inputs",
                                         inputs={key: "postmessage"}))
        self.assertEqual([row["key"] for row in reply["inputs"]], [key])
        self.assertEqual(reply["inputs"][0]["saved"], "postmessage")
        saved = json.loads(self.panel.local.read_text(encoding="utf-8"))
        self.assertEqual(saved["game_input"], {key: "postmessage"})
        with self.assertRaises(ValueError):
            self.panel.dispatch(dict(action="save_inputs", inputs={key: "unknown"}))
        with self.assertRaises(ValueError):
            self.panel.dispatch(dict(action="save_inputs", inputs=[]))
        with self.assertRaises(ValueError):
            self.panel.dispatch(dict(action="save", name="game_input", edit=False,
                                     config={"type": "windows", "title": "x"}))

    def test_screen_check_and_record(self):
        self.panel.dispatch(self.start)
        state = self.wait_idle()
        self.assertEqual(state["counts"]["done"], 1)
        rec = state["preview"]
        self.assertEqual(rec["size"], [40, 30])
        detail = self.panel.dispatch(dict(action="detail", id=rec["id"]))
        self.assertEqual(detail["frames"], ["screen.png"])
        self.assertIn("done", detail["logs"][-1])
        self.assertTrue(self.panel.image(rec["id"], "screen.png").startswith(b"\x89PNG"))
        for key, name in [("..", "screen.png"), (rec["id"], "../other.png"),
                          (rec["id"], "report.json")]:
            with self.assertRaises(ValueError):
                self.panel.image(key, name)

    def test_registered_task_requires_confirmation(self):
        self.panel.tasks["sample"] = Task("phone", lambda ctx: "ok")
        request = dict(self.start, mode="run", task="sample")
        with self.assertRaises(ValueError):
            self.panel.dispatch(request)
        self.grab.assert_not_called()
        self.panel.dispatch(dict(request, execute=True))
        self.assertEqual(self.wait_idle()["records"][0]["task"], "sample")

    def test_stop_interrupts_wait(self):
        ready = threading.Event()

        def action(ctx):
            ready.set()
            ctx.wait_for("目标", lambda _: False, timeout=6, interval=5)

        self.panel.tasks["sample"] = Task("phone", action)
        self.panel.dispatch(dict(self.start, mode="run", task="sample", execute=True))
        self.assertTrue(ready.wait(2))
        for request in [self.start, {"action": "shutdown"}, {"action": "stop", "id": "stale"}]:
            with self.assertRaises(ValueError):
                self.panel.dispatch(request)
        self.panel.dispatch(dict(action="stop", id=self.panel.active["id"]))
        self.assertEqual(self.wait_idle()["records"][0]["status"], "cancelled")

    def test_shutdown_returns_response_and_stops_server(self):
        server = serve(self.panel, 0)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            origin = "http://" + server.address
            request = Request(
                origin + "/api", data=b'{"action":"shutdown"}', method="POST",
                headers={"Content-Type": "application/json", "Origin": origin,
                         "X-GameDock": "1"},
            )
            with urlopen(request, timeout=3) as response:
                self.assertEqual(response.status, 200)
            thread.join(3)
            self.assertFalse(thread.is_alive(), "shutdown 不能在请求线程内等待自身")
            self.assertTrue(self.panel.closing)
        finally:
            server.shutdown()
            thread.join(3)
            server.server_close()

    def test_library_program_can_be_marked_and_killed(self):
        binary = self.root / "Example.exe"
        binary.touch()
        with patch.object(self.panel.lifecycle, "cleanup_game",
                          return_value=Mock(ok=True, terminated=[])) as cleanup:
            key = "user-" + __import__("hashlib").sha256(
                __import__("os").path.normcase(str(binary)).encode("utf-8")
            ).hexdigest()[:16]
            from library import change
            change(self.panel.root, {"op": "add", "path": str(binary), "title": "示例程序"})
            reply = self.panel.dispatch(dict(action="mark", game=key,
                                             day=self.panel.state()["board"]["day"], done=True))
            self.assertTrue(reply["done"])
            killed = self.panel.dispatch({"action": "kill", "game": key})
            self.assertTrue(killed["ok"])
            cleanup.assert_called_once()

    def test_profiles_import_and_board(self):
        document = {
            "schema": 1,
            "profiles": [{
                "title": "示例程序",
                "game": {"launcher": str(self.root / "Example.exe")},
                "scripts": [],
            }],
        }
        result = self.panel.dispatch({"action": "import_profiles", "document": document})
        self.assertEqual(result["profiles"], 1)
        state = self.panel.dispatch({"action": "state"})
        self.assertTrue(any(game["profile"] for game in state["board"]["games"]))

    def test_server_origin_and_static_files(self):
        server = serve(self.panel, 0)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        url = "http://" + server.address
        for path in ["/", "/app.js", "/style.css", "/logo.svg"]:
            with urlopen(url + path, timeout=3) as response:
                self.assertEqual(response.status, 200)
                self.assertTrue(response.read())
        with self.assertRaises(HTTPError) as missing:
            urlopen(url + "/targets.local.json", timeout=3)
        missing.exception.close()
        data = b'{"action":"state"}'
        headers = {"Content-Type": "application/json", "X-GameDock": "1"}
        for origin in ["", "https://example.org"]:
            with self.assertRaises(HTTPError) as raised:
                urlopen(Request(url + "/api", data, dict(headers, Origin=origin)), timeout=3)
            self.assertEqual(raised.exception.code, 403)
            raised.exception.close()
        with urlopen(Request(url + "/api", data, dict(headers, Origin=url)), timeout=3) as response:
            self.assertEqual(json.load(response)["targets"][0]["name"], "phone")


if __name__ == "__main__":
    unittest.main()
