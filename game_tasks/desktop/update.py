"""手动检查 GameDock 正式版，或在原目录旁准备新版。SHA-256 无法认证发布者。"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import stat
import sys
import tempfile
from typing import NamedTuple
from urllib.error import HTTPError
import urllib.request
from urllib.parse import quote, urlsplit
import zipfile


ROOT = Path(__file__).resolve().parent
LATEST = "https://api.github.com/repos/PuppukupuVer/GameDock/releases/latest"
DOWNLOAD = "https://github.com/PuppukupuVer/GameDock/releases/download/"
MANIFEST = "GameDock.manifest.json"
APP = "GameDock-app.zip"
LAYOUT = dict(schema=1, app="app", runtime="runtime", resources="resources",
              entrypoint="app/game_tasks/desktop/worker.py")
REQUIRED = {
    LAYOUT["entrypoint"], "app/game_tasks/panel.py", "app/game_tasks/web/index.html",
    "runtime/python.exe", "runtime/python314._pth", "runtime/WebView2Loader.dll",
    "runtime/Microsoft.Web.WebView2.Core.dll", "runtime/Microsoft.Web.WebView2.WinForms.dll",
}
MIB = 1024 * 1024
LIMITS = {MANIFEST: MIB, APP: 8 * MIB}
MAX_EXPANDED = 32 * MIB
HOST_FILES = ("GameDock.exe", "update.py")


class Release(NamedTuple):
    tag: str
    local: dict
    remote: dict
    manifest: bytes
    archive: dict
    host: dict


class GitHubRedirect(urllib.request.HTTPRedirectHandler):
    """在发送重定向请求前检查目的地。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if (req.full_url == LATEST or target.scheme != "https" or target.netloc not in
                {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}):
            raise ValueError("拒绝未经允许的下载重定向")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, limit):
    request = urllib.request.Request(url, headers={"User-Agent": "GameDock-Updater"})
    with urllib.request.build_opener(GitHubRedirect).open(request, timeout=20) as response:
        data = response.read(limit + 1)
        if response.status != 200 or len(data) > limit:
            raise ValueError("下载失败或响应过大")
        return data


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("JSON 包含重复键")
    return result


def latest():
    try:
        data = fetch(LATEST, MIB)
    except HTTPError as exc:
        if exc.code == 404:
            raise ValueError("暂无可访问的稳定版（GitHub HTTP 404），无法判断是否有更新。") from exc
        raise
    release = json.loads(data, object_pairs_hook=unique_keys)
    tag = release["tag_name"]
    if (release["draft"] is not False or release["prerelease"] is not False
            or not isinstance(tag, str) or not tag.isprintable() or tag in ("", ".", "..")):
        raise ValueError("未找到正式发布")
    assets = {}
    for name, limit in LIMITS.items():
        matches = [a for a in release["assets"] if a["name"] == name]
        if len(matches) != 1:
            raise ValueError("缺少或重复的发布附件 " + name)
        asset = matches[0]
        url = DOWNLOAD + quote(tag, safe="") + "/" + name
        if (asset["browser_download_url"] != url or type(asset["size"]) is not int
                or not 0 < asset["size"] <= limit
                or not re.fullmatch(r"sha256:[a-fA-F0-9]{64}", asset.get("digest") or "")):
            raise ValueError("发布附件地址、大小或 SHA-256 无效 " + name)
        assets[name] = asset
    return tag, assets


def download(asset):
    data = fetch(asset["browser_download_url"], asset["size"])
    if (len(data) != asset["size"]
            or "sha256:" + hashlib.sha256(data).hexdigest() != asset["digest"].lower()):
        raise ValueError("下载附件校验失败 " + asset["name"])
    return data


def parse_manifest(data):
    manifest = json.loads(data.decode("utf-8"), object_pairs_hook=unique_keys)
    files = manifest.pop("files")
    if (manifest != LAYOUT or type(manifest["schema"]) is not int or not isinstance(files, dict)
            or not REQUIRED <= files.keys() or len(files) > 4096):
        raise ValueError("分层清单不兼容或缺少必要文件，请使用完整便携包")
    seen = set()
    for name, digest in files.items():
        parts = name.split("/")
        if (not 2 <= len(parts) <= 16 or parts[0] not in ("app", "runtime", "resources")
                or name.lower() in seen or not re.fullmatch("[0-9A-F]{64}", digest)
                or any(not re.fullmatch(r"[a-zA-Z0-9_.-]+", p) or p.endswith(".")
                       or re.fullmatch(r"CON|PRN|AUX|NUL|COM\d|LPT\d", p.split(".")[0], re.I)
                       for p in parts)):
            raise ValueError("清单含无效路径、重复项或无效哈希")
        seen.add(name.lower())
    return files


def checked(path, directory=False):
    attrs = path.lstat()
    if (getattr(attrs, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR if directory else stat.S_ISREG)(attrs.st_mode)):
        raise ValueError("拒绝链接或异常文件 " + str(path))
    return attrs


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(MIB), b""):
            h.update(block)
    return h.hexdigest().upper()


def verify(root, files):
    remaining = files.copy()

    def walk(directory):
        checked(directory, directory=True)
        for path in directory.iterdir():
            if path.is_dir():
                walk(path)
                continue
            checked(path)
            name = path.relative_to(root).as_posix()
            if name not in remaining or digest(path) != remaining.pop(name):
                raise ValueError("安装文件未列入清单或校验失败 " + name)

    for layer in ("runtime", "resources", "app"):
        walk(root / layer)
    if remaining:
        raise ValueError("安装缺少文件 " + next(iter(remaining)))


def extract(data, target, files):
    allowed = {name for name in files if name.startswith("app/")}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if (len(archive.infolist()) != len(allowed)
                or sum(item.file_size for item in archive.infolist()) > MAX_EXPANDED):
            raise ValueError("应用包文件数量不符或解压大小超限")
        for item in archive.infolist():
            name = item.filename
            if (name != item.orig_filename or name not in allowed
                    or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG)
                    or item.external_attr & (stat.FILE_ATTRIBUTE_REPARSE_POINT | 0x10)
                    or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    or item.flag_bits & 1 or item.file_size > 8 * MIB):
                raise ValueError("应用包包含不允许的文件")
            allowed.remove(name)
            path = target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as output:
                output.write(archive.read(item))


def prepare(root, files, manifest, archive, *, host=None):
    if host is None:
        host = host_hashes(root)
    with tempfile.TemporaryDirectory(prefix=".GameDock-", dir=root.parent) as tmp:
        stage = Path(tmp) / "new"
        stage.mkdir()
        (stage / "resources").mkdir()
        # 宿主和更新脚本沿用本地可信副本，独立于三层清单。
        for name in HOST_FILES:
            source = root / name
            if not 0 < checked(source).st_size <= 8 * MIB:
                raise ValueError("宿主或更新脚本大小异常")
            (stage / name).write_bytes(source.read_bytes())
            if digest(stage / name) != host[name]:
                raise ValueError("复制失败 " + name)
        for name in files:
            if not name.startswith("app/"):
                path = stage / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as output:
                    output.write((root / name).read_bytes())
        extract(archive, stage, files)
        (stage / MANIFEST).write_bytes(manifest)
        verify(stage, files)
        destination = root.parent / Path(tmp).name.lstrip(".")
        if destination.exists():
            raise FileExistsError(destination)
        return stage.rename(destination)


def installation(root):
    checked(root, directory=True)
    if checked(root / MANIFEST).st_size > LIMITS[MANIFEST]:
        raise ValueError("本机清单过大")
    local = parse_manifest((root / MANIFEST).read_bytes())
    verify(root, local)
    return local


def host_hashes(root):
    hashes = {}
    for name in HOST_FILES:
        if not 0 < checked(root / name).st_size <= 8 * MIB:
            raise ValueError("宿主或更新脚本大小异常")
        hashes[name] = digest(root / name)
    return hashes


def check_release(root):
    local = installation(root)
    host = host_hashes(root)
    tag, assets = latest()
    manifest = download(assets[MANIFEST])
    remote = parse_manifest(manifest)
    if ({k: v for k, v in local.items() if not k.startswith("app/")}
            != {k: v for k, v in remote.items() if not k.startswith("app/")}):
        raise ValueError("运行时或资源不兼容，请使用完整便携包")
    return Release(tag, local, remote, manifest, assets[APP], host)


def prepare_release(root, release):
    # 复用用户确认过的附件 URL、大小和摘要。即使 latest 发生变化也不切换版本。
    if installation(root) != release.local or host_hashes(root) != release.host:
        raise ValueError("本机安装已变化，请重新检查")
    return prepare(root, release.remote, release.manifest, download(release.archive), host=release.host)


def verify_prepared(target, release):
    checked(target, directory=True)
    if {p.name for p in target.iterdir()} != {*HOST_FILES, MANIFEST, "runtime", "resources", "app"}:
        raise ValueError("新版目录内容已变化，请重新准备")
    if (checked(target / MANIFEST).st_size != len(release.manifest)
            or (target / MANIFEST).read_bytes() != release.manifest
            or host_hashes(target) != release.host):
        raise ValueError("新版清单、宿主或更新脚本校验失败，请重新准备")
    verify(target, release.remote)


def run(root, command):
    release = check_release(root)
    tag = release.tag
    if release.local == release.remote:
        print(f"与正式版 {tag} 的分层文件一致，无需更新。")
        return
    if command == "check":
        print(f"正式版 {tag} 的应用文件有变化，可用 prepare 准备新目录。")
        return
    if command != "prepare":
        raise ValueError("无效命令")
    destination = prepare_release(root, release)
    print(f"已准备正式版 {tag}。请核实来源，关闭旧版后手动切换，保留原目录以便回退。")
    print(destination)
    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", choices=("check", "prepare"), default="check")
    try:
        run(ROOT, parser.parse_args(argv).command)
    except Exception as exc:
        print(f"更新失败，原目录保留。{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
