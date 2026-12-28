# 校验、安装与最小化验证

目标：先证明清单结构合法、路径存在，再在用户授权下用最小化场景证明 GameDock 能正确读取并执行规则；不要把配置通过说成真实目标程序验收通过。

## 1. 只读校验

在本机首次启动 `GameDock.exe` 后，runtime 解包到 `%LOCALAPPDATA%\GameDock\runtime\<digest>\`，CLI 位于 `<runtime>\app\game_tasks\profile_cli.py`。先只读确认该文件存在；可用本 Skill 的定位辅助脚本自动选择同时包含 `python.exe` 与 `app\game_tasks\profile_cli.py` 的 runtime（多个时选最近修改的目录），也可在已知 AppRoot 时直接调用包内 Python：

校验版本一致性：`GameDock-Skill.zip` 应包含根 `README.md` 与 `gamedock-setup` 全部 7 个文件，解压后整体替换 `gamedock-setup/` 目录，不要只覆盖单个 `SKILL.md`；同时用 `Get-Item <GameDock.exe>` 与 `<runtime>\app\game_tasks\profile_cli.py` 的文件版本/修改时间核对 `GameDock.exe` 与 runtime CLI 来自同一次发布。若文件版本或来源不一致，先让使用者重新解压同一次发布的 `GameDock.exe` 再校验。

```powershell
$helper = "<Skill目录>\scripts\run_profile_cli.ps1"
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -Root "<run>" validate "<清单文件>"
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -Root "<run>" validate "<清单文件>" --check-files
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -Root "<run>" doctor

$appRoot = "<runtime目录>\app\game_tasks"
& "<runtime目录>\python.exe" -B "$appRoot\profile_cli.py" --root "<run>" validate "<清单文件>"
```

- 辅助脚本只定位文件并调用包内 Python，不修改文件、不启动程序或 UI、不提权。`-Root` 是本 helper 的 PowerShell 参数，会转发为 `profile_cli.py` 的 `--root`；其余 CLI 参数原样透传，`profile_cli.py` 仍接受 `--root` 与 `--root=<run>`。不要同时传 `-Root` 与 `--root`。可用 `-RuntimeRoot <目录>` 或环境变量 `GAMEDOCK_RUNTIME_ROOT` 覆盖默认 runtime 位置，也可用 `-AppRoot <含 profile_cli.py 的目录>`。找不到时输出中文错误并非零退出。若所用发布包的 runtime 里没有 `profile_cli.py`，不要修改源码，也不要要求使用者安装 Python，转到第 2 节的界面导入。
- `validate` 不写盘；不加 `--check-files` 时只做 schema/规则校验，并仍会列出缺失路径但不以缺失判失败。加 `--check-files` 才要求路径存在。
- `doctor` 检查当前已安装 `<run>\profiles.json` 的结构与路径；不存在清单时是 0 个配置，不代表清单已验证。
- 有错误时退出码通常为 2（参数/解析/校验失败），修复清单后重跑。
- 只读辅助检查：`python -B "<Skill目录>\scripts\inspect_profiles.py" --root "<run>" [--json]`（这是该脚本自己的 `--root`）。输出包含每个 profile、launcher、脚本 exe/working_dir/update、cleanup roots/pattern dir 的存在性和潜在缺失；它不调用 GameDock 模块，也不替代 `validate`。

## 2. 安装与确认

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -Root "<run>" install "<清单文件>" --check-files
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -Root "<run>" list
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -Root "<run>" list --json
```

- `install` 前先让用户确认将新增或替换的 profile id、启动器和脚本范围。新 ID 合并追加；同 ID 默认报错。只有用户明确确认覆盖同 ID 时才加 `--replace`。
- CLI 不自动备份。需要回滚时，用户可把安装前的 `<run>\profiles.json` 复制为单独备份文件；需要移除单个配置可用 `profile_cli.py --root "<run>" remove <profile_id>` 或 `run_profile_cli.ps1 -Root "<run>" remove <profile_id>`（只改清单，不删目标程序文件）。
- 不要手改 `library.json`、`targets.local.json`、GameDock 安装目录或打包资源。

### 桌面界面导入（没有可用 CLI 时）

1. 把生成并自检过的 `profiles.json` 交给使用者，说明清单会引用本机可执行文件并用于启动和清理；只导入使用者信任的清单。
2. 使用者启动 `GameDock.exe`，在程序库工具栏点击「导入 profiles」，选择该 JSON；在确认框中核对路径与范围后点击「导入」。界面不提供整包清单的导出或编辑入口；`profile_cli.py export` 只导出单个 profile。
3. 导入只写入 `<run>\profiles.json`，不修改 `library.json`。新 ID 追加；同 ID 默认冲突并提示失败。只有用户明确确认覆盖同 ID 时，才勾选「覆盖同编号已有配置」（等同 `--replace`）。
4. 记录界面提示与导入后的 profile 列表；不要把界面导入成功写成 `validate` 或 `doctor` 已通过。仍建议在用户授权后用 `inspect_profiles.py` 只读检查潜在路径缺失。

## 3. 查看 GameDock 界面与报告

在用户授权并确认 UAC 后，用户自行启动 GameDock：

- 程序库应出现清单中的 profile 标题和启动选项；可先看列表/预检，不运行真实目标程序。若实际版本的界面没有「导入 profiles」入口，请使用者提供包含该入口的 `GameDock.exe`，或仅在 CLI 实际存在时用随包 CLI。
- 每次运行会在 `<run>\<时间戳-随机>\` 生成 `report.json`、`run.log`；脚本任务另有 `script-output.log`，更新任务另有 `update-output.log`。
- 重点读 `report.json`：`task`、`status`（`done`/`failed`/`timeout`/`cancelled`）、`reason`、`elapsed_sec`、`evidence.profile_id`、`evidence.script_id`、`evidence.exit_code`、`evidence.rule_results`。规则通过看 `rule_results[].ok` 与 `detail`，不要只看 `status`。
- 预检只检查路径和规则，不启动程序/脚本；`status=done` 的预检不是真实任务执行成功。

## 4. 安全的最小实测（先离线，再真实）

先获得用户对“运行什么、多久、会打开什么、清理什么”的明确授权。优先用临时清单和 `python.exe`/`cmd.exe` 假脚本验证 GameDock 的规则引擎，再替换为真实 exe：

1. 把 `references/examples.md` 的离线自测清单保存到临时文件，把 `python.exe` 路径替换为本机 `Get-Command python` 返回的真实绝对路径。
2. 分别覆盖：退出码 0/非 0、stdout `contains`/`regex`、JSON `pointer`/`equals`、日志 `since_start`、`file` 结果、超时（如 `timeout: 1` 配 `time.sleep`）、用户取消、更新成功码和失败。
3. 运行这些假脚本只需 `run_with_game=false`、`standalone=true`；不要为测试规则启动真实目标程序。若测试 `run_with_game=true`，先替换为无害的假 launcher 并征得用户同意。
4. 用 `install --replace` 替换测试清单前先得到用户确认；测完可按用户意愿 `remove` 测试 profile。不要删除真实报告目录或目标程序文件。

规则验证证据至少记录：临时清单路径、执行的 CLI 命令及退出码、报告目录、`evidence.exit_code`、每条规则的 `ok/detail`、超时/取消的 `status`。这只是规则引擎和配置验收。

## 5. 真实目标程序与脚本的最小验收

仅当用户授权真实运行后：

- 先运行脚本自身的只读预检，如 `--help`、`--version`、无副作用的检查参数；确认它们不会自动启动目标程序或修改账号。
- 确认脚本是否会打开目标程序、是否要求前台、是否需要管理员。不要自动填密码、点 UAC、绕过反作弊或注入。
- 记录真实脚本的退出码、日志/JSON/结果文件的实际路径与内容，再更新 `success` 规则；不要把“脚本进程启动成功”或“目标窗口出现”当作“任务完成”。
- 真实运行必须由用户确认；若脚本会消耗资源、修改存档或联网，先说明影响。默认清理启动器、脚本 exe、`script.update.exe`（若配置）及本轮启动的相关子进程；扩大 `cleanup` 前再次征得用户同意。
- 真实验收只以用户定义的目标结果为准（目标程序内的状态变化、脚本报告的成功状态等）。如果无法观察目标，明确列为未验证。

## 6. 哪些通过不等于真实验收

以下都只是配置或机制通过：`validate` 通过、`doctor` 通过、`install/list` 成功、预检 `status=done`、假脚本退出码 0、脚本启动成功、仅启动程序成功、日志出现一行。它们不证明真实任务完成，也不证明真实第三方账号操作成功。

## 7. 失败时如何只改清单

- schema/规则错误：按 `profile_cli.py` 报错修改清单字段或规则，重新 `validate`。
- 路径缺失：重新从本机发现路径，更新清单后 `doctor`，不要改 GameDock 源码或安装目录。
- 脚本启动失败或退出码不符：先看 `script-output.log`、`run.log`、`report.json`，确认参数、工作目录、超时和成功码；只改清单参数。
- 超时/取消后残留：检查本轮进程与清理规则，不要用 `taskkill` 按进程名全杀；需要扩大清理范围时让用户确认后只改 `cleanup`。
- 如果问题来自 GameDock 自身缺字段或 bug：停止，记录报告和复现步骤，向主线程/用户报告，不修改源码、不重新打包。

## 8. 证据模板

```text
profile id: user-...
task id: p-...-daily
启动选项: clean / both-daily / script-daily
清单: <临时清单绝对路径>
CLI: validate exit=0; doctor exit=0; install exit=0; list exit=0（无 CLI 时写“未执行”，并记录界面导入结果）
报告目录: <run>\<时间戳-随机>\
假脚本: exit_code=0; rule_results=[{type, ok, detail}...]
超时/取消: status=timeout/cancelled
真实目标程序: 未验证（未获授权/未运行）
真实脚本: 未验证（未运行）
```
