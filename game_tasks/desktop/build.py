"""在 Windows x64 生成 GameDock 分层便携包或兼容的单文件 EXE。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile
from itertools import chain
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent
BUILD = HERE / ".build"
DIST = HERE / "dist"
FRAMEWORK = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319"
PACKAGES = {
    "python": (
        "https://www.python.org/ftp/python/3.14.6/python-3.14.6-embed-amd64.zip",
        "DF901E84A896FF1EE720AD03377E0C8D8C2244FDA79808AEEAFF6316DF1CB75C"),
    "pillow": (
        "https://files.pythonhosted.org/packages/f1/e0/492879f69d94f91f60fc8cd05ba03650e9520afebb2fb7aa12777d7c7f38/"
        "pillow-12.3.0-cp314-cp314-win_amd64.whl",
        "FDAFC9CCE40277E0F7A0FEABCE0EE50DD2FA1800F3B38015E51296B5E814048D"),
    "webview": (
        "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4402.50/"
        "microsoft.web.webview2.1.0.4402.50.nupkg",
        "CE932A5FC2E49A050839434EEC3D31F8FF0B7CB8E2FFCC79CB541B256F4B1F2B"),
}
APP_FILES = (
    "main.py",
    "runtime.py",
    "catalog.py",
    "panel.py",
    "lifecycle.py",
    "library.py",
    "game_icons.py",
    "input_policy.py",
    "profiles.py",
    "profile_cli.py",
    "desktop/worker.py",
)
SKILLS = SOURCE / "skills"
SKILL_ZIP = "GameDock-Skill.zip"
SKILL_LICENSES = ("LICENSE", "LICENSES/ok-script-LICENSE.txt", "THIRD_PARTY_NOTICES.md")
MANIFEST = "GameDock.manifest.json"
PORTABLE = "GameDock-portable.zip"
COMPONENTS = {
    "runtime": "GameDock-runtime-win-x64.zip",
    "app": "GameDock-app.zip",
    "resources": "GameDock-resources.zip",
}
LAYOUT = {
    "schema": 1,
    "runtime": "runtime",
    "app": "app",
    "resources": "resources",
    "entrypoint": "app/game_tasks/desktop/worker.py",
}
SKILL_PUBLISH_FILES = (
    "README.md",
    "gamedock-setup/SKILL.md",
    "gamedock-setup/agents/openai.yaml",
    "gamedock-setup/references/schema.md",
    "gamedock-setup/references/verification.md",
    "gamedock-setup/references/examples.md",
    "gamedock-setup/references/onboarding.md",
    "gamedock-setup/scripts/inspect_profiles.py",
    "gamedock-setup/scripts/run_profile_cli.ps1",
)


def digest(data):
    return hashlib.sha256(data).hexdigest().upper()


def package(key):
    url, expected = PACKAGES[key]
    path = BUILD / url.split("/")[-1]
    if not path.is_file():
        with urlopen(url, timeout=100) as stream:
            data = stream.read()
        if digest(data) != expected:
            raise ValueError("下载内容校验失败 " + path.name)
        path.write_bytes(data)
    if digest(path.read_bytes()) != expected:
        raise ValueError("缓存内容校验失败 " + path.name)
    return zipfile.ZipFile(path)


def _skill_publish_entries(root):
    root = Path(root)
    entries = []
    for relative in SKILL_PUBLISH_FILES:
        path = root / relative
        if not path.is_file():
            raise FileNotFoundError(f"Skill 源目录缺少必要文件：{relative}")
        entries.append((relative, path))
    return sorted(entries, key=lambda item: item[0])


def create_skill_zip(skills_root=None, target=None):
    root = Path(skills_root) if skills_root is not None else SKILLS
    target_path = Path(target) if target is not None else DIST / SKILL_ZIP
    entries = _skill_publish_entries(root)
    for name in SKILL_LICENSES:
        path = SOURCE.parent / name
        if not path.is_file():
            raise FileNotFoundError(f"Skill 源目录缺少必要许可证文件：{name}")
        entries.append((name, path))
    entries.sort(key=lambda item: item[0])
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=".GameDock-Skill-", suffix=".tmp", dir=str(target_path.parent)
    )
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        with zipfile.ZipFile(
                temp_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as out:
            for name, path in entries:
                item = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
                item.create_system = 0
                item.external_attr = 0o600 << 16
                out.writestr(
                    item, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=5
                )
        temp_path.replace(target_path)
    finally:
        temp_path.unlink(missing_ok=True)
    print(f"已生成 {target_path.name}  ·  {len(entries)} 个 Skill 文件")


def runtime_entries(*, embedded):
    with package("python") as src:
        for name in src.namelist():
            if name not in ("python314._pth", "python.cat", "pythonw.exe"):
                yield name, src.read(name)
    app = "app" if embedded else "../app"
    yield "python314._pth", f"python314.zip\n.\nLib/site-packages\n{app}/game_tasks\n{app}\n".encode()
    with package("pillow") as src:
        for name in src.namelist():
            if not name.endswith(("/", ".pyi", ".pyc")):
                yield "Lib/site-packages/" + name, src.read(name)
    with package("webview") as src:
        for name in (
            "lib/net462/Microsoft.Web.WebView2.Core.dll",
            "lib/net462/Microsoft.Web.WebView2.WinForms.dll",
            "runtimes/win-x64/native/WebView2Loader.dll",
        ):
            data = src.read(name)
            (BUILD / Path(name).name).write_bytes(data)
            yield Path(name).name, data
        yield "WebView2-LICENSE.txt", src.read("LICENSE.txt")
    yield "THIRD_PARTY_NOTICES.txt", (HERE / "THIRD_PARTY_NOTICES.txt").read_bytes()


def app_entries():
    files = list(APP_FILES)
    for pattern in (
        "controllers/*.py",
        "tasks/__init__.py",
        "web/*.js",
        "web/*.css",
        "web/index.html",
        "web/logo.svg",
    ):
        files.extend(sorted(
            p.relative_to(SOURCE).as_posix() for p in SOURCE.glob(pattern) if p.is_file()
        ))
    for name in files:
        yield "app/game_tasks/" + name, (SOURCE / name).read_bytes()
    for relative, path in _skill_publish_entries(SKILLS):
        yield "app/game_tasks/skills/" + relative, path.read_bytes()
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md", "LICENSES/ok-script-LICENSE.txt"):
        yield "app/" + name, (SOURCE.parent / name).read_bytes()


def write_archive(path, entries):
    hashes = {}
    seen = set()
    with zipfile.ZipFile(path, "w") as out:
        for name, data in entries:
            if (".." in name.split("/") or name.startswith("/") or "\\" in name
                    or ":" in name or name.casefold() in seen):
                raise ValueError(name)
            seen.add(name.casefold())
            item = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            if name.endswith("/"):
                item.external_attr = (0o40755 << 16) | 0x10
                out.writestr(item, b"")
                continue
            compression = zipfile.ZIP_STORED if name.endswith((".zip", ".png", ".jpg")) \
                else zipfile.ZIP_DEFLATED
            out.writestr(item, data, compress_type=compression, compresslevel=5)
            hashes[name] = digest(data)
    return hashes


def bundle():
    payload = BUILD / "payload.zip"
    checks = write_archive(payload, chain(runtime_entries(embedded=True), app_entries()))
    (BUILD / "files").write_text(
        "\n".join([digest(payload.read_bytes()), *checks.values()]) + "\n", encoding="ascii"
    )
    print("已封装", len(checks), "个程序文件，未包含用户报告、截图、打卡及设备配置")


def compile_icon():
    csc = str(FRAMEWORK / "csc.exe")
    common = [
        csc, "/nologo", "/platform:x64", "/optimize+", "/codepage:65001", "/utf8output"
    ]
    subprocess.run(
        [*common, "/out:Icon.exe", "/r:System.Xaml.dll",
         "/r:" + str(FRAMEWORK / "WPF/PresentationCore.dll"),
         "/r:" + str(FRAMEWORK / "WPF/WindowsBase.dll"), str(HERE / "Icon.cs")],
        cwd=BUILD, check=True,
    )
    subprocess.run([str(BUILD / "Icon.exe"), "GameDock.ico"], cwd=BUILD, check=True)


def compile_app(dest, *, embedded):
    csc = str(FRAMEWORK / "csc.exe")
    common = [
        csc, "/nologo", "/platform:x64", "/optimize+", "/codepage:65001", "/utf8output"
    ]
    refs = (
        "System.Windows.Forms",
        "System.Drawing",
        "System.IO.Compression",
        "System.IO.Compression.FileSystem",
        "System.Web.Extensions",
        "Microsoft.Web.WebView2.WinForms",
        "Microsoft.Web.WebView2.Core",
    )
    sources = [str(HERE / "Program.cs"), str(HERE / "LauncherWindow.cs")]
    resources = ["/resource:payload.zip,bundle", "/resource:files,files"] if embedded else []
    references = ["/r:" + name + ".dll" for name in refs]
    manifest = HERE / "GameDock.manifest"
    if not embedded:
        xml = manifest.read_text(encoding="utf-8").replace(
            'level="requireAdministrator"', 'level="asInvoker"'
        )
        if 'level="asInvoker"' not in xml or "requireAdministrator" in xml:
            raise ValueError("分层宿主必须使用 asInvoker 权限")
        manifest = BUILD / "GameDock.split.manifest"
        manifest.write_text(xml, encoding="utf-8")
    subprocess.run(
        [*common, "/target:winexe", "/out:" + str(dest), "/win32icon:GameDock.ico",
         "/win32manifest:" + str(manifest),
         *resources, *references, *sources],
        cwd=BUILD, check=True,
    )
    if not embedded:
        return
    # 自检进程由普通权限构建器启动。最终 EXE 请求管理员权限，因此另编一个
    # 不带提权清单的临时副本运行相同的包内自检，再部署正式的 requireAdministrator 版本。
    subprocess.run(
        [*common, "/target:winexe", "/out:GameDock.Test.exe",
         "/win32icon:GameDock.ico", *resources, *references, *sources],
        cwd=BUILD, check=True,
    )
    self_test(BUILD / "GameDock.Test.exe")


def self_test(exe):
    check = subprocess.run(
        [str(exe), "--self-test"],
        timeout=180, capture_output=True,
        env=dict(os.environ, GAMEDOCK_BUILD_CHECK="1"),
        cwd=exe.parent,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if check.returncode:
        raise RuntimeError(
            f"启动器自检失败 {check.returncode} "
            + check.stderr.decode("utf-8", "replace")
        )
    check_file = exe.parent / "check" / "check.json"
    result = json.loads(check_file.read_text(encoding="utf-8-sig"))
    if result.get("op") != "check" or Path(result["data"]) != exe.parent / "check/data/game_tasks":
        raise RuntimeError(f"自检未使用隔离数据目录：{result}")
    print("自检", result)


def install(source):
    import winreg
    with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
        desktop = Path(os.path.expandvars(winreg.QueryValueEx(key, "Desktop")[0]))
    target = desktop / source.name
    if target.exists() and (
            target.is_symlink() or b"GameDock.Desktop" not in target.read_bytes()
            and "GameDock.Desktop".encode("utf-16le") not in target.read_bytes()):
        raise FileExistsError(f"桌面已有同名文件，请先确认 {target}")
    with tempfile.NamedTemporaryFile(
            dir=desktop, prefix=".GameDock-", suffix=".tmp", delete=False) as temp:
        with source.open("rb") as file:
            shutil.copyfileobj(file, temp)
    pending = Path(temp.name)
    try:
        if digest(pending.read_bytes()) != digest(source.read_bytes()):
            raise ValueError("桌面副本校验失败")
        pending.replace(target)
    finally:
        pending.unlink(missing_ok=True)
    print("已部署", target)


def previous_manifest():
    path = DIST / MANIFEST
    if not path.is_file():
        raise FileNotFoundError("--app-only 需先运行一次 --split 或提供配套的 " + str(path))
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(manifest, dict) or type(manifest.get("schema")) is not int
            or any(manifest.get(k) != v for k, v in LAYOUT.items())):
        raise ValueError("已有分层清单与当前布局不兼容，请重新运行 --split")
    files = manifest.get("files")
    required = {
        "runtime/python.exe", "runtime/python314._pth", "runtime/WebView2Loader.dll",
        "runtime/Microsoft.Web.WebView2.Core.dll", "runtime/Microsoft.Web.WebView2.WinForms.dll",
        LAYOUT["entrypoint"],
    }
    if not isinstance(files, dict) or not required <= files.keys():
        raise ValueError("已有分层清单缺少必要文件")
    for name, value in files.items():
        parts = name.split("/")
        if (len(parts) < 2 or parts[0] not in COMPONENTS or set(parts) & {"", ".", ".."}
                or "\\" in name or ":" in name or not isinstance(value, str)
                or len(value) != 64 or not set(value) <= set("0123456789ABCDEF")):
            raise ValueError("已有分层清单中存在无效条目：" + name)
    manifest["files"] = {k: v for k, v in files.items() if not k.startswith("app/")}
    return manifest


def portable_entries(stage):
    for name in ("GameDock.exe", MANIFEST):
        yield name, (stage / name).read_bytes()
    # 更新器和宿主同级，独立于可替换的组件及其文件清单。
    yield "update.py", (HERE / "update.py").read_bytes()
    for name in COMPONENTS.values():
        with zipfile.ZipFile(stage / name) as src:
            for member in src.namelist():
                yield member, src.read(member)


def split_package(stage, *, app_only):
    manifest = previous_manifest() if app_only else dict(LAYOUT, files={})
    files = manifest["files"]
    if not app_only:
        runtime = (("runtime/" + name, data) for name, data in runtime_entries(embedded=False))
        files.update(write_archive(stage / COMPONENTS["runtime"], runtime))
        write_archive(stage / COMPONENTS["resources"], [("resources/", b"")])
    files.update(write_archive(stage / COMPONENTS["app"], app_entries()))
    (stage / MANIFEST).write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    if app_only:
        return
    compile_app(stage / "GameDock.exe", embedded=False)
    write_archive(stage / PORTABLE, portable_entries(stage))
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(stage / PORTABLE) as archive:
            archive.extractall(tmp)
        self_test(Path(tmp) / "GameDock.exe")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--split", action="store_true", help="生成分层包和完整便携包（默认）")
    mode.add_argument("--embedded", action="store_true", help="在 dist/embedded 下生成单文件兼容包")
    mode.add_argument("--app-only", action="store_true", help="仅重建 app 包并更新已有分层清单")
    mode.add_argument("--skill-only", action="store_true", help="仅生成独立 Skill 包")
    parser.add_argument("--install", action="store_true", help="仅限 --embedded，将单文件部署到桌面")
    args = parser.parse_args()
    if args.install and not args.embedded:
        parser.error("--install 仅适用于 --embedded；分层版请完整解压 " + PORTABLE)
    if args.skill_only:
        create_skill_zip()
        return
    output = DIST / "embedded" if args.embedded else DIST
    output.mkdir(parents=True, exist_ok=True)
    if not args.app_only:
        BUILD.mkdir(exist_ok=True)
        compile_icon()
    # 成功完成打包及自检后才发布产物，避免失败时覆盖上一次可用版本。
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        stage = Path(tmp)
        if args.embedded:
            bundle()
            compile_app(stage / "GameDock.exe", embedded=True)
        else:
            split_package(stage, app_only=args.app_only)
        if not args.app_only:
            create_skill_zip(target=stage / SKILL_ZIP)
        for path in sorted(stage.iterdir(), key=lambda p: (p.name == MANIFEST, p.name)):
            dest = path.replace(output / path.name)
            print(f"已生成 {dest}  ·  {dest.stat().st_size:,} 字节")
    if args.install:
        install(output / "GameDock.exe")


if __name__ == "__main__":
    main()
