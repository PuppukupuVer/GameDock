"""桌面版进程入口。只接受父进程的标准输入，退出时释放自己持有的服务。"""
from __future__ import annotations

import importlib.util
import json
import os
import stat
import sys
import threading
import time
from queue import Empty, Queue
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

import game_icons
import library
from panel import PORT, Panel, serve

OUTPUT = sys.stdout
OUTPUT_LOCK = threading.Lock()


def send(op, **fields):
    with OUTPUT_LOCK:
        print(json.dumps(dict(op=op, **fields), ensure_ascii=True), file=OUTPUT, flush=True)


def load_updater():
    # 源码目录与单文件版均不满足分层版的入口和解释器布局。
    entry = Path(__file__).resolve()
    if len(entry.parents) < 4:
        return None
    root = entry.parents[3]
    if (entry != root / "app/game_tasks/desktop/worker.py"
            or Path(sys.executable).resolve() != root / "runtime/python.exe"):
        return None
    script = root / "update.py"
    for path in (script, root / "GameDock.exe", root / "GameDock.manifest.json"):
        if (not path.is_file() or path.is_symlink()
                or getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return None
    spec = importlib.util.spec_from_file_location("gamedock_updater", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DesktopUpdate:
    """只接受宿主 stdin 指令。状态与任务共用 panel.lock，下载、文件校验在锁外进行。"""

    def __init__(self, panel, owner):
        self.panel = panel
        self.release = self.target = self.updater = None
        try:
            if owner:
                self.updater = load_updater()
        except Exception as exc:
            self.status = self.message("unsupported", f"无法载入更新脚本，请使用完整便携包。{exc}")
        else:
            if not owner:
                self.status = self.message("unsupported", "正在使用已有控制台，请关闭原服务后重新打开桌面版。")
            elif not self.updater:
                self.status = self.message("unsupported", "在线更新需要完整的分层便携包。")
            else:
                self.status = self.message("idle", "可手动检查 GameDock 正式版。")

    def message(self, state, text):
        return dict(state=state, text=text, tag=self.release.tag if self.release else "",
                    path=str(self.target) if state in ("ready", "restarting") else "")

    def publish(self, state, text):
        self.status = self.message(state, text)
        send("dock-update", **self.status)

    def blocked(self):
        return self.panel.active is not None or self.panel.queue is not None or self.panel.closing

    def dispatch(self, command):
        action = command.get("action")
        with self.panel.lock:
            state = self.status["state"]
            if set(command) != {"op", "action"} or action not in ("status", "check", "prepare", "restart"):
                send("dock-update", **self.message("error", "无效的桌面更新指令。"))
                return
            if not self.updater or action == "status":
                send("dock-update", **self.status)
                return
            if state in ("checking", "preparing", "restarting") or self.blocked():
                send("dock-update", **self.message("error", "控制台或更新器正忙，请稍后重试。"))
                return
            if action == "check":
                self.release = self.target = None
                self.publish("checking", "正在检查 GameDock 正式版…")
            elif action == "prepare" and state == "available":
                self.publish("preparing", "正在下载并校验应用文件，原目录将保留…")
            elif action != "restart" or state != "ready":
                send("dock-update", **self.message("error", "请先检查更新并准备新版。"))
                return
            if action != "restart":
                try:
                    threading.Thread(target=self.run, args=(action,), daemon=True).start()
                except RuntimeError as exc:
                    self.publish("error", f"无法启动更新线程。{exc}")
                return
        # stdin 单线程处理重启请求。再次检查锁内状态，避免校验期间启动的任务被中断。
        try:
            self.updater.verify_prepared(self.target, self.release)
        except Exception as exc:
            with self.panel.lock:
                self.publish("error", f"重启前校验失败。{exc}")
            return
        with self.panel.lock:
            if self.blocked():
                send("dock-update", **self.message("error", "控制台正忙，请稍后重试。"))
                return
            self.panel.closing = True
            self.publish("restarting", "正在重启到已校验的新版…")

    def run(self, action):
        updater = self.updater
        try:
            if action == "check":
                release = updater.check_release(updater.ROOT)
                with self.panel.lock:
                    self.release = release
                    if release.local == release.remote:
                        self.publish("current", f"与正式版 {release.tag} 的分层文件一致，无需更新。")
                    else:
                        self.publish("available", f"正式版 {release.tag} 的应用文件有变化，可准备新版。")
            else:
                target = updater.prepare_release(updater.ROOT, self.release)
                with self.panel.lock:
                    self.target = target
                    self.publish("ready", f"正式版 {self.release.tag} 已准备好，原目录已保留。")
        except Exception as exc:
            with self.panel.lock:
                self.publish("error", f"更新失败，原目录保留。{exc}")


def data_path():
    configured = os.environ.get("GAMEDOCK_DATA_DIR", "").strip()
    if configured:
        return Path(configured)
    original = Path(__file__).resolve().parents[1]
    # Packaged runtimes also contain main.py; only a source checkout is a workspace.
    if len(original.parents) >= 3 and original.parents[2].name.lower() == "runtime":
        pass
    elif original.parent.name.lower() == "app":
        pass
    elif (original / "main.py").is_file() and (original / "desktop" / "worker.py").is_file():
        return original
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "GameDock" / "data" / "game_tasks"


def connect(panel):
    opener = build_opener(ProxyHandler({}))
    origin = f"http://127.0.0.1:{PORT}"
    for attempt in range(6):
        try:
            server = serve(panel, PORT)
        except OSError:
            try:
                with opener.open(origin + "/desktop-version", timeout=1) as response:
                    if (response.geturl() == origin + "/desktop-version"
                            and json.loads(response.read(256))
                            == {"app": "GameDock", "protocol": 1}):
                        return None
            except (OSError, ValueError):
                pass
            if attempt == 5:
                raise RuntimeError(
                    f"端口 {PORT} 正由其他程序或旧版控制台使用。请关闭旧服务后重试。"
                )
            time.sleep(.25)
        else:
            threading.Thread(target=server.serve_forever, args=(.12,), daemon=True).start()
            return server


def commands(panel):
    lines = Queue()

    def read():
        for line in sys.stdin:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=read, daemon=True).start()
    while not getattr(panel, "closing", False):
        try:
            line = lines.get(timeout=.1)
        except Empty:
            continue
        if line is None:
            return
        yield line


def main():
    # 避免任务输出和控制消息混在同一条管道里。
    sys.stdout = None
    sys.stdin.reconfigure(encoding="utf-8-sig")
    base = data_path()
    root = base / "run"
    root.mkdir(parents=True, exist_ok=True)
    panel = Panel(local=base / "targets.local.json", root=root)
    if "--check" in sys.argv:
        state = panel.state()
        icons = 0
        for key, game in panel._profiles().items():
            if game_icons.icon_png(key, game):
                icons += 1
        for key, game in library.load(root).items():
            if game_icons.icon_png(key, game):
                icons += 1
        send(
            "check",
            manual=len(state["board"]["games"]),
            automatic=sum(t["assistant"] and not t["manual_finish"] for t in state["tasks"]),
            assisted=sum(t["assistant"] and t["manual_finish"] for t in state["tasks"]),
            dates=len(state["board"]["week"]),
            histories=len(state["records"]),
            icons=icons,
            data=str(base),
        )
        return
    server = connect(panel)
    try:
        updates = DesktopUpdate(panel, server is not None)
        send("ready", owner=server is not None, port=server.server_port if server else PORT)
        for line in commands(panel):
            if updates.status["state"] == "restarting":
                break
            try:
                command = json.loads(line)
            except json.JSONDecodeError as exc:
                send("result", ok=False, text=str(exc))
                continue
            if not isinstance(command, dict):
                send("result", ok=False, text="桌面指令必须为 JSON 对象")
                continue
            if command.get("op") == "dock-update":
                updates.dispatch(command)
                continue
            try:
                with panel.lock:
                    if command.get("op") == "import_profiles":
                        try:
                            result = panel.import_profiles(command)
                        except (OSError, ValueError, TypeError, KeyError) as exc:
                            send("profiles-result", ok=False, text=str(exc))
                        else:
                            send("profiles-result", ok=True, **result)
                        continue
                    result = library.change(root, command)
                send("result", ok=True, text=result)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                send("result", ok=False, text=str(exc))
    finally:
        if server is not None:
            # 即使窗口在发起任务的同一瞬间关闭，也不要中断已经运行的任务。
            while True:
                with panel.lock:
                    if not panel.active:
                        panel.closing = True
                        break
                time.sleep(.4)
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        send("error", text=str(exc))
        raise
