"""Worker 在打包 runtime 中启动时不得写入 runtime 的 app/run。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[1]


class WorkerRuntimeIsolationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="gamedock-worker-isolation-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.runtime = self.base / "runtime" / "digest"
        self.app = self.runtime / "app"
        self.worker_dir = self.app / "game_tasks"
        self.worker = self.worker_dir / "desktop" / "worker.py"
        self.data = self.base / "data"
        self.runtime.mkdir(parents=True)
        self.copy_runtime()

    def copy_runtime(self):
        python_dir = Path(sys.executable).resolve().parent
        for item in python_dir.iterdir():
            if item.is_file() and (
                item.name.lower() == "python.exe"
                or (item.suffix.lower() == ".dll"
                    and item.name.lower().startswith(("python", "vcruntime")))
            ):
                destination = self.runtime / item.name
                try:
                    os.link(item, destination)
                except OSError:
                    shutil.copy2(item, destination)
        shutil.copytree(SOURCE, self.worker_dir, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(
                            "__pycache__", "*.pyc", "desktop", "run", "tests",
                            "targets.local.json", "*.md",
                        ))
        self.worker.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SOURCE / "desktop" / "worker.py", self.worker)

    def run_worker(self, *arguments, input_text=None):
        environment = os.environ.copy()
        environment["GAMEDOCK_DATA_DIR"] = str(self.data)
        environment["PYTHONHOME"] = str(Path(sys.executable).resolve().parent)
        environment["PYTHONPATH"] = os.pathsep.join(
            filter(None, [str(self.worker_dir), str(self.app), environment.get("PYTHONPATH", "")])
        )
        environment.pop("GAMEDOCK_RUN_DIR", None)
        environment.pop("LOCALAPPDATA", None)
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        return subprocess.run(
            [str(self.runtime / "python.exe"), "-B", str(self.worker), *arguments],
            input=input_text,
            cwd=str(self.base),
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )

    def test_worker_uses_data_dir_without_creating_runtime_run(self):
        document = {
            "schema": 1,
            "profiles": [{
                "title": "隔离测试",
                "game": {"launcher": str(self.base / "missing.exe")},
                "scripts": [{
                    "id": "daily",
                    "title": "日常",
                    "exe": str(self.base / "missing-script.exe"),
                    "run_with_game": False,
                }],
            }],
        }
        command = json.dumps({
            "op": "import_profiles",
            "document": document,
            "replace": False,
        }, ensure_ascii=False) + "\n"
        result = self.run_worker(input_text=command)
        messages = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn({"op": "ready", "owner": True, "port": 18765}, messages)
        self.assertTrue(any(item.get("op") == "profiles-result" and item.get("ok")
                            for item in messages), messages)
        self.assertTrue((self.data / "run").is_dir())
        self.assertFalse((self.app / "run").exists())

    def test_worker_check_keeps_runtime_read_only(self):
        result = self.run_worker("--check")
        messages = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(messages[0]["op"], "check")
        self.assertEqual(messages[0]["data"], str(self.data))
        self.assertTrue((self.data / "run").is_dir())
        self.assertFalse((self.app / "run").exists())

    def test_split_runtime_without_data_env_uses_local_app_data(self):
        from desktop import worker

        entry = self.base / "app/game_tasks/desktop/worker.py"
        environment = {"GAMEDOCK_DATA_DIR": "", "LOCALAPPDATA": str(self.base)}
        with patch.dict(os.environ, environment, clear=False), \
                patch.object(worker, "__file__", str(entry)):
            self.assertEqual(
                worker.data_path(), self.base / "GameDock/data/game_tasks"
            )


if __name__ == "__main__":
    unittest.main()
