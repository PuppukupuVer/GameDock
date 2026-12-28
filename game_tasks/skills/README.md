# GameDock Skill 分发说明

`GameDock-Skill.zip` 是面向朋友分发的 Skill 产物，由构建流程从 `game_tasks/skills/` 打包生成。ZIP 内保持以下目录结构，共 8 个文件：根 `README.md` 加 `gamedock-setup` 全部 7 个文件，不要只发 `SKILL.md` 而漏掉 `references/`、`scripts/`、`agents/`：

```text
README.md
gamedock-setup/
├── SKILL.md
├── agents/openai.yaml
├── references/{schema,verification,examples}.md
└── scripts/
    ├── inspect_profiles.py
    └── run_profile_cli.ps1
```

朋友解压后把 `gamedock-setup/` 放进自己的 Agent Skills 目录（例如 `~/.codex/skills/gamedock-setup/`），或让 Agent 直接读取该目录。更新 Skill 时整体替换整个 `gamedock-setup/` 目录，不要只覆盖单个 `SKILL.md`；同时同步替换 `GameDock.exe` 与包内 runtime CLI（首次启动 `GameDock.exe` 解包出的 `python.exe` 和 `app\game_tasks\profile_cli.py`），并核对 `GameDock.exe` 文件版本/时间与 `profile_cli.py` 是否来自同一次分发。分发时应同时提供包含 `profiles.json` 支持的 `GameDock.exe`；工作区里的 Python 源码和 CLI 不能替代这个可执行文件。不要把本机 `run/` 数据、报告、`library.json`、`targets.local.json`、`profiles.json`、账号、截图或任何私有配置打进 Skill 包。Skill 本身不执行程序，也不授予管理员权限；真实运行和 UAC 由朋友本机用户自行确认。

## Runtime CLI helper

朋友首次启动 `GameDock.exe` 后，runtime 解包到 `%LOCALAPPDATA%\GameDock\runtime\<digest>\`。`scripts/run_profile_cli.ps1` 会查找同时包含 `python.exe` 与 `app\game_tasks\profile_cli.py` 的目录（多个时优先最近修改的目录），再以包内 `python.exe -B <profile_cli.py> @args` 调用并返回 CLI 退出码。脚本只定位并调用包内 Python，不修改文件、不启动程序或 UI、不提权；兼容 Windows PowerShell 5.1。

```powershell
$helper = "<Skill目录>\scripts\run_profile_cli.ps1"
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -Root "<run>" doctor
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -RuntimeRoot "<runtime根目录>" -Root "<run>" list
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -AppRoot "<runtime>\app\game_tasks" --help
```

`-Root` 是本 helper 的 PowerShell 参数，会转发为 `profile_cli.py` 的 `--root`；其余 CLI 参数原样透传，`profile_cli.py` 仍接受 `--root` 与 `--root=<run>`。不要同时传 `-Root` 与 `--root`。也可用环境变量 `GAMEDOCK_RUNTIME_ROOT` 覆盖默认的 `%LOCALAPPDATA%\GameDock\runtime`。若当前分发包的 runtime 中没有 `profile_cli.py`，不要改源码或要求朋友另装 Python：按 Skill 生成清单，交给用户通过 GameDock 程序库的「导入 profiles」导入；导入只写 `<run>\profiles.json`，不修改 `library.json`。
