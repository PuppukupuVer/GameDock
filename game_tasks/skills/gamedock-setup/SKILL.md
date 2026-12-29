---
name: gamedock-setup
description: 为首次接入 GameDock 的本机程序与外部脚本查证运行条件、用少量问题确认未知项，并生成、校验和安装 profiles.json；不适用于修改 GameDock 源码、绕过授权或自动提权。
---

# GameDock 程序与脚本配置

把使用者电脑上的程序启动器、外部脚本、成功判定和清理范围整理为 GameDock 可读取的 `profiles.json`，优先用随包 CLI 校验、安装；没有可用 CLI 时生成清单，交给使用者从桌面界面导入。首次接入时先按 [references/onboarding.md](references/onboarding.md) 查证并只询问阻断配置的未知项；把可确认的事实写入 `profiles.json`，把尚未支持或未验证的界面步骤留在可选的接入计划草案中。你只改使用者数据目录中的清单或使用者指定的临时文件；不要修改 GameDock 源码、安装目录或打包资源。

## 适用与不适用

适用：给 GameDock 首次接入本机程序、为程序绑定外部脚本或更新入口、生成或调整 `profiles.json`、校验清单与路径、在用户授权下做最小化实测。

不适用：修改 GameDock 源码或重新打包、添加内置任务、自动安装或破解目标程序、替代用户登录、绕过 UAC、反作弊或授权、保证第三方脚本的效果。

## 1. 先检查环境

只读确认以下信息，不启动目标程序、助手或正式 UI：

1. 找到本机 `GameDock.exe`，核实绝对路径和可信来源，不启动它。`GameDock-Skill.zip` 包含根 `README.md`、`LICENSE`、`THIRD_PARTY_NOTICES.md`、`LICENSES/ok-script-LICENSE.txt` 和 `gamedock-setup/` 下的 8 个文件。独立更新 Skill 时整体替换 `gamedock-setup/`，无需重建宿主。
2. 分层版安装根目录应含 `runtime\python.exe` 和 `app\game_tasks\profile_cli.py`。兼容单文件版已展开的 `%LOCALAPPDATA%\GameDock\runtime\<digest>` 下应含 `python.exe` 和 `app\game_tasks\profile_cli.py`。核实来源及配套关系，文件时间和哈希本身不能认证来源。
3. 确定数据目录。GameDock 优先使用 `%LOCALAPPDATA%\GameDock\data\game_tasks`，运行数据在 `%LOCALAPPDATA%\GameDock\data\game_tasks\run`。随包 CLI 默认读取 `GAMEDOCK_RUN_DIR`；未设置时，若 `%LOCALAPPDATA%\GameDock\data\game_tasks` 存在用其 `run`，否则用 CLI 自身旁边的 `run`。把最终 run 目录明确记录下来。
4. 检查 `<run>\profiles.json`、`<run>\library.json`，以及已有 `<run>\<时间戳-随机>\report.json` 报告和日志。已有报告只能作为旧证据，不能代替本次实测。
5. 默认分层版使用 `asInvoker`，通常以普通权限启动。只有兼容单文件版要求管理员权限。确认第三方程序是否还会请求 UAC，不自行提权或点击 UAC。

只读辅助脚本：

```powershell
python -B "<Skill目录>\scripts\inspect_profiles.py" --root "<run目录>"
python -B "<Skill目录>\scripts\inspect_profiles.py" --root "<run目录>" --json
```

它不会修改文件、不会启动程序，只解析 JSON 并列出路径存在性。这里的 `--root` 是 `inspect_profiles.py` 自己的 CLI 参数。

随包 CLI 可用时，用本 Skill 的 PowerShell 定位辅助脚本，不必硬编码任何机器路径，也不要求使用者安装 Python：

```powershell
$helper = "<Skill目录>\scripts\run_profile_cli.ps1"
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -RuntimeRoot "<安装根目录>" -Root "<本机run目录>" doctor
```

- 分层版的 `-RuntimeRoot` 指向含 `GameDock.exe` 的安装根目录，单文件版指向已核实的解包目录。`-Root` 显式选择本机 run 目录并转发为 CLI 的 `--root`，不要同时传两者。
- 辅助脚本调用包内 Python 并返回 CLI 退出码，不主动提权。`doctor` 检查已安装的清单。
- 若所用发布包的 runtime 中没有 `profile_cli.py`，不要修改源码，也不要要求使用者安装 Python。只生成清单，由使用者通过桌面界面导入，并如实记录 CLI 校验未执行。

## 2. 发现真实路径

- 从桌面/开始菜单快捷方式、卸载项、运行中的进程、安装目录或程序平台库反查，不按固定盘符、旧教程或无关机器的路径猜。
- 区分启动器、程序本体、脚本、更新器和日志/结果文件；每个 `.exe` 都确认是本机真实存在的文件。
- 不要把其他机器的路径、账号、token 或个人信息写进清单。清单里只放本机路径和使用者确认的参数。
- 没有找到时把缺口列给用户，不要用相对路径、UNC 路径或编造的路径凑数。

## 3. 与用户确认脚本行为

首次接入先按 [references/onboarding.md](references/onboarding.md) 只读查证 README、已有帮助与版本输出、配置样例和旧报告。未经明确授权，禁止执行第三方程序，包括 `--help`、`--version`。只询问影响配置的未知项，已确认的内容不重复问。分别了解脚本启动和更新的 CLI 或 GUI 方式、游戏直启或经启动器点击开始的步骤、更新与重启流程、标题页或主页接管条件。

整理下列信息并保留证据，真实运行前另行核实授权范围。

- 脚本真实用途和发布者，是否可信、是否读取账号或修改目标程序文件。
- 完整参数、工作目录、是否会自动启动目标程序、是否需要前台窗口/独占输入。
- 是否需要管理员、是否会触发 UAC、预计运行时长和可接受的超时。
- 成功判据：退出码、标准输出/错误、结构化 JSON、日志或结果文件。优先采用退出码或结构化 JSON/日志。
- 更新入口（可执行文件、参数、成功退出码、超时）。
- 清理范围：默认清理启动器、脚本 exe、`script.update.exe`（若配置）及本轮启动的相关子进程。只有用户明确确认后才添加目录、文件或文件名模式。

不能确认成功判据时，不要宣称成功，也不要写一个永远为真的规则。

把已确认事实写入 `profiles.json`。以下内容当前无法由现有 schema 表达，不要发明字段：自动点击启动器或更新弹窗、识别标题页/主页/结算页、判断从哪一步接管脚本、自动重试 UAC。可以另写可选的 `onboarding-plan.json` 记录 `confirmed`、`unknown`、`manual`、`unsupported`、`planned` 和 `flow_plan: null`；该文件是接入记录，当前 GameDock 不会执行它。

## 4. 生成 profiles.json

完整字段、默认值和限制见 [references/schema.md](references/schema.md)。规则类型只有 `exit_code`、`output`、`file`、`json`、`log`、`all`、`any`；不要发明其他规则或字段。顶层必须是：

```json
{"schema": 1, "profiles": []}
```

先写临时文件。若 CLI 可用，用下面的辅助脚本校验和安装：

```powershell
$helper = "<Skill目录>\scripts\run_profile_cli.ps1"
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -RuntimeRoot "<安装根目录>" -Root "<本机run目录>" validate "<临时文件>" --check-files
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -RuntimeRoot "<安装根目录>" -Root "<本机run目录>" doctor
# 使用者确认安装范围且校验通过后再执行
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -RuntimeRoot "<安装根目录>" -Root "<本机run目录>" install "<临时文件>" --check-files
```

约束：

- 不要手改 `library.json`；`profiles.json` 不会修改 `library.json`。
- 程序库页面提供「导入 profiles」入口：桌面确认框显示清单文件路径，网页确认框显示安全提示，均提供「覆盖同编号已有配置」复选框；完整 profile、启动器和脚本明细须先通过 `validate`/`inspect_profiles.py` 或 JSON 原文核对。导入只写入 `<run>\profiles.json`，不会修改 `library.json`。同 ID 默认冲突报错；只有使用者明确确认覆盖同 ID 时才勾选「覆盖同编号已有配置」，等同于 CLI 的 `--replace`。界面不提供整包清单的导出或编辑入口；`profile_cli.py export` 只导出单个 profile，覆盖已有输出文件须加 `--force`。
- 不要修改 GameDock 安装目录或打包资源。若 runtime/CLI 不存在：只生成清单交给使用者通过 GameDock 桌面界面导入，或请使用者提供包含 `profile_cli.py` 的发布包；不要修改源码，也不要要求使用者另装 Python。
- `--replace` 仅在用户确认覆盖同 ID 配置后使用。安装前若要保留旧清单，请用户自行复制备份；CLI 不会自动创建 `.bak`。

## 5. 校验、安装与最小化实测

按 [references/verification.md](references/verification.md) 执行：CLI 可用时走 `validate` → `doctor` → `install`（必要时用户确认后 `install --replace`）→ `list`；没有 CLI 时改走桌面界面导入，并记录 CLI 校验未执行。随后查看 GameDock 界面/报告。

用户授权后才运行真实目标程序或脚本。先做离线/最小化验证，例如用本机 `python.exe` 作为假脚本测试退出码、日志、JSON、超时和取消，再替换为真实 exe；不要用真实目标程序来试探规则。CLI 的 `run`、`preflight`、`update` 应显式指定隔离 `--root`；默认目录须额外确认 `--allow-default-root`。CLI 只执行任务引擎，不做桌面任务结束后的自动进程清理；清理须另行走已确认的界面操作。禁止自动填密码、点击 UAC、绕过反作弊或注入；不得用 `taskkill` 按进程名全杀。

## 6. 交付给用户

完成后列出：

- 新增的 task id（`p-<profile id 去前缀后前8位>-<script id>`）、profile id 与启动选项（`clean`、`both-<id>`、`script-<id>`）。
- 验证证据：命令及退出码、报告目录/路径、`evidence.exit_code`、`rule_results` 中通过的规则、已实际跑过的假脚本场景。更新任务对应 `evidence.update_exit_code`，没有主脚本 `rule_results`。
- 未验证项：真实目标程序的任务是否完成、真实脚本是否达到预期目标、管理员/UAC 场景、未运行的更新入口。
- 当前能力边界：哪些步骤当前可由 GameDock 固定逻辑执行，哪些仍需手动，哪些属于未来通用流程引擎。
- 已修改文件仅限新增的 Skill 文件、临时清单或 `<run>\profiles.json`（以及用户确认过的临时测试文件）。

首次接入问答与能力计划见 [references/onboarding.md](references/onboarding.md)，示例与可复制清单见 [references/examples.md](references/examples.md)。
