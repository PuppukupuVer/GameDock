"""在 Windows x64 生成包含本地服务、WebView2 宿主和通用网页的单文件 EXE。"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile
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
SKILL_PUBLISH_FILES = (
    "README.md",
    "gamedock-setup/SKILL.md",
    "gamedock-setup/agents/openai.yaml",
    "gamedock-setup/references/schema.md",
    "gamedock-setup/references/verification.md",
    "gamedock-setup/references/examples.md",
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
    print(f"已生成 {target_path}  ·  {len(entries)} 个 Skill 文件")


def bundle():
    payload = BUILD / "payload.zip"
    checks = []
    seen = set()
    with zipfile.ZipFile(payload, "w", compression=zipfile.ZIP_DEFLATED) as out:
        def add(name, data):
            if (".." in name.split("/") or name.startswith("/") or "\\" in name
                    or ":" in name or name in seen):
                raise ValueError(name)
            seen.add(name)
            item = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            compression = zipfile.ZIP_STORED if name.endswith((".zip", ".png", ".jpg")) \
                else zipfile.ZIP_DEFLATED
            out.writestr(item, data, compress_type=compression, compresslevel=5)
            checks.append(digest(data))

        with package("python") as src:
            for name in src.namelist():
                if name in ("python314._pth", "python.cat", "pythonw.exe"):
                    continue
                add(name, src.read(name))
        add("python314._pth", b"python314.zip\n.\nLib/site-packages\napp/game_tasks\napp\n")
        with package("pillow") as src:
            for name in src.namelist():
                if not name.endswith("/") and not name.endswith((".pyi", ".pyc")):
                    add("Lib/site-packages/" + name, src.read(name))
        with package("webview") as src:
            for name in (
                "lib/net462/Microsoft.Web.WebView2.Core.dll",
                "lib/net462/Microsoft.Web.WebView2.WinForms.dll",
                "runtimes/win-x64/native/WebView2Loader.dll",
            ):
                data = src.read(name)
                (BUILD / Path(name).name).write_bytes(data)
                add(Path(name).name, data)
            add("WebView2-LICENSE.txt", src.read("LICENSE.txt"))
        add("THIRD_PARTY_NOTICES.txt", (HERE / "THIRD_PARTY_NOTICES.txt").read_bytes())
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
                p.relative_to(SOURCE).as_posix() for p in SOURCE.glob(pattern)
                if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
            ))
        for name in files:
            add("app/game_tasks/" + name, (SOURCE / name).read_bytes())
        for relative, path in _skill_publish_entries(SKILLS):
            add("app/game_tasks/skills/" + relative, path.read_bytes())
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            add("app/" + name, (SOURCE.parent / name).read_bytes())
        add("app/LICENSES/ok-script-LICENSE.txt",
            (SOURCE.parent / "LICENSES" / "ok-script-LICENSE.txt").read_bytes())
    (BUILD / "files").write_text(
        "\n".join([digest(payload.read_bytes()), *checks]) + "\n", encoding="ascii"
    )
    print("已封装", len(seen), "个程序文件，未包含用户报告、截图、打卡及设备配置")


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


def compile_app():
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
    resources = ["/resource:payload.zip,bundle", "/resource:files,files"]
    references = ["/r:" + name + ".dll" for name in refs]
    subprocess.run(
        [*common, "/target:winexe", "/out:GameDock.exe", "/win32icon:GameDock.ico",
         "/win32manifest:" + str(HERE / "GameDock.manifest"),
         *resources, *references, *sources],
        cwd=BUILD, check=True,
    )
    # 自检进程由普通权限构建器启动。最终 EXE 请求管理员权限，因此另编一个
    # 不带提权清单的临时副本运行相同的包内自检，再部署正式的 requireAdministrator 版本。
    subprocess.run(
        [*common, "/target:winexe", "/out:GameDock.Test.exe",
         "/win32icon:GameDock.ico", *resources, *references, *sources],
        cwd=BUILD, check=True,
    )
    output = BUILD / "GameDock.exe"
    check = subprocess.run(
        [str(BUILD / "GameDock.Test.exe"), "--self-test"],
        timeout=180, capture_output=True,
        env=dict(os.environ, GAMEDOCK_BUILD_CHECK="1"),
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if check.returncode:
        raise RuntimeError(
            f"启动器自检失败 {check.returncode} "
            + check.stderr.decode("utf-8", "replace")
        )
    check_file = BUILD / "check" / "check.json"
    print("自检", check_file.read_text(encoding="utf-8-sig").strip())
    dest = DIST / "GameDock.exe"
    shutil.copy2(output, dest)
    print(f"已生成 {dest}  ·  {dest.stat().st_size / 1048576:.1f} MiB")
    return dest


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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--install", action="store_true", help="将通过自检的程序部署到当前用户桌面"
    )
    args = parser.parse_args()
    BUILD.mkdir(exist_ok=True)
    DIST.mkdir(exist_ok=True)
    compile_icon()
    bundle()
    create_skill_zip()
    result = compile_app()
    if args.install:
        install(result)
