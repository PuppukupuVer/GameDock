"""本地模拟发布与分层安装。所有 HTTP 请求均由内存响应代替。"""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
import urllib.request
import zipfile


spec = importlib.util.spec_from_file_location(
    "desktop_update", Path(__file__).resolve().parents[1] / "desktop" / "update.py"
)
update = importlib.util.module_from_spec(spec)
spec.loader.exec_module(update)


def encode(value):
    return json.dumps(value).encode()


def manifest(files):
    return dict(update.LAYOUT, files={
        name: hashlib.sha256(data).hexdigest().upper() for name, data in files.items()
    })


def package(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return data.getvalue()


ENTRY = update.LAYOUT["entrypoint"]


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "old"
        self.local = {name: b"old" for name in update.REQUIRED}
        self.local["resources/sample"] = b"resource"
        self.remote = {**self.local, ENTRY: b"new"}
        for name, data in {**self.local, update.MANIFEST: encode(manifest(self.local)),
                           "GameDock.exe": b"exe", "update.py": b"updater"}.items():
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
        self.original = self.snapshot()
        self.publish()
        self.requests = []
        mock = patch.object(urllib.request, "build_opener")
        mock.start().return_value.open.side_effect = self.respond
        self.addCleanup(mock.stop)
        stdout = patch("sys.stdout", new_callable=io.StringIO)
        self.output = stdout.start()
        self.addCleanup(stdout.stop)

    def snapshot(self):
        return {p.relative_to(self.root): p.read_bytes()
                for p in self.root.rglob("*") if p.is_file()}

    def publish(self, description=None, contents=None):
        if contents is None:
            contents = {k: v for k, v in self.remote.items() if k.startswith("app/")}
        self.data = {update.MANIFEST: encode(description or manifest(self.remote)),
                     update.APP: package(contents)}
        self.release = dict(tag_name="v1", draft=False, prerelease=False, assets=[
            dict(name=name, size=len(body), digest="sha256:" + hashlib.sha256(body).hexdigest(),
                 browser_download_url=update.DOWNLOAD + "v1/" + name)
            for name, body in self.data.items()
        ])

    def respond(self, request, timeout):
        self.assertGreater(timeout, 0)
        url = request.full_url
        self.requests.append(url)
        if url == update.LATEST:
            data = encode(self.release)
        else:
            self.assertTrue(url.startswith(update.DOWNLOAD + "v1/"))
            data = self.data[url.rsplit("/", 1)[1]]
        response = io.BytesIO(data)
        response.status = 200
        return response

    def rejected(self):
        with self.assertRaises((ValueError, zipfile.BadZipFile)):
            update.run(self.root, "prepare")
        self.assertEqual(self.original, self.snapshot())
        self.assertEqual(list(self.root.parent.iterdir()), [self.root])

    def test_cli_defaults_to_check(self):
        with patch.object(update, "ROOT", self.root):
            self.assertEqual(update.main([]), 0)
        self.assertIn("prepare", self.output.getvalue())
        self.assertEqual(self.requests, [update.LATEST, update.DOWNLOAD + "v1/" + update.MANIFEST])
        self.assertEqual(list(self.root.parent.iterdir()), [self.root])

    def test_unchanged_skips_archive(self):
        self.publish(manifest(self.local))
        self.assertIsNone(update.run(self.root, "prepare"))
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(list(self.root.parent.iterdir()), [self.root])

    def test_only_latest_404_reports_unavailable(self):
        unavailable = update.HTTPError(update.LATEST, 404, "Not Found", {}, None)
        with patch.object(update, "ROOT", self.root), patch.object(update, "fetch", side_effect=unavailable), \
                patch("sys.stderr", new_callable=io.StringIO) as error:
            self.assertEqual(update.main(["check"]), 1)
            self.assertIn("暂无可访问的稳定版", error.getvalue())
            self.assertNotIn("无需更新", self.output.getvalue())
        missing_asset = update.HTTPError(update.DOWNLOAD + "v1/" + update.MANIFEST,
                                         404, "Not Found", {}, None)
        with patch.object(update, "fetch", side_effect=[encode(self.release), missing_asset]):
            with self.assertRaises(update.HTTPError):
                update.run(self.root, "check")

    def test_prepare_side_by_side(self):
        (self.root / "private.txt").write_bytes(b"unmanaged")
        before = self.snapshot()
        for _ in range(2):
            target = update.run(self.root, "prepare")
            self.assertEqual(target.parent, self.root.parent)
            self.assertFalse((target / "private.txt").exists())
            for name, data in self.remote.items():
                self.assertEqual((target / name).read_bytes(), data)
            for name in ("GameDock.exe", "update.py"):
                self.assertEqual((target / name).read_bytes(), (self.root / name).read_bytes())
            self.assertEqual((target / update.MANIFEST).read_bytes(), self.data[update.MANIFEST])
        self.assertEqual(len(list(self.root.parent.iterdir())), 3)
        self.assertEqual(self.snapshot(), before)

    def test_release_and_attachment_restrictions(self):
        for flag in ("draft", "prerelease"):
            self.publish()
            self.release[flag] = True
            self.rejected()
        for index in (0, 1):
            for key, value in (("digest", None), ("digest", "sha256:" + "0" * 64),
                               ("size", 99 * update.MIB), ("browser_download_url",
                                update.DOWNLOAD + "other/" + update.APP)):
                self.publish()
                self.release["assets"][index][key] = value
                self.rejected()
            self.publish()
            self.release["assets"].append(self.release["assets"][index])
            self.rejected()
            self.publish()
            self.release["assets"].pop(index)
            self.rejected()

    def test_reject_redirect_before_following(self):
        handler = update.GitHubRedirect()
        request = urllib.request.Request(update.DOWNLOAD + "v1/" + update.APP)
        for url in ("http://github.com/", "https://github.com.example.org/",
                    "https://github.com@untrusted.example/", "https://localhost/"):
            with self.assertRaises(ValueError):
                handler.redirect_request(request, None, 302, "", {}, url)

    def test_reject_changed_base_layers_and_layout(self):
        for name in ("runtime/python.exe", "resources/sample"):
            self.publish(manifest({**self.remote, name: b"changed"}))
            self.rejected()
        for changes in (dict(schema=True), dict(schema=2), dict(entrypoint="app/other.py")):
            self.publish({**manifest(self.remote), **changes})
            self.rejected()
        files = dict(self.remote)
        files.pop(ENTRY)
        self.publish(manifest(files))
        self.rejected()
        self.assertTrue(all(not url.endswith(".zip") for url in self.requests))

    def test_reject_corrupt_or_extra_local_files_before_network(self):
        extra = self.root / "app" / "extra"
        extra.write_bytes(b"extra")
        with self.assertRaises(ValueError):
            update.run(self.root, "prepare")
        extra.unlink()
        (self.root / "runtime/python.exe").write_bytes(b"bad")
        with self.assertRaises(ValueError):
            update.run(self.root, "prepare")
        self.assertFalse(self.requests)

    def test_reject_bad_archive_or_file_hash_and_cleanup(self):
        self.data[update.APP] += b"extra"
        self.rejected()
        self.publish()
        self.data[update.APP] = b"not a zip"
        self.release["assets"][1].update(size=9, digest="sha256:" + hashlib.sha256(b"not a zip").hexdigest())
        self.rejected()
        self.publish(manifest({**self.remote, ENTRY: b"wrong digest"}))
        self.rejected()
        self.publish()
        with patch.object(update, "MAX_EXPANDED", 1):
            self.rejected()

    def test_reject_unsafe_names_even_if_listed(self):
        for name in ("app/../../escaped", "app/./bad", "app//bad", "/app/abs", "app/C:/bad",
                     "app/conf:stream", "app/file.", "app/NUL.txt", "app/sub\\..\\escaped",
                     "app/x\x00y", ENTRY.replace("worker", "WORKER"), "update.py"):
            with self.subTest(name=name):
                self.publish(manifest({**self.remote, name: b"x"}))
                self.rejected()

    def test_reject_archive_traversal_and_links(self):
        files = {k: v for k, v in self.remote.items() if k.startswith("app/") and k != ENTRY}
        link = zipfile.ZipInfo(ENTRY)
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for name in (link, "../../escaped", "runtime/python.exe"):
            self.publish(contents={**files, name: b"new"})
            self.rejected()


if __name__ == "__main__":
    unittest.main()
