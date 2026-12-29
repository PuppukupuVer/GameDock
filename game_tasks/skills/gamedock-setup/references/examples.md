# profiles.json 完整示例

以下都是示例，必须把 `C:\Games\Example\...`、`C:\Tools\Example\...`、`C:\Users\Example\...` 和 `python.exe` 替换为本机真实路径；不要把示例路径直接写入本机清单。每个示例都可保存为临时 UTF-8 JSON 文件，再按“复制示例到临时文件”步骤安装。

## A. 只启动程序

没有脚本，只有程序启动器和启动参数；启动选项只有 `clean`。这是纯启动，不是任务完成判定。

```json
{
  "schema": 1,
  "profiles": [
    {
      "title": "示例程序",
      "description": "只启动程序，不执行脚本",
      "game": {
        "launcher": "C:\\Games\\Example\\Launcher.exe",
        "args": ["--skip-startup-actions"],
        "working_dir": "C:\\Games\\Example"
      },
      "scripts": []
    }
  ]
}
```

## B. 程序 + 独立脚本，按退出码与日志判定

脚本运行前请求启动程序，等待 5 秒；成功必须同时满足退出码 0 和新增日志含 `TASK_COMPLETE`。`log.since_start` 默认为 `true`，示例显式写出。启动选项为 `clean`、`both-daily`、`script-daily`。

```json
{
  "schema": 1,
  "profiles": [
    {
      "title": "示例程序二",
      "description": "启动程序并运行外部脚本",
      "game": {
        "launcher": "C:\\Games\\Example\\Game.exe",
        "args": [],
        "working_dir": "C:\\Games\\Example"
      },
      "scripts": [
        {
          "id": "daily",
          "title": "每日助手",
          "exe": "C:\\Tools\\Example\\Assistant.exe",
          "args": ["--task", "daily", "--exit-after-daily"],
          "working_dir": "C:\\Tools\\Example",
          "timeout": 1200,
          "run_with_game": true,
          "standalone": true,
          "background": false,
          "pre_delay": 5,
          "success": [
            {"type": "exit_code", "codes": [0]},
            {
              "type": "log",
              "path": "logs\\daily.log",
              "since_start": true,
              "contains": "TASK_COMPLETE"
            }
          ],
          "cleanup": {
            "roots": [],
            "files": [],
            "patterns": []
          }
        }
      ]
    }
  ]
}
```

## C. 多脚本：JSON 结果、update 与自定义 cleanup

`daily` 用 JSON Pointer 检查结果；`update` 是独立更新入口，运行前需用户明确选择“仅更新”，不会自动在 daily 前运行；`cleanup` 用用户确认过的目录、额外 exe 和文件名模式，默认清理启动器、脚本 exe、`script.update.exe`（若配置）及本轮启动的相关子进程。

```json
{
  "schema": 1,
  "profiles": [
    {
      "title": "示例程序三",
      "description": "多脚本、更新入口与自定义清理",
      "game": {
        "launcher": "C:\\Games\\Example\\GameLauncher.exe",
        "args": [],
        "working_dir": "C:\\Games\\Example"
      },
      "scripts": [
        {
          "id": "daily",
          "title": "任务与结果",
          "exe": "C:\\Tools\\Example\\Daily.exe",
          "args": ["--json", "result.json"],
          "working_dir": "C:\\Tools\\Example",
          "timeout": 1800,
          "run_with_game": true,
          "standalone": true,
          "background": false,
          "pre_delay": 3,
          "success": [
            {"type": "exit_code", "codes": [0]},
            {
              "type": "all",
              "rules": [
                {
                  "type": "json",
                  "path": "result.json",
                  "pointer": "/result/status",
                  "equals": "success"
                },
                {
                  "type": "json",
                  "path": "result.json",
                  "pointer": "/result/completed",
                  "equals": true
                }
              ]
            }
          ],
          "update": {
            "exe": "C:\\Tools\\Example\\Updater.exe",
            "args": ["--check"],
            "working_dir": "C:\\Tools\\Example",
            "timeout": 600,
            "success_codes": [0]
          },
          "cleanup": {
            "roots": ["C:\\Games\\Example"],
            "files": ["C:\\Tools\\Example\\ExtraHelper.exe"],
            "patterns": [
              {"dir": "C:\\Tools\\Example", "glob": "Example*.exe"}
            ]
          }
        },
        {
          "id": "report",
          "title": "生成报告",
          "exe": "C:\\Tools\\Example\\Report.exe",
          "args": ["--write-report", "report.json"],
          "working_dir": "C:\\Tools\\Example",
          "timeout": 300,
          "run_with_game": false,
          "standalone": true,
          "background": false,
          "pre_delay": 0,
          "success": [
            {
              "type": "file",
              "path": "report.json",
              "exists": true,
              "contains": "\"ok\": true",
              "since_start": true
            }
          ]
        }
      ]
    }
  ]
}
```

## D. Python 离线自测清单

用本机真实 `python.exe` 的绝对路径替换示例路径。这里使用假脚本，`run_with_game=false`，每个脚本对应一个启动选项 `script-<id>`。仅在授权后用临时测试确认规则。

```json
{
  "schema": 1,
  "profiles": [
    {
      "title": "GameDock 离线自测",
      "description": "仅用于测试规则，不是真实目标程序",
      "game": {
        "launcher": "C:\\Users\\Example\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
        "args": []
      },
      "scripts": [
        {
          "id": "exit-ok",
          "title": "退出码与输出",
          "exe": "C:\\Users\\Example\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
          "args": ["-c", "print('SELFTEST_OK'); raise SystemExit(0)"],
          "timeout": 20,
          "run_with_game": false,
          "standalone": true,
          "success": [
            {"type": "exit_code", "codes": [0]},
            {"type": "output", "contains": "SELFTEST_OK"},
            {"type": "output", "regex": "SELFTEST_[A-Z]+"}
          ]
        },
        {
          "id": "exit-fail",
          "title": "退出码失败样例",
          "exe": "C:\\Users\\Example\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
          "args": ["-c", "print('expected failure'); raise SystemExit(7)"],
          "timeout": 20,
          "run_with_game": false,
          "standalone": true,
          "success": [{"type": "exit_code", "codes": [0]}]
        },
        {
          "id": "json-file",
          "title": "JSON 结果样例",
          "exe": "C:\\Users\\Example\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
          "args": ["-c", "import json; from pathlib import Path; Path('selftest-result.json').write_text(json.dumps({'result': {'ok': True, 'count': 3}}), encoding='utf-8')"],
          "working_dir": "C:\\Games\\Example\\Selftest",
          "timeout": 20,
          "run_with_game": false,
          "standalone": true,
          "success": [
            {
              "type": "json",
              "path": "selftest-result.json",
              "pointer": "/result/ok",
              "equals": true
            },
            {
              "type": "json",
              "path": "selftest-result.json",
              "pointer": "/result/count",
              "in": [2, 3]
            }
          ]
        },
        {
          "id": "log-new",
          "title": "日志 since_start 样例",
          "exe": "C:\\Users\\Example\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
          "args": ["-c", "from pathlib import Path; p=Path('selftest.log'); p.parent.mkdir(exist_ok=True); p.open('a', encoding='utf-8').write('NEW_OK\\n')"],
          "working_dir": "C:\\Games\\Example\\Selftest",
          "timeout": 20,
          "run_with_game": false,
          "standalone": true,
          "success": [
            {
              "type": "log",
              "path": "selftest.log",
              "since_start": true,
              "contains": "NEW_OK",
              "regex": "^NEW_OK\\s*$"
            }
          ]
        },
        {
          "id": "timeout",
          "title": "超时样例",
          "exe": "C:\\Users\\Example\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
          "args": ["-c", "import time; print('sleeping', flush=True); time.sleep(30)"],
          "timeout": 1,
          "run_with_game": false,
          "standalone": true,
          "success": [{"type": "exit_code", "codes": [0]}]
        },
        {
          "id": "update-ok",
          "title": "更新入口样例",
          "exe": "C:\\Users\\Example\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
          "args": ["-c", "print('main')"],
          "timeout": 20,
          "run_with_game": false,
          "standalone": true,
          "update": {
            "exe": "C:\\Users\\Example\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
            "args": ["-c", "print('update ok'); raise SystemExit(3)"],
            "success_codes": [3],
            "timeout": 20
          }
        }
      ]
    }
  ]
}
```

离线自测应在用户授权的临时 `<run>` 或测试后移除的清单中进行。`C:\Games\Example\Selftest` 必须是已存在的工作目录，否则 `doctor`/`--check-files` 会报缺失。

## 复制示例到临时文件再安装

分层版的 `<安装根目录>` 是 `GameDock.exe` 所在目录，单文件版改用已展开的 `<digest>` 目录。`<本机run目录>` 通常为 `%LOCALAPPDATA%\GameDock\data\game_tasks\run`。将占位符替换为实际路径。

```powershell
$tmp = Join-Path $env:TEMP "gamedock-profile-example.json"
# 先把上方某个示例的 JSON 保存到 $tmp，并把路径替换为本机真实值
$helper = "<Skill目录>\scripts\run_profile_cli.ps1"
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -RuntimeRoot "<安装根目录>" -Root "<本机run目录>" validate $tmp --check-files
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -RuntimeRoot "<安装根目录>" -Root "<本机run目录>" doctor
# 在校验通过并确认安装范围后执行以下两行
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -RuntimeRoot "<安装根目录>" -Root "<本机run目录>" install $tmp --check-files
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -RuntimeRoot "<安装根目录>" -Root "<本机run目录>" list
```

`-Root` 是本 helper 的 PowerShell 参数，会转发为 `profile_cli.py` 的 `--root`；其余 CLI 参数原样透传。不要同时传 `-Root` 与 `--root`。直接调用 `profile_cli.py` 时须把 `--root <run>` 或 `--root=<run>` 放在子命令前，例如 `python profile_cli.py --root "<run>" list`。只有使用者确认覆盖同 ID 时才在 `install` 后加 `--replace`。若包内没有 `profile_cli.py`，不要修改源码，也不要要求使用者另装 Python：把临时清单交给使用者从程序库「导入 profiles」导入（同 ID 冲突默认失败，确认覆盖时才勾选替换）。本目录没有单独的 `examples.json`，请把所选示例保存为临时文件；不要修改 GameDock 源码或 `library.json`。
