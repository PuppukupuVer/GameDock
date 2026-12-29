# GameDock Skill 使用与分发说明

`GameDock-Skill.zip` 是面向使用者的 Skill 包，由构建流程从 `game_tasks/skills/` 打包生成。ZIP 内保持以下目录结构，共 12 个文件：根 `README.md`、`LICENSE`、`THIRD_PARTY_NOTICES.md`、`LICENSES/ok-script-LICENSE.txt` 加 `gamedock-setup` 全部 8 个文件，不要只提供 `SKILL.md` 而漏掉 `references/`、`scripts/`、`agents/`：

```text
README.md
LICENSE
THIRD_PARTY_NOTICES.md
LICENSES/ok-script-LICENSE.txt
gamedock-setup/
├── SKILL.md
├── agents/openai.yaml
├── references/{schema,verification,examples,onboarding}.md
└── scripts/
    ├── inspect_profiles.py
    └── run_profile_cli.ps1
```

解压后把 `gamedock-setup/` 放进自己的 Agent Skills 目录（例如 `~/.codex/skills/gamedock-setup/`），或让 Agent 直接读取该目录。更新 Skill 时整体替换整个 `gamedock-setup/` 目录，不要只覆盖单个 `SKILL.md`；分层发布包的 CLI 位于 `<安装目录>\app\game_tasks\profile_cli.py`，兼容单文件包首次使用 CLI 前需启动一次 `GameDock.exe` 展开 runtime。发布或共享时应同时提供包含 `profiles.json` 支持的桌面发布包；CLI 须由随包 Python 与配套的 `profile_cli.py` 运行，不能只复制源码脚本。不要把本机 `run/` 数据、报告、`library.json`、`targets.local.json`、`profiles.json`、账号、截图或任何私有配置打进 Skill 包。Skill 本身不执行程序，也不授予管理员权限；真实运行和 UAC 由使用者在本地确认。

## Runtime CLI helper

分层版将 `-RuntimeRoot` 指向 `GameDock.exe` 所在的安装根目录，其中应同时存在 `runtime\python.exe` 和 `app\game_tasks\profile_cli.py`。兼容单文件版则指向已展开的 `%LOCALAPPDATA%\GameDock\runtime\<digest>`，其中 Python 位于根目录。分层版默认以 `asInvoker` 运行，仅单文件版要求管理员权限。`-Root` 指向本机实际的运行数据目录，打包版通常为 `%LOCALAPPDATA%\GameDock\data\game_tasks\run`。先核实来源和路径，避免选错包或误写数据。

```powershell
$helper = "<Skill目录>\scripts\run_profile_cli.ps1"
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -RuntimeRoot "<安装根目录>" -Root "<本机run目录>" doctor
powershell -NoProfile -ExecutionPolicy Bypass -File $helper -RuntimeRoot "<安装根目录>" -Root "<本机run目录>" list
```

`-Root` 会转发为 `profile_cli.py` 的 `--root`，不要同时传两者。辅助脚本调用包内 Python 并返回 CLI 退出码，`install` 等写入命令须在授权后执行。若缺少配套 CLI，按 [Skill](gamedock-setup/SKILL.md) 生成清单，交由使用者通过「导入 profiles」导入。首次接入只读已有说明、输出和报告，未经授权禁止运行第三方程序，包括 `--help` 或 `--version`。
