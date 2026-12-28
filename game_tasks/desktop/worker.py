"""桌面版进程入口。只接受父进程的标准输入，退出时释放自己持有的服务。"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

import game_icons
import library
from panel import PORT, Panel, serve

OUTPUT = sys.stdout


def send(op, **fields):
    print(json.dumps(dict(op=op, **fields), ensure_ascii=True), file=OUTPUT, flush=True)


def data_path():
    configured = os.environ.get("GAMEDOCK_DATA_DIR", "").strip()
    if configured:
        return Path(configured)
    original = Path(__file__).resolve().parents[1]
    # Packaged runtimes also contain main.py; only a source checkout is a workspace.
    if len(original.parents) >= 3 and original.parents[2].name.lower() == "runtime":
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
        send("ready", owner=server is not None, port=server.server_port if server else PORT)
        for line in sys.stdin:
            try:
                command = json.loads(line)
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
