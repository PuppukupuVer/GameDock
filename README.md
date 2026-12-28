# GameDock

GameDock 是一个面向 Windows 的通用桌面与脚本任务框架：提供桌面启动器、本机网页控制台、命令行任务引擎、Windows 窗口与 Android ADB 控制器，以及基于 `profiles.json` 的自选程序、外部脚本与更新入口配置机制。仓库不内置任何具体游戏适配或游戏任务，所有目标程序、参数、成功判定与清理范围均由使用者在本机配置。

> 仓库不包含目标程序本体、第三方助手、账号、密钥或特定使用者的本机数据。真实运行需要用户在本机自行准备环境并明确授权；自动化能力仅用于你合法拥有或获授权使用的程序与设备。

## 归属与致谢

本项目在 Windows 输入消息格式等方面参考了 **[ok-script](https://github.com/ok-oldking/ok-script)**（亦见 [ok-script.com](https://ok-script.com/)），在此向 ok-script 及其作者致谢。ok-script 采用 Apache-2.0，并附加 Commons Clause License Condition v1.0 与 additional terms；其许可证原文与附加条款见 [LICENSES/ok-script-LICENSE.txt](LICENSES/ok-script-LICENSE.txt)。

ok-script 仍受其原许可证约束；本项目的 AGPL-3.0 不替代其许可证。工程审计仅确认 `game_tasks/controllers/win32.py` 中 `key_lparam` 的注释涉及 ok-script / Windows 键盘消息格式，具体复制或改编认定与完整审计见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

运行时依赖的版本与许可证同样记录在 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 核心能力

- **桌面启动器（GameDock）**：本机程序库首页、手动打卡、清单导入与受控进程清理；内置 Python 运行时与 WebView2 界面，首次启动会展开到本机目录。
- **本机网页控制台**：与桌面版共用 `127.0.0.1:18765`，可检查目标、预检、单独运行、查看运行记录与截图；关闭标签页后服务仍保留，需在页面右上角退出。
- **声明式清单**：`profiles.json` 可描述本机程序启动器、外部脚本任务、成功判定规则、独立更新入口与清理范围，并可用 `profile_cli.py` 离线校验、安装、导出单个 profile 与排查；桌面版与网页控制台均提供「导入 profiles」入口。
- **命令行与目标配置**：`main.py` 提供 `list`、`windows`、`devices`、`check`、`run` 等命令；Windows 窗口与 ADB 目标通过 `targets.local.json` 配置，输入方式可选 `front` 或 `postmessage`。
- **任务扩展**：`game_tasks/tasks/` 默认不注册任何内置任务；可通过 `profiles.json` 接入自选程序与脚本，或在源码中按通用 `Task` 接口自行注册任务。

## 使用边界

- **平台**：仅支持 Windows。桌面版与网页控制台面向 Windows 桌面程序；命令行中的安卓能力依赖可用的 `adb` 与已授权设备。
- **真实输入与前台占用**：使用 `front` 的控制器在发送点击或按键前会核验窗口身份、前台与遮挡，不满足即停止；`postmessage` 是尽力而为的窗口消息，返回成功不代表目标程序已响应，必须以画面变化验收。不要在同一时间让多个工具控制同一窗口或设备。
- **管理员权限与 UAC**：桌面版主程序以 `requireAdministrator` 启动，双击会触发一次 UAC；清理进程时受本机权限约束。GameDock 不接收任意命令、坐标或目标路径。
- **成功判定以实际证据为准**：任务结果来自本轮报告、新增日志、进程状态或画面，不以「已发送指令」代替成功。各配置的成功条件由清单中的 `success` 规则定义。
- **合规与条款**：请自行确认并遵守目标程序的服务条款、所在地区法律及账号规则；因使用本工具导致的账号或数据风险由使用者承担。本项目不提供绕过检测、破解或规避授权的能力。
- **不随仓库分发的内容**：目标程序客户端、第三方助手安装包、账号、密钥、本机配置、运行报告与截图均不提交；本仓库也不包含 `dist/` 构建产物。

## 快速开始

### 桌面版

1. 从发布页获取 `GameDock.exe`（若发布页提供校验和，请先核验），复制到本机任意目录并双击。
2. 首次启动会展开内置运行文件到 `%LOCALAPPDATA%\GameDock\runtime\<digest>\`，随后打开程序库；启动时不会自动运行任何程序。
3. 在界面中检查目标、在「启动选项」里选择仅启动程序的 `clean` 选项或运行已配置的脚本，并查看「运行记录」与打卡状态。

详细说明见 [game_tasks/README.md](game_tasks/README.md)。

### 从源码运行

需要 Python 3.10+ 与 Pillow（`pip install -r game_tasks/requirements.txt`）。在仓库根目录执行：

```powershell
python game_tasks/main.py --help
python game_tasks/main.py list
python game_tasks/main.py windows
python game_tasks/main.py devices
```

`run` 默认只校验环境与配置；在末尾追加 `--execute` 才会真正执行并发送输入，请确认本机环境与授权后再使用。默认 `tasks` 为空，可通过 `profiles.json` 或源码中的通用任务注册机制扩展。

### 网页控制台

双击 `game_tasks\启动控制台.cmd`，或执行：

```powershell
python game_tasks/panel.py
```

然后在浏览器打开 <http://127.0.0.1:18765/>。桌面版与网页版共用该端口；先启动的一方会被另一方复用。

### 命令行与目标配置

```powershell
python game_tasks/main.py windows              # 列出可见窗口
python game_tasks/main.py devices              # 列出已连接 ADB 设备
python game_tasks/main.py check desktop --delay 3
```

首次配置目标时，将 `game_tasks/targets.example.json` 复制为 `game_tasks/targets.local.json` 并填写本机窗口标题、设备序列号或包名；`check` 只读画面，不发送点击或按键。

### 构建与测试

修改桌面版后在仓库根目录执行（需要 Windows 与 .NET Framework 64 位编译器；首次构建会联网下载并校验固定版本依赖）：

```powershell
python -B -m unittest discover -s game_tasks/tests
python -B game_tasks/desktop/build.py --install
python -B game_tasks/desktop/smoke.py
```

`build.py` 在本机构建目录生成桌面程序与 `GameDock-Skill.zip`；`smoke.py` 使用临时端口与临时数据目录，不启动任何目标程序。仓库不提交这些构建产物。

## 目录导航

| 路径 | 说明 |
|---|---|
| [game_tasks/](game_tasks/) | 桌面版、网页控制台、任务引擎与通用控制器，详见 [game_tasks/README.md](game_tasks/README.md) |
| [game_tasks/main.py](game_tasks/main.py) · [panel.py](game_tasks/panel.py) | 命令行入口与本机网页服务 |
| [game_tasks/desktop/](game_tasks/desktop/) | 桌面启动器源码、构建脚本与冒烟测试 |
| [game_tasks/tasks/](game_tasks/tasks/) | 任务扩展接口与默认任务注册表 |
| [game_tasks/skills/](game_tasks/skills/) | 面向 Agent 的 `gamedock-setup` Skill 与使用说明 |
| [game_tasks/profiles.py](game_tasks/profiles.py) · [profile_cli.py](game_tasks/profile_cli.py) | `profiles.json` 清单解析与离线 CLI |
| [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) · [LICENSES/](LICENSES/) | 第三方组件清单与许可证原文 |

## 配置与本机数据

仓库不包含任何使用者的本机目录、账号或安装位置；默认路径按当前用户的数据目录计算，可用环境变量覆盖。

- **打包版数据目录**：`%LOCALAPPDATA%\GameDock\data\game_tasks`。`targets.local.json` 位于该目录，`run\` 下保存 `library.json`、`profiles.json`、`checklist.json`、运行报告、日志与锁。
- **源码模式**：默认使用 `game_tasks\run\`（已被 Git 忽略）；`profile_cli.py` 未指定 `--root` 时依次使用 `GAMEDOCK_RUN_DIR`、`%LOCALAPPDATA%\GameDock\data\game_tasks\run` 或自身旁的 `run`。
- **清单文件**：`profiles.json` 描述自选程序与脚本任务；`library.json` 保存桌面版简单自选启动器，两者独立，导入 profiles 不会修改 `library.json`。
- **目标配置**：`targets.local.json` 由 `targets.example.json` 复制而来，保存窗口标题、ADB 序列号、包名与输入方式；不会随源码或分发包提供。
- **日志与报告**：GameDock 自身的运行记录包含 `run.log` 与本轮 `report.json`，保存在本机数据目录，不会自动删除，也不随仓库分发。

## Skill 与配置

`game_tasks/skills/gamedock-setup/` 是面向 Agent 的配置 Skill，用于为本机程序与外部脚本发现路径、生成并校验 `profiles.json`，再通过随包 CLI 或 GameDock 程序库导入。Skill 源码包含 `SKILL.md`、`references/`、`scripts/` 与 `agents/`。

构建脚本 `game_tasks/desktop/build.py` 会生成 `GameDock-Skill.zip`。ZIP 内含根 `README.md`（来自 `game_tasks/skills/README.md`）与 `gamedock-setup/` 下的 7 个文件，共 8 个文件：`SKILL.md`、`agents/openai.yaml`、`references/schema.md`、`references/verification.md`、`references/examples.md`、`scripts/inspect_profiles.py`、`scripts/run_profile_cli.ps1`。

使用时可解压 `GameDock-Skill.zip`，将 `gamedock-setup/` 放入自己的 Agent Skills 目录（例如 `~/.codex/skills/gamedock-setup/`），或直接让 Agent 读取解压目录。随后让 Agent 按 Skill 为本机程序生成、校验并安装 `profiles.json`；若不使用 CLI，则由使用者通过 GameDock 程序库的「导入 profiles」导入。打包版首次使用随包 CLI 前，需先启动一次 `GameDock.exe` 以展开 runtime。

发布或共享时只需提供 `GameDock.exe` 与 `GameDock-Skill.zip`，不要包含本机的 `targets.local.json`、`library.json`、`profiles.json`、运行报告、截图或账号。Skill 本身不执行程序、不授予管理员权限，真实运行和 UAC 由使用者在本地确认。详见 [game_tasks/skills/README.md](game_tasks/skills/README.md)。

## 许可证

- **根项目**：GNU Affero General Public License v3.0（AGPL-3.0），完整原文见 [LICENSE](LICENSE)。
- **运行时依赖**：Pillow（MIT-CMU）、WebView2 SDK（BSD-3-Clause）、CPython（PSF-2.0）等，各自保留原许可证，不因根项目许可而改变。
- **参考项目**：ok-script（Apache-2.0 + Commons Clause + additional terms）仅作为参考；其仍受原许可证约束，本项目的 AGPL-3.0 不替代其许可证。如未来复制或改编其代码，需按对应许可证处理。

组件版本、许可证文本位置与审计说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 与 [LICENSES/](LICENSES/)；以上不构成对具体分发或使用场景的法律保证。
