# GameDock 2.0 架构与接入流程

本文描述 GameDock 的能力边界、首次接入方式，以及宿主程序与运行时、框架、资源和 Skill 的解耦方向。它是设计说明，不代表文中列出的未来能力已经全部实现。

## 1. 目标与边界

GameDock 的长期目标是成为一个通用的 Windows 桌面程序与脚本启动器：使用者提供目标程序启动器和外部脚本，Agent 在首次接入时帮助确认运行条件，GameDock 在后续日常执行中用固定配置完成启动、等待、验收和清理。

当前已经实现的是 `profiles.json` 驱动的生命周期：

1. 启动目标程序启动器，或只启动外部脚本。
2. 等待脚本退出、超时或用户取消。
3. 按 `exit_code`、`output`、`file`、`json`、`log`、`all`、`any` 规则验收。
4. 保存报告和日志，并按 `cleanup` 规则结束本轮启动且命中范围的进程。

当前**没有**实现的是一套通用的界面流程引擎。因此，下列行为不能只靠现有 `profiles.json` 完成：

- 自动点击启动器的“开始游戏”或“更新”按钮。
- 判断启动器是否已经启动游戏、是否弹出了更新窗口，或是否需要重启启动器。
- 识别标题页、主页、任务页和结算页。
- 在任意步骤之间选择“后台消息”或“前台真实输入”。
- 自动发现任意脚本支持哪些任务，或保证第三方脚本能够操作目标程序。

这些能力属于后续的通用流程执行器与能力计划，不应写进当前 schema 的 `profiles.json`，也不应宣称已经可用。

## 2. 三层职责

### 2.1 Agent 与 Skill：首次接入

Agent 读取 `gamedock-setup` Skill，先收集证据，再向使用者询问少量无法从文件确认的问题，最后生成：

- `profiles.json`：只写当前 schema 支持的字段，供 GameDock 直接读取。
- 可选的 `onboarding-plan.json` 草案：记录首次接入时确认的信息、未知项、证据和未来流程接管点。该文件是规划记录，当前 GameDock 不会执行它。

Agent 不能仅凭启动器路径和脚本路径推断脚本能力，也不能把“不确定”写成成功的规则。

### 2.2 配置层：确认后的声明式事实

`profiles.json` 记录已经确认的启动器、脚本、参数、工作目录、运行顺序、超时、成功规则、更新入口和清理范围。它是日常执行的输入，不依赖模型。

未来的流程计划可以描述更多界面步骤，但必须是显式版本化、可校验的声明式格式；在实现并验收之前，不应把这类字段混入 `profiles.json`。

### 2.3 GameDock runtime：确定性执行

日常执行不调用 Agent。GameDock 只读取已确认的配置，按固定逻辑启动、等待、验收、保存证据并清理。遇到不支持的步骤、缺失路径、未知页面或未确认的更新方式时，应停止并报告，不应自行猜测或扩大输入范围。

## 3. 首次接入流程

### 3.1 使用者提供什么

最少只需要提供：

- 游戏启动器的路径。没有启动器时提供可直接启动的游戏本体路径。
- 外部脚本的 `.exe` 路径。

如果已知，再提供脚本说明、参数、工作目录、预计运行顺序、成功判据、更新入口、清理范围，以及脚本是否需要管理员或前台输入。

### 3.2 Agent 先查证，再提问

Agent 按以下顺序只读检查：

1. 路径是否存在、文件类型是否为 `.exe`、发布者和版本来源。
2. 脚本 README、已保存的帮助与版本输出、配置样例、日志和已有报告。未经明确授权，禁止为探测能力而运行第三方程序，包括传入 `--help` 或 `--version`。
3. 启动器与脚本是否会自行启动对方，是否需要单独运行脚本。
4. 现有数据目录中的 `profiles.json`、报告和日志，避免重复或覆盖既有配置。

只询问影响配置且证据不足的事项，允许保留未知。分别确认脚本的启动与更新是否有 CLI 参数、是否需要 GUI 操作，游戏是直接启动还是经启动器点击开始，遇到更新谁负责重启，以及脚本在标题页、主页还是更早接管。成功证据和清理范围同样需要确认。详见 [Skill 接入流程与配置映射](../game_tasks/skills/gamedock-setup/references/onboarding.md)。

### 3.3 生成配置和可选接入记录

Agent 先生成 `profiles.json` 草案，只使用当前 schema 支持的字段，并用 `profile_cli.py validate`、`--check-files` 和 `doctor` 校验。

同时可以生成 `onboarding-plan.json` 草案，记录：

```json
{
  "schema": 1,
  "status": "draft",
  "inputs": {
    "launcher": "<本机启动器绝对路径>",
    "script": "<本机脚本绝对路径>"
  },
  "observations": [
    {"source": "使用者提供的帮助输出", "claim": "支持只运行脚本", "status": "confirmed"}
  ],
  "capabilities": {
    "launcher_start": "manual",
    "launcher_update": "unknown",
    "title_to_home": "unsupported",
    "script_takeover": "unknown",
    "input_mode": "unknown",
    "success_evidence": "unknown"
  },
  "unknowns": ["启动器是否有独立更新弹窗"],
  "questions": ["脚本是否需要前台真实输入"],
  "manual_steps": ["首次确认 UAC"],
  "flow_plan": null
}
```

证据与能力状态只使用 `confirmed`、`unknown`、`manual`、`unsupported` 或 `planned`，文档本身的 `draft` 表示草案。`flow_plan` 当前保持 `null`。

### 3.4 验证与交付

首次接入的验证分两层：

1. **配置验证**：`validate`、`validate --check-files`、`doctor`，以及用假脚本验证退出码、日志、JSON、超时和取消规则。
2. **真实运行验证**：只有使用者明确授权后才启动真实程序，并记录退出码、日志、结果文件或画面证据。

交付时必须分别列出：

- 已确认的字段与证据。
- 未验证或未知项。
- 当前 GameDock 能自动执行的步骤。
- 需要使用者手动完成或未来流程引擎才能完成的步骤。
- UAC、更新、清理和第三方脚本风险。

## 4. 日常执行与能力沉淀

首次接入由 Agent 协助确认；日常执行只依赖固定配置。流程是：

```text
使用者提供路径
  -> Agent 查证并少量提问
  -> 生成 profiles.json（可附 onboarding-plan.json）
  -> validate / doctor / 假脚本验证
  -> 使用者授权后做最小真实运行
  -> 日常由 GameDock 固定逻辑执行
```

当同一类步骤在多个脚本或目标程序中重复验证后，才把稳定步骤沉淀为 GameDock 的通用流程能力。沉淀前要保留证据、失败条件和停止条件；沉淀后仍不依赖模型，也不绕过使用者对真实运行和 UAC 的授权。

## 5. 未来通用流程执行器草案

以下只是候选动作，不是现有实现。每个动作都应有明确输入、成功条件、超时、失败处理和证据输出。

| 动作 | 作用 | 最低安全要求 |
|---|---|---|
| `launch` | 启动已确认的本机程序或脚本 | 只接受已校验路径与参数 |
| `wait_process` / `wait_window` | 等待进程或窗口出现 | 绑定 PID、窗口身份和超时 |
| `activate_window` | 激活已核验窗口 | 前台、遮挡、身份与尺寸复核 |
| `screenshot` | 采集当前画面 | 只读，保存本轮证据 |
| `ocr` / `wait_condition` | 识别页面或等待条件 | 记录来源帧与置信度，不把单帧当作成功 |
| `click` / `key` | 发送一次输入 | 每次发送前重新核验；失败不自动补点 |
| `run_script` / `wait_script` | 启动并等待外部脚本 | 使用固定路径、超时和成功规则 |
| `run_update` | 执行已确认的更新入口 | 不自动点击未知更新弹窗，不重试 UAC |
| `manual_confirm` | 请求使用者手动确认 | 明确暂停并记录人工步骤 |
| `cleanup` | 按已确认范围清理本轮进程 | 不按名称全杀，不清理用户历史数据 |

流程计划还应记录输入方式偏好（前台、后台或由能力探测决定）及实际采用的证据。`background` 或 `input` 偏好只是提示，不代表外部脚本自动获得对应能力。

## 6. 宿主、运行时与资源解耦

### 6.1 默认分层版

在仓库根目录运行 `python -B game_tasks/desktop/build.py --split`。省略模式参数也会执行分层构建。完整解压 `game_tasks/desktop/dist/GameDock-portable.zip` 后得到以下布局。

```text
GameDock/
  GameDock.exe
  update.py
  GameDock.manifest.json
  runtime/
    python.exe
  app/
    game_tasks/
      desktop/worker.py
      profile_cli.py
      skills/
  resources/
```

宿主使用 `asInvoker`，继承调用者权限，普通启动无需提权。分层版禁止使用 `--install`。宿主从 `runtime/` 加载 WebView2 组件，调用包内 Python 运行 `app/game_tasks/desktop/worker.py`。框架、网页 UI、随包 Skill 和许可证位于 `app/`，公共包保留空的 `resources/` 目录。用户数据独立保存在 `%LOCALAPPDATA%\GameDock\data\game_tasks`，清单、报告和日志等位于其 `run\` 子目录。

### 6.2 清单与校验

[构建脚本](../game_tasks/desktop/build.py) 和[宿主](../game_tasks/desktop/Program.cs) 使用以下固定约定。

| 清单字段 | 当前值或含义 |
|---|---|
| `schema` | 整数 `1` |
| `runtime`、`app`、`resources` | 分别为同名固定目录 `runtime`、`app`、`resources` |
| `entrypoint` | `app/game_tasks/desktop/worker.py` |
| `files` | `runtime/`、`app/`、`resources/` 中文件相对路径到 SHA-256 的映射，由构建脚本生成 |

宿主启动时检查布局、必需文件与哈希。校验失败会报错并停止。根目录中的 `GameDock.exe` 和 `update.py` 不在组件清单的校验范围内。清单与文件可以被一起替换，因此哈希无法认证发布者或下载来源。只使用可信来源的完整包和配套更新。

### 6.3 构建与发布

| 构建模式 | 产物与使用场景 |
|---|---|
| `--split`（默认） | 生成宿主、清单、`GameDock-runtime-win-x64.zip`、`GameDock-app.zip`、`GameDock-resources.zip`、完整便携包和独立 Skill 包。首次安装或宿主、依赖变化时使用完整便携包。 |
| `--app-only` | 复用上次分层构建的 `dist/GameDock.manifest.json`，保留其他层的哈希，仅重建 `GameDock-app.zip` 和配套清单。跳过宿主编译与依赖打包。 |
| `--skill-only` | 只生成独立的 `GameDock-Skill.zip`。已安装的 Agent Skill 需手动整体替换。随包 Skill 和便携包保持原样。 |
| `--embedded` | 在 `dist/embedded/` 生成兼容单文件版和独立 Skill 包。单文件版要求管理员权限（`requireAdministrator`），首次启动展开到 `%LOCALAPPDATA%\GameDock\runtime\<digest>\`。 |

`--app-only` 不刷新完整便携包或独立 Skill 包。宿主、更新器、运行时或资源变化时，需运行 `--split` 并分发完整便携包。

更新器固定查询 GitHub 仓库 `PuppukupuVer/GameDock` 的最新稳定 Release。要支持框架更新，同一 Release 必须提供配套的 `GameDock.manifest.json` 和 `GameDock-app.zip`，且 GitHub API 须为两项附件分别返回 `sha256:` 开头的 `digest`。只有本机 `runtime/`、`resources/` 与发布清单一致时才能准备更新。发布包未签名，摘要校验不能替代签名。更新器不保证目标版本比本机版本新。

### 6.4 桌面更新与版本切换

首次使用桌面更新入口需完整解压带新版宿主和更新器的分层包 `GameDock-portable.zip`。旧宿主无法通过替换 `app/` 获得该能力。桌面版须使用自己启动的本地服务。若已独立启动网页服务，请等任务结束，退出桌面版和该服务，再打开分层版。

框架更新仅使用桌面 WebView2 的 `dock-update` 消息，不提供网页 HTTP 更新接口。界面启动时只查询本地能力与状态（`status`）。浏览器、兼容单文件版和不支持此功能的宿主隐藏入口。操作请求只包含消息类型和动作名，版本和路径由宿主返回，页面仅作文本展示。

1. 「检查更新」（`check`）由使用者触发，查询最新稳定 Release。任务运行或更新进行中时，界面禁用更新按钮。
2. 「一键更新」（`prepare`）经原生对话框确认后，复用检查时取得的附件地址和摘要，在安装目录旁准备新版。旧目录保留，已有快捷方式不会迁移。
3. 核对目标版本和目录，由使用者手动备份共用数据，点「重启切换」（`restart`）并在原生对话框确认。切换前会再次校验准备好的目录并检查任务是否空闲。更新器不备份、也不回滚共用数据。切换后请自行将快捷方式改指新版。若需回退，按下节的手动流程操作。

每次发布稳定版时，应核对 GitHub API 为 `GameDock.manifest.json` 与 `GameDock-app.zip` 返回正确的 `sha256:` 摘要，并在隔离旧版基线上验证从真实附件下载、准备、重启切换到新版，以及重启失败时保留旧目录、不启动未切换版本。发布包未签名，更新器不保证目标版本号递增。

### 6.5 命令行更新与手动回退

在分层便携包根目录打开 PowerShell，先运行 `check`，确认来源、版本和兼容性后再运行 `prepare`。

```powershell
.\runtime\python.exe -B .\update.py check
.\runtime\python.exe -B .\update.py prepare
```

两条命令都会校验本机文件并重新查询最新稳定版。`check` 下载清单做比较，不下载应用包。若分层文件相同，更新器会提示无需更新。宿主和更新器本身的变化不在比较范围内。

1. 有兼容的框架更新时，`prepare` 下载并校验应用包，复制本机宿主、更新器、运行时与资源，在当前安装目录旁生成新版目录。请核对输出的版本和路径。旧目录和正在运行的服务保持原样。
2. 等任务结束，退出旧版和网页服务，另行备份新旧版本共用的 `%LOCALAPPDATA%\GameDock\data\game_tasks`，再手动启动新版目录中的 `GameDock.exe`。
3. 若需回退，先退出新版及其服务，按需从备份恢复共用数据，再启动旧版。切换目录不会回退数据。

更新器不支持无人值守更新或自动回退，不修改外部脚本和独立安装的 Skill。`profiles.json` 里的 `update` 只用于已确认的外部更新入口。

## 7. 隐私与发布边界

公共仓库、公共安装包和 Skill 包不得包含：具体游戏适配或任务、游戏素材、第三方助手安装包、账号、密钥、本机用户路径、报告、日志、截图、模型缓存或用户数据。发布前应扫描源码、文档、构建产物和 ZIP 清单；用户提供的路径只写入本机数据目录，不写入仓库。

真实运行、UAC、更新弹窗、前台输入和进程清理都必须由使用者明确授权；文档和 Skill 只能描述边界，不能替代授权。
