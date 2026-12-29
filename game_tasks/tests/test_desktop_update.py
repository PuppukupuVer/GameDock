"""桌面更新协议。临时分层安装、模拟发布，不联网、不启动宿主。"""
import hashlib
import io
import json
from pathlib import Path
from queue import Queue
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from unittest.mock import Mock

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE))
sys.path.insert(0, str(SOURCE / "tests"))
from desktop import worker
from test_update import ENTRY, encode, manifest, package, update


class DesktopUpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = base / "old"
        self.panel = worker.Panel(base / "targets.json", base / "run", {})
        local = {name: b"old" for name in update.REQUIRED}
        local["resources/sample"] = b"resource"
        self.remote = {**local, ENTRY: b"new"}
        for name, body in {**local, "GameDock.exe": b"exe",
                           "update.py": (SOURCE / "desktop/update.py").read_bytes(),
                           update.MANIFEST: encode(manifest(local))}.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        with patch.object(worker, "__file__", str(self.root / ENTRY)), \
                patch.object(sys, "executable", str(self.root / "runtime/python.exe")):
            self.session = worker.DesktopUpdate(self.panel, True)
        self.api = self.session.updater
        self.assertIsNotNone(self.api, self.session.status)
        self.assertEqual(self.api.ROOT, self.root)
        self.requests = []
        self.api.fetch = self.fetch
        self.publish()
        self.messages = Queue()
        output = patch.object(worker, "send", lambda op, **fields: self.messages.put(dict(op=op, **fields)))
        output.start()
        self.addCleanup(output.stop)

    def publish(self):
        self.data = {
            update.MANIFEST: encode(manifest(self.remote)),
            update.APP: package({k: v for k, v in self.remote.items() if k.startswith("app/")}),
        }
        self.release = dict(tag_name="v1", draft=False, prerelease=False, assets=[
            dict(name=name, size=len(body), digest="sha256:" + hashlib.sha256(body).hexdigest(),
                 browser_download_url=update.DOWNLOAD + "v1/" + name)
            for name, body in self.data.items()
        ])

    def fetch(self, url, limit):
        self.requests.append(url)
        if url == update.LATEST:
            return encode(self.release)
        self.assertTrue(url.startswith(update.DOWNLOAD + "v1/"))
        return self.data[url.rsplit("/", 1)[1]]

    def receive(self, state):
        message = self.messages.get(timeout=5)
        self.assertEqual(set(message), {"op", "state", "text", "tag", "path"})
        self.assertTrue(all(isinstance(v, str) for v in message.values()))
        self.assertEqual(message["op"], "dock-update")
        self.assertEqual(message["state"], state, message)
        if state not in ("ready", "restarting"):
            self.assertEqual(message["path"], "")
        return message

    def request(self, action, state, **extra):
        self.session.dispatch(dict(op="dock-update", action=action, **extra))
        return self.receive(state)

    def check(self):
        self.request("check", "checking")
        self.assertEqual(self.receive("available")["tag"], "v1")

    def prepare(self):
        self.check()
        self.request("prepare", "preparing")
        return Path(self.receive("ready")["path"])

    def test_source_embedded_and_shared_server_disabled(self):
        self.assertIsNone(worker.load_updater())
        with patch.object(sys, "executable", str(self.root / "python.exe")), \
                patch.object(worker, "__file__", str(self.root / ENTRY)):
            self.assertIsNone(worker.load_updater())
        with patch.object(worker, "load_updater") as load:
            self.session = worker.DesktopUpdate(self.panel, False)
            self.request("check", "unsupported")
            load.assert_not_called()

    def test_stdin_only_and_no_external_arguments(self):
        with self.assertRaises(ValueError):
            self.panel.dispatch({"action": "dock-update"})
        self.request("status", "idle")
        self.request("check", "error", url="https://invalid.example/")
        self.request("prepare", "error")
        self.request("restart", "error", path=str(self.root))
        self.assertFalse(self.requests)
        self.assertFalse(self.panel.closing)
        stream = io.TextIOWrapper(io.BytesIO(b'{"op":"dock-update","action":"status"}\n'))
        with patch.object(sys, "stdin", stream), patch.object(sys, "stdout"), \
                patch.object(sys, "argv", ["worker.py"]), patch.object(worker, "connect", return_value=None), \
                patch.object(worker, "data_path", return_value=self.root.parent / "test-data"):
            worker.main()
        self.assertEqual(self.messages.get(timeout=1)["op"], "ready")
        self.receive("unsupported")

    def test_current_skips_download(self):
        self.remote[ENTRY] = b"old"
        self.publish()
        self.request("check", "checking")
        self.receive("current")
        self.request("prepare", "error")
        self.assertEqual(len(self.requests), 2)

    def test_serial_background_check_and_busy(self):
        self.panel.jobs["job"] = {"id": 1}
        self.request("check", "error")
        self.panel.jobs.clear()
        self.panel.queue = {}
        self.request("check", "error")
        self.panel.queue = None
        self.assertFalse(self.requests)
        resume = threading.Event()
        original = self.api.latest

        def delayed():
            self.assertTrue(resume.wait(5))
            return original()

        self.api.latest = delayed
        try:
            self.request("check", "checking")
            self.request("status", "checking")
            self.request("check", "error")
            self.request("prepare", "error")
        finally:
            resume.set()
        self.receive("available")
        self.panel.closing = True
        self.request("prepare", "error")

    def test_pinned_release_and_atomic_restart(self):
        self.check()
        self.release["tag_name"] = "v2"
        self.request("prepare", "preparing")
        ready = self.receive("ready")
        self.assertEqual(ready["tag"], "v1")
        target = Path(ready["path"])
        self.assertTrue(target.is_absolute())
        self.assertEqual(target.parent, self.root.parent)
        self.assertEqual((target / ENTRY).read_bytes(), b"new")
        self.assertEqual(self.requests.count(update.LATEST), 1)
        self.request("restart", "error", path=str(self.root))
        self.assertEqual(self.request("status", "ready"), ready)
        self.assertEqual(self.request("restart", "restarting")["path"], str(target))
        self.assertTrue(self.panel.closing)
        with self.assertRaisesRegex(ValueError, "控制台忙"):
            self.panel.dispatch(dict(action="start", mode="check"))

    def test_archive_replaced_after_check(self):
        self.check()
        self.data[update.APP] = b"x" * len(self.data[update.APP])
        self.request("prepare", "preparing")
        self.assertIn("校验失败", self.receive("error")["text"])
        self.request("restart", "error")
        self.assertEqual(list(self.root.parent.glob("GameDock-*")), [])

    def test_new_check_invalidates_ready_even_on_failure(self):
        target = self.prepare()
        self.api.fetch = lambda url, limit: b"invalid"
        self.request("check", "checking")
        self.assertEqual(self.receive("error")["tag"], "")
        self.request("restart", "error")
        self.request("prepare", "error")
        self.assertFalse(self.panel.closing)
        self.assertTrue(target.is_dir())

    def test_preparing_blocks_duplicate_actions_and_pins_host(self):
        self.check()
        resume = threading.Event()
        original = self.api.download

        def delayed(asset):
            self.assertTrue(resume.wait(5))
            (self.root / "GameDock.exe").write_bytes(b"changed")
            return original(asset)

        self.api.download = delayed
        try:
            self.request("prepare", "preparing")
            self.request("status", "preparing")
            for action in ("restart", "prepare", "check"):
                self.request(action, "error")
        finally:
            resume.set()
        self.assertIn("GameDock.exe", self.receive("error")["text"])
        self.assertEqual(list(self.root.parent.glob("GameDock-*")), [])

    def test_busy_during_restart_verification(self):
        self.prepare()
        original = self.api.verify_prepared

        def verify(target, release):
            original(target, release)
            with self.panel.lock:
                self.panel.jobs["job"] = {"id": 1}

        self.api.verify_prepared = verify
        self.request("restart", "error")
        self.assertFalse(self.panel.closing)

    def test_revalidate_ready_directory(self):
        for name in ("GameDock.exe", "update.py", update.MANIFEST, ENTRY, "runtime/python.exe",
                     "resources/sample", "extra.dll"):
            with self.subTest(name=name):
                target = self.prepare()
                (target / name).write_bytes(b"changed")
                self.request("restart", "error")
                self.assertFalse(self.panel.closing)

    def test_main_exits_after_restarting(self):
        panel = Mock()
        panel.active = None
        stream = io.TextIOWrapper(io.BytesIO(b'{}\n'))
        session = Mock(status={"state": "restarting"})
        with patch.object(sys, "stdin", stream), patch.object(sys, "stdout"), \
                patch.object(worker, "Panel", return_value=panel), \
                patch.object(worker, "connect", return_value=None), \
                patch.object(worker, "DesktopUpdate", return_value=session), \
                patch.object(worker, "data_path", return_value=self.root):
            worker.main()
        self.assertEqual(self.messages.get(timeout=1)["op"], "ready")


if __name__ == "__main__":
    unittest.main()
