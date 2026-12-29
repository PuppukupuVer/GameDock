"""run_profile_cli.ps1 在 Windows PowerShell 5.1 与 PowerShell 7 下的离线回归测试。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "game_tasks" / "skills" / "gamedock-setup" / "scripts" / "run_profile_cli.ps1"
PYTHON_DIR = Path(sys.executable).resolve().parent


def find_powershell():
    candidates = []
    for name in ("powershell.exe", "powershell"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
            break
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    candidates.append(Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")

    for name in ("pwsh.exe", "pwsh"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
            break
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    candidates.append(Path(program_files) / "PowerShell" / "7" / "pwsh.exe")
    return list(dict.fromkeys(path for path in candidates if path.is_file()))


class RunProfileCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.name != "nt":
            raise unittest.SkipTest("run_profile_cli.ps1 仅支持 Windows")
        if not HELPER.is_file():
            raise unittest.SkipTest("找不到 run_profile_cli.ps1")
        if not (PYTHON_DIR / "python.exe").is_file():
            raise unittest.SkipTest("当前 Python 目录中没有真实的 python.exe")
        cls.shells = find_powershell()
        if not cls.shells:
            raise unittest.SkipTest("未找到 Windows PowerShell 或 PowerShell 7")

    @staticmethod
    def copy_python(directory):
        for item in PYTHON_DIR.iterdir():
            if item.is_file() and (
                item.name.lower() == "python.exe"
                or (item.suffix.lower() == ".dll" and item.name.lower().startswith(("python", "vcruntime")))
            ):
                destination = directory / item.name
                try:
                    os.link(item, destination)
                except OSError:
                    shutil.copy2(item, destination)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="gamedock-helper-test-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.runtime = self.base / "runtime 含空格" / "digest"
        self.app = self.runtime / "app" / "game_tasks"
        self.app.mkdir(parents=True)
        self.copy_python(self.runtime)
        shutil.copy2(ROOT / "game_tasks" / "profile_cli.py", self.app / "profile_cli.py")
        shutil.copy2(ROOT / "game_tasks" / "profiles.py", self.app / "profiles.py")
        (self.app / "catalog.py").write_text(
            "from dataclasses import dataclass\n"
            "@dataclass\n"
            "class Game:\n"
            "    title: str\n"
            "    path: object\n"
            "    description: str\n"
            "GAMES = {}\n"
            "LAUNCH_ONLY = {}\n",
            encoding="utf-8",
        )
        (self.app / "library.py").write_text(
            "import hashlib\n"
            "import os\n"
            "import re\n"
            "from pathlib import Path\n"
            "from catalog import GAMES, LAUNCH_ONLY, Game\n"
            "ID = re.compile(r'user-[a-f0-9]{16}')\n"
            "def game_id(path):\n"
            "    canonical = os.path.normcase(str(path))\n"
            "    return 'user-' + hashlib.sha256(canonical.encode('utf-8')).hexdigest()[:16]\n"
            "def check_path(path):\n"
            "    if not path.is_absolute() or path.suffix.lower() != '.exe' or str(path).startswith(('\\\\\\\\', '//')) or '..' in path.parts:\n"
            "        raise ValueError('请在本机选择游戏启动器的 EXE 文件')\n"
            "def check_title(title):\n"
            "    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 36 or not title.isprintable():\n"
            "        raise ValueError('游戏名称应为 1 至 36 个可见字符')\n"
            "    return title.strip()\n",
            encoding="utf-8",
        )
        (self.app / "controllers").mkdir()
        (self.app / "controllers" / "__init__.py").write_text(
            "class ControlError(Exception):\n"
            "    pass\n"
            "class Controller:\n"
            "    pass\n"
            "class Deadline:\n"
            "    pass\n"
            "def controller(*args, **kwargs):\n"
            "    raise RuntimeError('not used')\n",
            encoding="utf-8",
        )
        (self.app / "controllers" / "base.py").write_text(
            "class TaskCancelled(Exception):\n"
            "    pass\n",
            encoding="utf-8",
        )
        (self.app / "runtime.py").write_text(
            "from dataclasses import dataclass\n"
            "@dataclass(frozen=True)\n"
            "class AssistantTask:\n"
            "    title: str\n"
            "    target: str\n"
            "    background: bool\n"
            "    description: str\n"
            "    action: object\n"
            "    timeout: float\n"
            "    update: object = None\n",
            encoding="utf-8",
        )
        self.launcher = self.base / "game" / "launcher.exe"
        self.launcher.parent.mkdir()
        self.launcher.write_bytes(b"")
        self.script_exe = self.base / "tool" / "script.exe"
        self.script_exe.parent.mkdir()
        self.script_exe.write_bytes(b"")
        self.source = self.base / "profiles.json"
        self.source.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "profiles": [{
                        "title": "路径测试",
                        "game": {"launcher": str(self.launcher)},
                        "scripts": [{
                            "id": "daily",
                            "title": "日常",
                            "exe": str(self.script_exe),
                            "run_with_game": False,
                        }],
                    }],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def run_helper(self, shell, *arguments, runtime_root=None, use_env=False):
        environment = os.environ.copy()
        environment["PYTHONHOME"] = str(PYTHON_DIR)
        environment.pop("GAMEDOCK_RUNTIME_ROOT", None)
        environment.pop("LOCALAPPDATA", None)
        environment.pop("GAMEDOCK_RUN_DIR", None)
        if use_env:
            environment["GAMEDOCK_RUNTIME_ROOT"] = str(runtime_root or self.runtime)
            prefix = []
        else:
            prefix = ["-RuntimeRoot", str(runtime_root or self.runtime)]
        return subprocess.run(
            [str(shell), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HELPER),
             *prefix, *map(str, arguments)],
            cwd=str(self.base),
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )

    def assert_listed(self, result, run_dir):
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["count"], 1)
        self.assertTrue((run_dir / "profiles.json").is_file())

    def test_root_forms_and_install_list_doctor(self):
        run_dir = self.base / "run with space 中文"
        trailing = str(run_dir) + "\\"
        for shell in self.shells:
            for label, arguments in (
                ("-Root", ["-Root", trailing]),
                ("--root", ["--root", trailing]),
                ("--root=", [f"--root={trailing}"]),
            ):
                with self.subTest(shell=str(shell), form=label):
                    install = self.run_helper(
                        shell, *arguments, "install", str(self.source), "--check-files"
                    )
                    self.assertEqual(install.returncode, 0, install.stderr)
                    listed = self.run_helper(shell, *arguments, "list", "--json")
                    self.assert_listed(listed, run_dir)
                    doctor = self.run_helper(shell, *arguments, "doctor", "--json")
                    self.assertEqual(doctor.returncode, 0, doctor.stderr)
                    self.assertTrue(json.loads(doctor.stdout)["ok"])
                    shutil.rmtree(run_dir)

    def test_runtime_root_app_root_and_environment(self):
        run_dir = self.base / "run-env"
        for shell in self.shells:
            with self.subTest(shell=str(shell), mode="environment"):
                result = self.run_helper(
                    shell, f"--root={run_dir}", "install", str(self.source),
                    runtime_root=self.runtime, use_env=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                listed = self.run_helper(
                    shell, f"--root={run_dir}", "list", "--json",
                    runtime_root=self.runtime, use_env=True,
                )
                self.assert_listed(listed, run_dir)
            with self.subTest(shell=str(shell), mode="app-root"):
                app_result = self.run_helper(
                    shell, "-AppRoot", str(self.app), "-Root", str(run_dir), "list", "--json"
                )
                self.assert_listed(app_result, run_dir)
            shutil.rmtree(run_dir)

    def test_layered_package_uses_matching_interpreter(self):
        package = self.base / "分层 安装目录"
        app = package / "app" / "game_tasks"
        app.mkdir(parents=True)
        runtime = package / "runtime"
        runtime.mkdir()
        self.copy_python(runtime)
        cli = app / "profile_cli.py"
        cli.write_text(
            "import json, sys\nprint(json.dumps([sys.executable, __file__]))\n",
            encoding="utf-8",
        )
        for shell in self.shells:
            for mode, root, arguments, use_env in (
                ("runtime-root", package, [], False),
                ("app-root", self.runtime, ["-AppRoot", app], False),
                ("app-root-env", self.runtime, ["-AppRoot", app], True),
            ):
                with self.subTest(shell=str(shell), mode=mode):
                    result = self.run_helper(shell, *arguments, runtime_root=root, use_env=use_env)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    python_path, cli_path = json.loads(result.stdout)
                    self.assertEqual(Path(python_path), runtime / "python.exe")
                    self.assertEqual(Path(cli_path), cli)

    def test_incomplete_package_does_not_use_another_runtime(self):
        app = self.base / "incomplete" / "app" / "game_tasks"
        app.mkdir(parents=True)
        (app / "profile_cli.py").write_text("print('unexpected')\n", encoding="utf-8")
        for shell in self.shells:
            with self.subTest(shell=str(shell)):
                result = self.run_helper(shell, "-AppRoot", app, runtime_root=self.runtime)
                self.assertEqual(result.returncode, 1)
                self.assertIn("python.exe", result.stderr)
                self.assertFalse(result.stdout.strip())

    def test_trailing_backslash_with_space_and_unicode(self):
        run_dir = self.base / "目录 含空格"
        trailing = str(run_dir) + "\\"
        for shell in self.shells:
            for form in (
                ["-Root", trailing],
                ["--root", trailing],
                [f"--root={trailing}"],
            ):
                with self.subTest(shell=str(shell), form=form[0]):
                    result = self.run_helper(
                        shell, *form, "install", str(self.source), "--check-files"
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    listed = self.run_helper(shell, *form, "list", "--json")
                    self.assert_listed(listed, run_dir)
                    shutil.rmtree(run_dir)

    def test_failure_exit_code_is_preserved(self):
        for shell in self.shells:
            with self.subTest(shell=str(shell)):
                result = self.run_helper(
                    shell, f"--root={self.base / 'missing'}", "validate",
                    str(self.base / "missing.json"),
                )
                self.assertEqual(result.returncode, 2)
                self.assertTrue(result.stderr.strip())


if __name__ == "__main__":
    unittest.main()
