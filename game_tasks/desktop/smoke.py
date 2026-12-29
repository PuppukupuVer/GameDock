"""打包后的隔离冒烟测试。

用包内运行时、临时目录和系统分配的端口验证真实 HTTP、宿主管道与通用
profile 机制；不启动任何真实游戏、设备、UAC 或输入。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.request import ProxyHandler, Request, build_opener
import zipfile

BUILD = Path(__file__).resolve().parent / ".build"
DIST = BUILD.parent / "dist"
SCRIPT = """
import json
import sys
from pathlib import Path
import desktop.worker as host

host.PORT = 0
host.data_path = lambda: Path(sys.argv[1])
host.main()
"""
PRIVATE_DATA_NAMES = {"profiles.json", "library.json", "targets.local.json"}
TEXT_SUFFIXES = {
    ".py", ".js", ".css", ".html", ".md", ".yaml", ".yml", ".txt", ".cs",
    ".ps1", ".json", ".xml", ".ini", ".cfg", ".toml", ".csv", ".svg",
}
# 包内只允许通用模块。用白名单而不是旧名称黑名单，既避免在公开源码里
# 留下已删除功能的名称，也能拦住任何新增的专用模块。
APP_MODULES = {
    "catalog.py",
    "game_icons.py",
    "input_policy.py",
    "library.py",
    "lifecycle.py",
    "main.py",
    "panel.py",
    "profile_cli.py",
    "profiles.py",
    "runtime.py",
}
CONTROLLER_MODULES = {
    "controllers/__init__.py",
    "controllers/activation.py",
    "controllers/adb.py",
    "controllers/base.py",
    "controllers/capture.py",
    "controllers/win32.py",
    "controllers/windows.py",
}
SITE_PACKAGES = ("PIL", "pillow-12.3.0.dist-info")
WEB_FILES = {"index.html", "app.js", "style.css", "logo.svg"}
SKILL_FILES = (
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
SKILL_LICENSE_FILES = {"LICENSE", "LICENSES/ok-script-LICENSE.txt", "THIRD_PARTY_NOTICES.md"}
SKILL_ZIP_FILES = tuple(sorted((*SKILL_FILES, *SKILL_LICENSE_FILES)))


def author_markers():
    source = BUILD.parent.parent.resolve()
    workspace = source.parent.resolve()
    user_profile = Path(os.environ.get("USERPROFILE") or str(Path.home())).resolve()
    user_name = os.environ.get("USERNAME") or user_profile.name
    markers = set()
    for path in (source, workspace, user_profile):
        text = str(path)
        markers.update((text, text.replace("\\", "/"), text.replace("\\", "\\\\")))
    markers = {marker for marker in markers if marker}
    if len(user_name) >= 4:
        user_markers = (
            f"{user_name}\\", f"{user_name}/", f"{user_name}_", f"{user_name}-",
            f"\\{user_name}\\", f"/{user_name}/",
        )
        markers.update(user_markers)
        markers.update(marker.casefold() for marker in user_markers)
    return markers


def packaged_text_files(root):
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() in TEXT_SUFFIXES:
            yield path


def exercise(root, runtime):
    worker = subprocess.Popen(
        [str(runtime / "python.exe"), "-B", "-u", "-c", SCRIPT, str(root)],
        cwd=runtime, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        def exchange(message=None):
            if message:
                worker.stdin.write(
                    json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n"
                )
                worker.stdin.flush()
            return json.loads(worker.stdout.readline())

        ready = exchange()
        assert ready["owner"] and ready["op"] == "ready"
        base = f"http://127.0.0.1:{ready['port']}"
        direct = build_opener(ProxyHandler({}))

        def api(action, **args):
            data = json.dumps(dict(action=action, **args)).encode()
            req = Request(
                base + "/api", data=data,
                headers={
                    "Content-Type": "application/json",
                    "Origin": base,
                    "X-GameDock": "1",
                },
            )
            with direct.open(req, timeout=5) as res:
                return json.load(res)

        for route in ("/desktop", "/style.css", "/app.js", "/logo.svg",
                      "/icons/generic.png", "/desktop-version"):
            with direct.open(base + route, timeout=5) as res:
                assert res.status == 200
                assert res.read(8)

        state = api("state")
        assert state["queue"] is None and state["queue_order"] == []
        assert state["board"]["games"] == []
        assert state["game_inputs"] == []
        assert state["tasks"] == []
        assert state["records"] == []
        assert state["targets"] == []

        program = root / "临时启动器.exe"
        program.touch()
        reply = exchange(dict(op="add", path=str(program), title="临时程序"))
        assert reply["ok"], reply
        state = api("state")
        assert [g["title"] for g in state["board"]["games"]] == ["临时程序"]
        item = state["board"]["games"][0]
        assert item["custom"] and not item["profile"]
        assert bool(item["marked"]) is False
        api("mark", game=item["id"], day=state["board"]["day"], done=True)
        assert api("state")["board"]["games"][0]["marked"]
        inputs = api("save_inputs", inputs={item["id"]: "postmessage"})
        assert any(row["key"] == item["id"] for row in inputs["inputs"])

        profile_launcher = root / "临时配置启动器.exe"
        profile_launcher.touch()
        profile_script = runtime / "python.exe"
        document = {
            "schema": 1,
            "profiles": [{
                "title": "临时配置",
                "description": "通用冒烟测试",
                "game": {"launcher": str(profile_launcher)},
                "scripts": [{
                    "id": "smoke",
                    "title": "临时脚本",
                    "exe": str(profile_script),
                    "run_with_game": False,
                }],
            }],
        }
        reply = exchange(
            dict(op="import_profiles", document=document, replace=False)
        )
        assert reply["op"] == "profiles-result" and reply["ok"], reply
        assert reply["profiles"] == 1, reply
        state = api("state")
        profile_id = next(
            (g["id"] for g in state["board"]["games"] if g["profile"]), None
        )
        assert profile_id, state["board"]["games"]
        profile_task = f"p-{profile_id[5:13]}-smoke"
        profile_games = [
            g for g in state["board"]["games"] if g["id"] == profile_id
        ]
        assert len(profile_games) == 1, profile_games
        assert profile_games[0]["title"] == "临时配置"
        profile_tasks = [
            t for t in state["tasks"] if t["name"] == profile_task
        ]
        assert len(profile_tasks) == 1 and profile_tasks[0]["assistant"]
        assert profile_tasks[0]["profile_id"] == profile_id
        assert profile_tasks[0]["script_id"] == "smoke"
        assert any(
            row["key"] == profile_id for row in state["game_inputs"]
        )
        assert state["queue"] is None and state["queue_order"] == []
        assert not api("state")["records"], "不应产生真实运行记录"
        exchange(dict(op="forget", key=item["id"]))
        assert program.exists()
        api("shutdown")
        assert worker.wait(8) == 0, "关闭本地服务后 worker 应自行退出"
        worker.stdin.close()
        worker.stdout.close()
        return
    finally:
        worker.stdin.close()
        worker.stdout.close()
        assert worker.wait(8) == 0, "服务未能随宿主退出"


def check_package(bundle, runtime, dist):
    # 包内模块按白名单逐一核对：任何额外模块都意味着把专用功能又带回来了。
    app_root = bundle / "app/game_tasks"
    packaged_modules = {
        p.relative_to(app_root).as_posix()
        for p in app_root.rglob("*.py")
        if p.is_file() and p.relative_to(app_root).parts[0] != "skills"
    }
    expected_modules = (
        APP_MODULES | CONTROLLER_MODULES | {"desktop/worker.py", "tasks/__init__.py"}
    )
    assert packaged_modules == expected_modules, sorted(
        packaged_modules ^ expected_modules
    )
    packaged_web = {
        p.name for p in (app_root / "web").iterdir() if p.is_file()
    }
    assert packaged_web == WEB_FILES, sorted(packaged_web ^ WEB_FILES)
    packaged_site = {
        p.name for p in (runtime / "Lib/site-packages").iterdir()
    }
    assert packaged_site == set(SITE_PACKAGES), sorted(
        packaged_site ^ set(SITE_PACKAGES)
    )
    # 只有通用程序入口，没有旧助手、OCR 或提权子程序。
    assert sorted(p.name for p in (app_root / "desktop").iterdir() if p.is_file()) == [
        "worker.py"
    ]
    assert not (app_root / "desktop/workspace.txt").exists()
    # app 根只应包含许可证与通用包目录，不能再有顶层脚本或旧助手目录。
    app_top = {p.name for p in (bundle / "app").iterdir() if not p.name.startswith("__")}
    assert app_top == {
        "LICENSE", "THIRD_PARTY_NOTICES.md", "LICENSES", "game_tasks"
    }, sorted(app_top)
    packaged_license = bundle / "app/LICENSES/ok-script-LICENSE.txt"
    assert packaged_license.is_file(), packaged_license
    source_license = BUILD.parent.parent.parent / "LICENSES" / "ok-script-LICENSE.txt"
    assert packaged_license.read_bytes() == source_license.read_bytes(), packaged_license
    assert {p.name for p in app_root.iterdir() if p.name != "__pycache__"} == (
        {"controllers", "desktop", "skills", "tasks", "web"} | APP_MODULES
    )
    markers = author_markers()
    for path in packaged_text_files(bundle / "app"):
        text = path.read_bytes().decode("utf-8", "replace")
        for marker in markers:
            assert marker not in text, f"包内含作者路径或用户名 {marker!r}：{path}"
    skill_root = app_root / "skills"
    packaged_skills = [
        p.relative_to(skill_root).as_posix()
        for p in skill_root.rglob("*") if p.is_file()
    ]
    assert sorted(packaged_skills) == sorted(SKILL_FILES), packaged_skills
    assert not any(
        "__pycache__" in p.split("/") or p.lower().endswith(
            (".pyc", ".pyo", ".tmp", ".log", ".png", ".jpg", ".jpeg"))
        for p in packaged_skills
    ), packaged_skills
    for forbidden in PRIVATE_DATA_NAMES:
        assert not any(
            path.name.lower() == forbidden
            for path in bundle.rglob("*") if path.is_file()
        ), forbidden
    skill_zip = dist / "GameDock-Skill.zip"
    assert skill_zip.is_file(), skill_zip
    with zipfile.ZipFile(skill_zip) as archive:
        assert archive.testzip() is None
        zip_names = archive.namelist()
        assert len(zip_names) == len(set(zip_names)), zip_names
        assert zip_names == sorted(zip_names), zip_names
        assert zip_names == list(SKILL_ZIP_FILES), zip_names
        for name in zip_names:
            assert "\\" not in name and ":" not in name and ".." not in name.split("/")
            assert not name.startswith("/"), name
            assert name.rsplit("/", 1)[-1].lower() not in PRIVATE_DATA_NAMES, name
            assert "__pycache__" not in name.split("/") and not name.lower().endswith(
                (".pyc", ".pyo", ".tmp", ".log", ".png", ".jpg", ".jpeg")), name
        for name in zip_names:
            # --skill-only 可以先于 app 独立更新，独立压缩包应与当前源码一致。
            source = (BUILD.parent.parent.parent / name if name in SKILL_LICENSE_FILES
                      else BUILD.parent.parent / "skills" / name)
            assert archive.read(name) == source.read_bytes(), name
        assert all(
            info.date_time == (2026, 1, 1, 0, 0, 0) for info in archive.infolist()
        )
    subprocess.run(
        [str(runtime / "python.exe"), "-B", str(app_root / "profile_cli.py"), "--help"],
        cwd=bundle, timeout=15, check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    with tempfile.TemporaryDirectory(dir=bundle.parent) as tmp:
        temp_root = Path(tmp)
        manifest = temp_root / "profiles.json"
        manifest.write_text(
            json.dumps({"schema": 1, "profiles": []}), encoding="utf-8"
        )
        subprocess.run(
            [str(runtime / "python.exe"), "-B", str(app_root / "profile_cli.py"),
             "--root", str(temp_root), "validate", str(manifest)],
            cwd=bundle, timeout=15, check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    app_js = (app_root / "web/app.js").read_text(encoding="utf-8")
    style_css = (app_root / "web/style.css").read_text(encoding="utf-8")
    index_html = (app_root / "web/index.html").read_text(encoding="utf-8")
    assert 'data-action="add-profile"' in index_html
    assert 'id="dock-update" hidden' in index_html
    assert 'data-action="dock-update"' in index_html
    assert "#dock-update" in style_css
    assert "nativeSend({op: 'dock-update', action: 'status'})" in app_js
    assert "nativeSend({op: 'dock-update', action: dockUpdateAction})" in app_js
    assert "message.op === 'dock-update'" in app_js
    for action in ("check", "prepare", "restart"):
        assert f"action: '{action}'" in app_js
    assert "api('dock-update'" not in app_js
    assert "api('import_profiles'" in app_js
    assert "api('kill'" in app_js
    assert "api('mark'" in app_js
    assert ".task-panel" in style_css
    with tempfile.TemporaryDirectory(dir=bundle.parent) as tmp:
        exercise(Path(tmp), runtime)


def has_level(exe, level):
    data = exe.read_bytes()
    return any(level.encode(encoding) in data for encoding in ("utf-8", "utf-16le"))


def check_split(root, *, portable=False):
    expected = {
        "GameDock.exe", "GameDock.manifest.json", "app", "runtime", "resources"
    }
    if portable:
        expected.add("update.py")
    assert {p.name for p in root.iterdir()} == expected
    assert (root / "resources").is_dir() and not any((root / "resources").iterdir())
    manifest = json.loads((root / "GameDock.manifest.json").read_text(encoding="utf-8"))
    assert type(manifest["schema"]) is int and manifest["schema"] == 1
    assert manifest["entrypoint"] == "app/game_tasks/desktop/worker.py"
    files = {}
    for layer in ("app", "runtime", "resources"):
        assert manifest[layer] == layer
        for path in (root / layer).rglob("*"):
            if path.is_file():
                name = path.relative_to(root).as_posix()
                files[name] = hashlib.sha256(path.read_bytes()).hexdigest().upper()
    assert files == manifest["files"], "分层清单和实际文件不匹配"
    assert (root / "runtime/python314._pth").read_text(encoding="ascii").splitlines() == [
        "python314.zip", ".", "Lib/site-packages", "../app/game_tasks", "../app",
    ]
    exe = root / "GameDock.exe"
    if not has_level(exe, "asInvoker") or has_level(exe, "requireAdministrator"):
        raise RuntimeError("分层宿主权限清单异常，跳过执行")
    assert exe.stat().st_size < 1024 * 1024, "宿主不应包含运行时"
    assert exe.read_bytes() == (DIST / "GameDock.exe").read_bytes()
    if portable:
        if (root / "update.py").read_bytes() != (BUILD.parent / "update.py").read_bytes():
            raise RuntimeError("便携包的更新器与源码不一致，跳过执行")
        help_result = subprocess.run(
            [str(root / "runtime/python.exe"), "-B", "update.py", "--help"],
            cwd=root, timeout=15, check=True, stdout=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        assert b"--help" in help_result.stdout, "更新器未输出命令帮助"
    subprocess.run(
        [str(exe), "--self-test"], cwd=root, timeout=180, check=True,
        env=dict(os.environ, GAMEDOCK_BUILD_CHECK="1"),
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    result = json.loads((root / "check/check.json").read_text(encoding="utf-8-sig"))
    assert result["op"] == "check" and Path(result["data"]) == root / "check/data/game_tasks"


def check_corruption(root):
    # 仅修改即将丢弃的临时解压副本，检查损坏后宿主拒绝启动 worker。
    target = "app/game_tasks/web/app.js"
    (root / target).write_bytes(b"damaged")
    result = subprocess.run(
        [str(root / "GameDock.exe"), "--self-test"], cwd=root, timeout=30, capture_output=True,
        env=dict(os.environ, GAMEDOCK_BUILD_CHECK="1"),
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    log = (root / "check/launcher.log").read_text(encoding="utf-8-sig")
    assert result.returncode != 0 and target in log, (log, result.stderr)


def extract(name, root, prefix=""):
    with zipfile.ZipFile(DIST / name) as archive:
        names = archive.namelist()
        assert names and len(names) == len({n.casefold() for n in names}), name
        for member in names:
            assert member.startswith(prefix) and not member.startswith("/"), member
            assert "\\" not in member and ":" not in member and ".." not in member.split("/")
        archive.extractall(root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--split", action="store_true", help="验证便携包和独立组件（默认）")
    mode.add_argument("--embedded", action="store_true", help="验证兼容单文件包的自检解压目录")
    args = parser.parse_args()
    if args.embedded:
        dist = DIST / "embedded"
        assert has_level(dist / "GameDock.exe", "requireAdministrator")
        bundle = BUILD / "check/runtime" / (BUILD / "files").read_text(encoding="ascii")[:20]
        check_package(bundle, bundle, dist)
    else:
        # --app-only 不覆盖旧的便携包，各自按配套清单验证。
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            extract("GameDock-portable.zip", root)
            check_split(root, portable=True)
            check_corruption(root)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("GameDock.exe", "GameDock.manifest.json"):
                shutil.copyfile(DIST / name, root / name)
            extract("GameDock-runtime-win-x64.zip", root, "runtime/")
            extract("GameDock-app.zip", root, "app/")
            extract("GameDock-resources.zip", root, "resources/")
            check_split(root)
            check_package(root, root / "runtime", DIST)
    print("包内空壳测试通过。通用 profiles、自选 EXE、手动打卡、"
          "静态路由与 CLI 均正常，未包含具体游戏或旧依赖。")


if __name__ == "__main__":
    main()
