# GameDock

GameDock 是一个面向 Windows 的通用桌面与脚本任务框架：提供桌面启动器、本机网页控制台、命令行任务引擎、Windows 窗口与 Android ADB 控制器，以及基于 `profiles.json` 的自选程序、外部脚本与更新入口配置机制。仓库不内置任何具体游戏适配或游戏任务，所有目标程序、参数、成功判定与清理范围均由使用者在本机配置。

> 仓库不包含目标程序本体、第三方助手、账号、密钥或特定使用者的本机数据。真实运行需要用户在本机自行准备环境并明确授权；自动化能力仅用于你合法拥有或获授权使用的程序与设备。

## 归属与致谢

本项目在 Windows 输入消息格式等方面参考了 **[ok-script](https://github.com/ok-oldking/ok-script)**（亦见 [ok-script.com](https://ok-script.com/)），在此向 ok-script 及其作者致谢。ok-script 采用 Apache-2.0，并附加 Commons Clause License Condition v1.0 与 additional terms；其许可证原文与附加条款见 [LICENSES/ok-script-LICENSE.txt](LICENSES/ok-script-LICENSE.txt)。

ok-script 仍受其原许可证约束；本项目的 AGPL-3.0 不替代其许可证。工程审计仅确认 `game_tasks/controllers/win32.py` 中 `key_lparam` 的注释涉及 ok-script / Windows 键盘消息格式，具体复制或改编认定与完整审计见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

运行时依赖的版本与许可证同样记录在 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 核心能力

- **桌面启动器（GameDock）**：本机程序库首页、手动打卡、清单导入与受控进程清理；使用 WebView2 界面，分层发布包从同目录的 `runtime/` 与 `app/` 加载 Python 环境与框架，兼容单文件包会展开内嵌 payload。
- **本机网页控制台**：与桌面版共用 `127.0.0.1:18765`，可检查目标、预检、单独运行、查看运行记录与截图；关闭标签页后服务仍保留，需在页面右上角退出。
- **声明式清单**：`profiles.json` 可描述本机程序启动器、外部脚本任务、成功判定规则、独立更新入口与清理范围，并可用 `profile_cli.py` 校验、安装、导出单个 profile、排查，或在隔离 `--root` 中执行 `run`/`preflight`/`update`；桌面版与网页控制台均提供「导入 profiles」入口。CLI 执行不代替界面的任务后自动清理或「停止」按钮。
- **命令行与目标配置**：`main.py` 提供 `list`、`windows`、`devices`、`check`、`run` 等命令；Windows 窗口与 ADB 目标通过 `targets.local.json` 配置，输入方式可选 `front` 或 `postmessage`。
- **Agent 辅助接入**：配合 `gamedock-setup` Skill，Agent 可根据使用者提供的程序与脚本路径、以及已确认的运行行为生成并校验 `profiles.json`；GameDock 本身不自动识别脚本能力或保证脚本可操作目标程序。
- **分层打包**：默认将 `GameDock.exe`、`update.py`、`runtime/`、`app/`、`resources/` 和 `GameDock.manifest.json` 一起分发。框架和 Skill 可分别打包，分层便携版支持在桌面窗口内检查框架更新、准备新版并重启切换。
- **任务扩展**：`game_tasks/tasks/` 默认不注册任何内置任务；可通过 `profiles.json` 接入自选程序与脚本，或在源码中按通用 `Task` 接口自行注册任务。

## 用 Agent 接入本机程序

GameDock 本身不自动识别游戏或脚本。它通过 `profiles.json` 接收使用者确认过的程序、脚本和行为规则；Agent 配合 `gamedock-setup` Skill 可以辅助生成这份配置，但 GameDock 不会在运行时调用 Agent，也不会仅凭两个路径推断脚本的真实能力。

1. 使用者完整解压 `GameDock-portable.zip`，或准备兼容单文件版 `GameDock.exe`，并让 Agent 读取 `GameDock-Skill.zip` 中的 `gamedock-setup` Skill。
2. 使用者提供游戏启动器和外部脚本的 `.exe` 路径。没有启动器时提供能直启的游戏本体路径。如已知，可附脚本说明、参数、工作目录、运行顺序、成功判据、更新入口和清理范围。
3. Agent 只读检查路径、README、既有帮助和版本输出、日志及配置。未经明确授权不得运行第三方程序，即使参数是 `--help` 或 `--version`。Agent 把已确认的行为写入 `profiles.json`，用 `profile_cli.py validate --check-files` 校验草案，用 `doctor` 检查已有配置，再按授权安装或交由使用者导入。
4. GameDock 读取清单后负责启动程序或脚本、预检、运行、停止、保存报告、执行已配置的更新入口，以及按清单规则清理本轮进程。游戏内操作仍由脚本自行完成，或由开发者在通用任务接口中实现。

接入时需要区分“已知信息”和“Agent 推断”：脚本是否要先启动目标程序、是否支持仅运行脚本、是否真的有更新入口、怎样才算成功、需要哪些参数、是否要求管理员或前台，都不能只凭游戏路径和脚本路径可靠判断。Agent 可以参考脚本文档和输出做辅助整理，但无法确认时应明确列为未验证，不能编造成功规则，也不能保证第三方脚本能够操作目标程序。`background` 只是传给任务层的提示；`input` 偏好只影响 GameDock 自己的控制器，不代表外部脚本自动获得前台或后台输入能力。

### 首次接入与日常执行

首次接入时，[gamedock-setup Skill](game_tasks/skills/gamedock-setup/SKILL.md) 指引 Agent 只问材料无法确认且影响配置的问题。例如脚本启动和更新各有命令行入口还是需要点界面，游戏能否直启，若有启动器谁负责点击开始、处理更新和重启，脚本从标题页还是主页接管。详见[接入问题与配置映射](game_tasks/skills/gamedock-setup/references/onboarding.md)。可选的 `onboarding-plan.json` 只记录证据、未知项和手动步骤，GameDock 不会执行它。

日常执行不调用 Agent。GameDock 只按已确认的配置启动、等待、验收和清理。启动器自动点击、标题页/主页识别、更新弹窗处理、脚本接管点判断和通用流程执行器属于后续设计，当前 `profiles.json` 不包含这些字段，详见 [docs/architecture.md](docs/architecture.md)。

## 使用边界

- **平台**：仅支持 Windows。桌面版与网页控制台面向 Windows 桌面程序；命令行中的安卓能力依赖可用的 `adb` 与已授权设备。
- **真实输入与前台占用**：使用 `front` 的控制器在发送点击或按键前会核验窗口身份、前台与遮挡，不满足即停止；`postmessage` 是尽力而为的窗口消息，返回成功不代表目标程序已响应，必须以画面变化验收。不要在同一时间让多个工具控制同一窗口或设备。
- **管理员权限与 UAC**：默认分层版使用 `asInvoker`，从普通权限环境启动时不主动请求提权。仅兼容单文件版使用 `requireAdministrator`。目标程序或脚本仍可能单独请求 UAC，清理进程受当前权限限制。
- **成功判定以实际证据为准**：任务结果来自本轮报告、新增日志、进程状态或画面，不以「已发送指令」代替成功。各配置的成功条件由清单中的 `success` 规则定义。
- **合规与条款**：请自行确认并遵守目标程序的服务条款、所在地区法律及账号规则；因使用本工具导致的账号或数据风险由使用者承担。本项目不提供绕过检测、破解或规避授权的能力。
- **不随仓库分发的内容**：目标程序客户端、第三方助手安装包、账号、密钥、本机配置、运行报告与截图均不提交；本仓库也不包含 `dist/` 构建产物。

## 快速开始

### 桌面版

1. 从可信发布页获取 `GameDock-portable.zip` 与 `GameDock-Skill.zip`，或按下方说明从源码构建。若有可信校验和，请先核验。将便携包完整解压到独立目录，保留空的 `resources/` 目录。Skill 单独解压供 Agent 读取。
2. 启动 `GameDock.exe` 会校验并加载外部运行时与框架；兼容的单文件 `GameDock.exe` 仍会把内嵌运行文件展开到 `%LOCALAPPDATA%\GameDock\runtime\<digest>\`。启动时不会自动运行任何程序。
3. 在界面中检查目标、在「启动选项」里选择仅启动程序的 `clean` 选项或运行已配置的脚本，并查看「运行记录」与打卡状态。桌面右上角电源按钮会关闭窗口和本地服务；网页控制台的该按钮只关闭网页服务。

详细说明见 [game_tasks/README.md](game_tasks/README.md)。

### 更新 GameDock 框架

首次使用桌面更新功能，请完整解压包含新版宿主和更新器的可信分层包 `GameDock-portable.zip`。单独替换 `app/` 无法给旧宿主增加此功能。桌面版须使用自己启动的本地服务。若已单独启动网页服务，请等任务结束后退出该服务，再打开 `GameDock.exe`。

1. 在桌面窗口顶部的 **GameDock 框架** 栏点「检查更新」，核对 [GitHub 稳定版发布记录](https://github.com/PuppukupuVer/GameDock/releases) 和目标版本。任务列表中的「仅更新」用于外部脚本。
2. 有兼容更新时，点「一键更新」并在系统对话框确认。更新器会下载并校验应用包，在当前安装目录旁生成新版目录，保留旧目录。
3. 等任务结束，由使用者手动备份共用的 `%LOCALAPPDATA%\GameDock\data\game_tasks`，核对新版路径，点「重启切换」并确认。更新器不备份、也不回滚共用数据。旧快捷方式仍指向旧版，请自行改指新目录中的 `GameDock.exe`。

也可在便携包根目录打开 PowerShell，先运行 `check`，确认版本和兼容性后运行 `prepare`。

```powershell
.\runtime\python.exe -B .\update.py check
.\runtime\python.exe -B .\update.py prepare
```

命令行只准备新版目录。请等任务结束，退出旧版和网页服务，备份共用数据，再手动启动新版。**手动回退**时先退出新版及其服务，按需恢复数据，再启动旧目录中的 `GameDock.exe`。

更新由使用者手动触发，不修改外部脚本或独立安装的 Skill。发布包未签名，更新器也不保证目标版本更高。在线更新需能访问 GitHub API 与 Release 附件域名；若网络受限或 `runtime/` 发生变化，请下载完整 `GameDock-portable.zip` 手动解压替换。详见[发布要求与更新限制](docs/architecture.md)。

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

首次配置目标时，将 `game_tasks/targets.example.json` 复制为 `game_tasks/targets.local.json` 并填写本机窗口标题、设备序列号或包名；`check` 只读画面，不发送点击或按键。

```powershell
python game_tasks/main.py windows              # 列出可见窗口
python game_tasks/main.py devices              # 列出已连接 ADB 设备
python game_tasks/main.py check desktop --delay 3
```

### 构建与测试

修改桌面版后在仓库根目录执行（需要 Windows 与 .NET Framework 64 位编译器；首次构建会联网下载并校验固定版本依赖）：

```powershell
python -B -m unittest discover -s game_tasks/tests
python -B game_tasks/desktop/build.py --split
python -B game_tasks/desktop/smoke.py
```

`build.py` 默认使用 `--split`，输出到 `game_tasks/desktop/dist/`。首次使用请完整解压 `GameDock-portable.zip`，分层版禁止使用 `--install`。`smoke.py` 使用临时端口与临时数据目录，不启动目标程序。仓库不提交构建产物。

- `--app-only` 复用上次分层构建的清单，仅重建 `GameDock-app.zip` 与配套的 `GameDock.manifest.json`。两者须在同一稳定版 Release 中发布，且 GitHub API 必须为两者提供 SHA-256 摘要。仅当 `runtime/` 和 `resources/` 与发布清单一致时才能准备框架更新。要更新完整便携包需另跑 `--split`。
- `--skill-only` 仅生成独立 `GameDock-Skill.zip`。`--embedded` 生成需管理员权限的兼容单文件版，构建后须另跑 `python -B game_tasks/desktop/smoke.py --embedded` 验证。

## 目录导航

| 路径 | 说明 |
|---|---|
| [game_tasks/](game_tasks/) | 桌面版、网页控制台、任务引擎与通用控制器，详见 [game_tasks/README.md](game_tasks/README.md) |
| [game_tasks/main.py](game_tasks/main.py) · [panel.py](game_tasks/panel.py) | 命令行入口与本机网页服务 |
| [game_tasks/desktop/](game_tasks/desktop/) | 桌面启动器源码、构建脚本与冒烟测试 |
| [game_tasks/tasks/](game_tasks/tasks/) | 任务扩展接口与默认任务注册表 |
| [game_tasks/skills/](game_tasks/skills/) | 面向 Agent 的 `gamedock-setup` Skill 与使用说明 |
| [game_tasks/profiles.py](game_tasks/profiles.py) · [profile_cli.py](game_tasks/profile_cli.py) | `profiles.json` 清单解析与离线 CLI |
| [docs/architecture.md](docs/architecture.md) | 首次接入、日常执行与宿主/runtime/app/资源解耦设计 |
| [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) · [LICENSES/](LICENSES/) | 第三方组件清单与许可证原文 |

## 配置与本机数据

仓库不包含任何使用者的本机目录、账号或安装位置；默认路径按当前用户的数据目录计算，可用环境变量覆盖。

- **打包版数据目录**：`%LOCALAPPDATA%\GameDock\data\game_tasks`。`targets.local.json` 位于该目录，`run\` 下保存 `library.json`、`profiles.json`、`checklist.json`、运行报告、日志与锁。
- **源码模式**：`panel.py` 与 `main.py` 默认使用 `game_tasks\run\`，可用 `GAMEDOCK_RUN_DIR` 覆盖；`main.py` 的 `targets.local.json` 默认位于源码目录，可用 `GAMEDOCK_DATA_DIR` 指定其所在目录。`profile_cli.py` 未指定 `--root` 时依次使用 `GAMEDOCK_RUN_DIR`、已存在的 `%LOCALAPPDATA%\GameDock\data\game_tasks\run` 或自身旁的 `run`。直接调用时 `--root` 必须放在子命令之前。
- **清单文件**：`profiles.json` 描述自选程序与脚本任务；`library.json` 保存桌面版简单自选启动器，两者独立，导入 profiles 不会修改 `library.json`。
- **目标配置**：`targets.local.json` 由 `targets.example.json` 复制而来，保存窗口标题、ADB 序列号、包名与输入方式；不会随源码或分发包提供。
- **日志与报告**：GameDock 自身的运行记录包含 `run.log` 与本轮 `report.json`，保存在本机数据目录，不会自动删除，也不随仓库分发。

## Skill 与配置

`game_tasks/skills/gamedock-setup/` 是面向 Agent 的配置 Skill，用于为本机程序与外部脚本发现路径、生成并校验 `profiles.json`，再通过随包 CLI 或 GameDock 程序库导入。Skill 源码包含 `SKILL.md`、`references/`、`scripts/` 与 `agents/`。

构建脚本 `game_tasks/desktop/build.py` 会生成 `GameDock-Skill.zip`。ZIP 内含根 `README.md`（来自 `game_tasks/skills/README.md`）、`LICENSE`、`THIRD_PARTY_NOTICES.md`、`LICENSES/ok-script-LICENSE.txt`，以及 `gamedock-setup/` 下的 8 个文件，共 12 个文件：`SKILL.md`、`agents/openai.yaml`、`references/schema.md`、`references/verification.md`、`references/examples.md`、`references/onboarding.md`、`scripts/inspect_profiles.py`、`scripts/run_profile_cli.ps1`。

使用时可解压 `GameDock-Skill.zip`，将 `gamedock-setup/` 放入自己的 Agent Skills 目录（例如 `~/.codex/skills/gamedock-setup/`），或直接让 Agent 读取解压目录。随后让 Agent 按 Skill 先查证、再询问少量未知项，并为本机程序生成、校验和安装 `profiles.json`；若不使用 CLI，则由使用者通过 GameDock 程序库的「导入 profiles」导入。分层发布包的 CLI 位于 `<安装目录>\app\game_tasks\profile_cli.py`，兼容单文件包首次使用 CLI 前需先启动一次 `GameDock.exe` 以展开 runtime。

发布或共享时提供分层桌面发布包（或兼容的单文件 `GameDock.exe`）与 `GameDock-Skill.zip`，不要包含本机的 `targets.local.json`、`library.json`、`profiles.json`、运行报告、截图或账号。Skill 本身不执行程序、不授予管理员权限，真实运行和 UAC 由使用者在本地确认。详见 [game_tasks/skills/README.md](game_tasks/skills/README.md)。

## 许可证

- **根项目**：GNU Affero General Public License v3.0（AGPL-3.0），完整原文见 [LICENSE](LICENSE)。
- **运行时依赖**：Pillow（MIT-CMU）、WebView2 SDK（BSD-3-Clause）、CPython（PSF-2.0）及 Python 标准库附带组件，各自保留原许可证，不因根项目许可而改变。
- **参考项目**：ok-script（Apache-2.0 + Commons Clause + additional terms）仅作为参考；其仍受原许可证约束，本项目的 AGPL-3.0 不替代其许可证。如未来复制或改编其代码，需按对应许可证处理。

组件版本、许可证文本位置与审计说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 与 [LICENSES/](LICENSES/)；以上不构成对具体分发或使用场景的法律保证。
