# GameDock 通用任务控制器

GameDock 提供 Windows 桌面启动器、本机网页控制台和[命令行](main.py)。默认不内置任何具体游戏适配或任务；`tasks` 不注册内置任务，目标程序通过 `profiles.json`、桌面版「添加本机 EXE」或源码中的通用 `Task` 接口接入。

## 桌面启动器

双击解压目录中的 **GameDock.exe** 打开程序库。窗口可缩放和最大化，重开会恢复位置，再次双击会唤回原窗口。程序使用系统 WebView2。分层发布包从同目录的 `runtime/` 与 `app/` 加载独立的 Python 环境和前端资源，兼容单文件包使用内嵌 payload。启动时不会自动运行目标程序。

| 操作 | 入口 |
|---|---|
| 打开程序 | 卡片的「启动」或对应启动选项。启动选项由 `library.json` 或 `profiles.json` 生成 |
| 仅启动程序 | 在「启动选项」中选择只包含启动器的 `clean` 选项；不会执行外部脚本 |
| 运行外部脚本 | 使用 `profiles.json` 中的 `both-<script>` 或 `script-<script>` 选项；真实运行前需要确认 |
| 手动清理相关进程 | 卡片的「清理进程」或确认框中的「结束相关进程」。无本轮基线，会结束当前所有命中规则的关联进程及其子进程，包括本轮前已打开的程序 |
| 手动打卡 | 点击「标记完成」，完成后可再次点击撤销。切换「未完成」只看剩余项 |
| 查看记录 | 程序库卡片查看打卡状态；「运行记录」展示 GameDock 的执行报告 |
| 添加程序 | 桌面版「添加本机 EXE」选择程序并确认名称。自选程序支持启动和打卡，移出程序库会保留原文件和打卡历史 |
| 导入程序与脚本清单 | 桌面版「导入 profiles」选择 `profiles.json`；网页版可在页面中导入。导入只写 `<run>\profiles.json`，不修改 `library.json`；同 ID 默认冲突报错，确认覆盖时勾选「覆盖同编号的已有配置」。单个 profile 可由 `profile_cli.py export` 导出，导出的是 profile 对象而非整包清单 |
| 停止任务 | 单项任务可从控制台任务卡片停止；停止当前任务并清理本轮进程。任务进行中关闭 GameDock 会最小化 |

手动打卡按本机时间 **04:00** 分日。GameDock 报告、手动打卡与 `profiles.json` 脚本结果分别记录；成功判定只认清单中 `success` 规则的实际证据，不把「已发送启动指令」或「进程已启动」当作完成。

桌面版和网页版共用本机 `127.0.0.1:18765`。如果先打开网页服务，桌面版会复用它。桌面版自行启动的服务随窗口空闲退出，网页模式单独启动的服务继续保留。若提示端口被占用，请在旧控制台右上角退出服务后重新打开。

### 管理员权限与进程清理

默认分层版以 `asInvoker` 运行，继承调用者权限，普通启动无需提权。只有 `--embedded` 兼容单文件版要求管理员权限（`requireAdministrator`）。目标程序或脚本可能另行请求 UAC，进程清理受当前权限限制。

GameDock 不提供任意命令执行、任意坐标或任意目标路径入口。清理范围由 `profiles.json` 的 `cleanup`、`library.json` 中自选程序的启动器，或源码中的通用清理规则决定；默认只结束本轮新出现且命中规则的进程，并保护 GameDock 自身及其祖先进程。不要用 `taskkill` 按进程名全杀。

### 文件位置与升级

- 从可信来源取得并完整解压 `GameDock-portable.zip`，保留 `GameDock.exe`、`update.py`、`GameDock.manifest.json`、`runtime/`、`app/` 与空的 `resources/`。兼容单文件包首次启动会将内置运行文件展开到 `%LOCALAPPDATA%\GameDock\runtime\<digest>\`。两种形态都依赖本机已安装的 .NET Framework 和 WebView2 运行时。
- 打包版使用 `%LOCALAPPDATA%\GameDock\data\game_tasks` 保存本机数据，`targets.local.json` 位于该目录，运行记录与 `checklist.json`、`library.json`、`profiles.json` 保存在其 `run` 子目录。源码 `panel.py`/`main.py` 默认使用源码 `run`，可由 `GAMEDOCK_RUN_DIR` 覆盖；`main.py` 的本机目标目录可由 `GAMEDOCK_DATA_DIR` 覆盖。`profile_cli.py` 未指定 `--root` 时依次使用 `GAMEDOCK_RUN_DIR`、已存在的打包版数据目录或 CLI 自身旁的 `run`。构建不会把这些文件、账号、报告或截图装入 EXE。同机各版本默认共用数据，换机时需单独迁移。
- 程序库和控制台使用同一套本地静态资源，不加载远程页面或远程脚本。

### 更新 GameDock 框架

首次使用请完整解压带新版宿主和更新器的分层包 `GameDock-portable.zip`，只替换 `app/` 无法升级宿主。桌面版须使用自己启动的本地服务。若正在复用独立网页服务，请等任务结束，退出桌面版和该服务后重新打开 `GameDock.exe`。浏览器和兼容单文件版不提供框架更新按钮。

在窗口顶部 **GameDock 框架** 栏点「检查更新」。有兼容更新时，核对来源和版本，点「一键更新」并在原生对话框确认。准备完成后，核对新目录，等任务结束并备份共用数据，再点「重启切换」并确认。任务列表中的「仅更新」仍用于外部脚本。

也可在分层便携包根目录打开 PowerShell，先运行第一条命令，确认来源、版本和兼容性后再运行第二条。

```powershell
.\runtime\python.exe -B .\update.py check
.\runtime\python.exe -B .\update.py prepare
```

更新器只查询 GitHub 上 `PuppukupuVer/GameDock` 的最新稳定版。该 Release 须同时提供 `GameDock.manifest.json` 与 `GameDock-app.zip`，两项都须有 GitHub API 返回的 SHA-256 摘要。若 `runtime/` 或 `resources/` 与清单不一致，请改用完整便携包。发布包未签名，也没有防降级保证。

两种方式都在安装目录旁生成新目录，保留旧版，旧快捷方式需自行改指新版。命令行 `prepare` 完成后，请等任务结束，退出旧版及独立启动的网页服务，由使用者手动备份共用数据目录，再手动启动新目录中的 `GameDock.exe`。更新器不备份或回滚数据。如需回退，先退出新版及其服务，按需从备份恢复数据，再打开旧目录中的 `GameDock.exe`。

更新器不支持无人值守升级或自动回退，也不会修改外部脚本和独立安装的 Skill。在线更新需要网络能访问 GitHub API 与 Release 附件域名；若网络受限或 `runtime/` 有变化，请改用完整便携包手动替换。

### 从源码构建桌面版

修改源码后先关闭正在运行的启动器和网页服务，在源码检出目录执行下列命令。首次构建从 Python、PyPI 与 NuGet 下载固定版本的依赖并校验摘要，后续可复用 `desktop/.build` 缓存。编译使用系统 .NET Framework 64 位编译器。

```powershell
python -B -m unittest discover -s game_tasks/tests
python -B game_tasks/desktop/build.py --split
python -B game_tasks/desktop/smoke.py
```

`--split` 是默认模式，禁止搭配 `--install`。构建输出位于 `game_tasks/desktop/dist/`。`smoke.py` 使用临时端口和临时程序库，不启动目标程序。构建模式和文件布局见[架构说明](../docs/architecture.md)。

- `--app-only` 复用上次 `--split` 的清单，仅重建 `GameDock-app.zip` 与匹配的 `GameDock.manifest.json`。完整便携包需另跑 `--split` 重建。
- `--skill-only` 只更新独立 `GameDock-Skill.zip`，不会改动 `app/` 内的 Skill。`--embedded` 在 `dist/embedded/` 生成兼容单文件版，须另跑 `python -B game_tasks/desktop/smoke.py --embedded` 验证。

## 使用 GameDock 网页

双击 [启动控制台.cmd](启动控制台.cmd) 打开 [本机控制台](http://127.0.0.1:18765/)。后台使用 [panel.py](panel.py)，只监听回环地址；页面右上角退出服务。控制台可保存窗口/ADB 目标、导入 `profiles.json`、检查画面、预检、执行任务、手动打卡与清理相关进程。所有真实运行都需要显式确认。

## 从源码目录开始

需要 Python 3.10+ 和 Pillow。Windows 控制使用系统自带的 Win32 接口，安卓控制需要可用的 adb。以下命令在源码目录 `game_tasks/` 内执行；从仓库根目录开始时可先切换到该目录：

```powershell
Set-Location .\game_tasks
python -m pip install -r requirements.txt
python main.py --help
python main.py list
python -m unittest discover -s tests -v
```

`python -m pip install -r requirements.txt` 用于安装或更新 Pillow 依赖。以上测试使用模拟窗口和模拟设备，不会发送真实输入。后续命令行示例同样以 `game_tasks/` 为当前目录。

`main.py run <name>` 默认只预检；在命令末尾加 `--execute` 才会正式运行并发送输入。默认没有注册任何内置任务，请通过 `profiles.json` 或源码中的通用任务接口添加任务。

## 普通 Windows 窗口和安卓 ADB 的目标配置

在「设备」页添加 Windows 窗口或 Android 设备。配置写入 `targets.local.json` 并与命令行共用。自定义 adb 路径需要在此文件中填写。在「设备」页点击「检查画面」，或在「任务」页选中「设备检查」后点击对应目标，会保存一张静态截图，可在对应运行记录的详情中查看。

```powershell
python main.py windows                  # 显示可见窗口的 PID 和完整标题
python main.py windows --filter 示例    # 按标题片段筛选
python main.py devices                  # 执行 adb devices -l
```

首次配置时，把 [targets.example.json](targets.example.json) 复制为 `targets.local.json`。每个顶层键代表一个目标，可以按程序、设备或实例命名。只填写用到的目标即可。

```powershell
if (-not (Test-Path -LiteralPath .\targets.local.json)) {
    Copy-Item -LiteralPath .\targets.example.json -Destination .\targets.local.json
}
```

| 平台 | 必填 | 可选 |
|---|---|---|
| `windows` | `title` 必须与完整窗口标题一致 | 多个同名窗口可用数字 `pid` 限定，重启后 PID 可能变化。`input` 选择 `front`（默认，真实鼠标键盘并受前台保护）或 `postmessage`（后台窗口消息，不移动鼠标、不要求前台） |
| `adb` | `serial` 必须是已连接设备的序列号 | `adb` 是可执行文件名或路径。`package` 可限定前台应用，配置后无法识别包名时会停止 |
| 两端通用 | `type` 选择以上平台 | `size` 为 `[宽, 高]`，单位为物理像素。省略时锁定本次运行的首帧尺寸 |

示例中的窗口标题、设备序列号和包名需要替换。若暂时不检查包名，可移除 `package` 字段。设备需提前配对、授权并连接。程序不会自动选择第一台设备，也不会自动打开任何程序。

### 输入方式与目标级覆盖

`input` 支持 `front` 或 `postmessage`，也可在 `targets.local.json` 的 `game_input` 对象中按目标键保存偏好。`front` 在发送真实鼠标键盘前核验窗口身份、前台、遮挡和坐标；`postmessage` 通过窗口消息队列发送输入，不调用 `SetCursorPos`、`SendInput` 或 `SetForegroundWindow`，窗口失焦时仍可尝试操作，但仍要求窗口可见、未最小化且身份与位置未变化。

```json
{
  "game_input": {
    "desktop": "postmessage"
  }
}
```

`PostMessageW` 返回成功只表示消息已进入目标窗口队列，不等于目标程序已响应，必须以实际画面变化验收；必要时将 `input` 改回 `front`。状态变化时 GameDock 还可能向目标投递 `WM_ACTIVATE`，不主动调用 `SetForegroundWindow`，但个别程序收到激活消息后可能自行切前台。外部脚本自行处理的界面不受 GameDock 的 `input` 设置影响；profile 任务中的该偏好只保存在任务上下文，`run_script` 不会把它传给外部脚本。

## 检查目标

```powershell
python main.py check desktop --delay 3   # 在 3 秒内手动切换到目标窗口
python main.py check desktop --focus     # 尝试激活目标窗口一次
python main.py check android             # 抓取一帧检查尺寸
python main.py check android --save      # 将检查帧保存为 screen.png
```

`check` 不点击、不按键，默认只在内存里读取画面。`--config 其他文件.json` 可指定另一份目标配置。`--delay` 的等待时间计入超时。

- Windows 截图读取窗口客户区，坐标原点在内容区域左上角，不含标题栏。默认通过 PrintWindow 后台抓图，窗口被遮挡或没有焦点时仍可读取，但必须可见且未最小化；独占全屏、DRM 或部分 DirectX 窗口可能返回黑帧并明确报错，不会用桌面截图冒充成功。
- 安卓使用 `adb -s <serial> exec-out screencap -p` 截图和 `shell input` 操作。点击、滑动前会重新检查尺寸。设备旋转、窗口缩放或坐标越界时停止，避免使用失效坐标。
- Windows 前台任务互斥，后台助手使用单独的后台锁，安卓按设备序列号互斥。运行时请避免多个工具同时控制同一个窗口或设备。

## 增加通用任务

每个任务在 [tasks/](tasks/) 新建一个模块，再到 [tasks/__init__.py](tasks/__init__.py) 显式注册。模块导入时只定义函数和常量，所有操作都放在任务函数里。

下面是只读的接入示例，未注册进默认任务表。假设文件名为 `tasks/sample.py`。

```python
from runtime import Context


def run(ctx: Context) -> str:
    frame = ctx.initial_frame
    ctx.log(f"首帧尺寸 {frame.size}")
    ctx.save(frame, "sample")
    return "已取得目标画面"
```

然后在 `tasks/__init__.py` 的 `TASKS` 定义后追加以下两行。将 `desktop` 换成 `android` 即可用另一端测试这段只读示例。

```python
from . import sample

TASKS["sample"] = Task("desktop", action=sample.run, timeout=30)
```

```powershell
python main.py list
python main.py run sample                  # 仅校验配置，不连接设备、不运行任务
python main.py run sample --execute --delay 3
```

任务完成时返回非空的结果说明。实际任务应通过画面或本轮日志确认成功后再返回。遇到无法继续的状态可抛出 `ControlError`，运行器会记录原因。

### 任务接口

| 调用 | 含义 |
|---|---|
| `ctx.initial_frame` / `ctx.device.screenshot()` | 检查时的首帧 / 重新获取的 RGB 图像，类型为 `PIL.Image.Image` |
| `ctx.device.tap(x, y)` | 单击或触摸，坐标为整数像素 |
| `ctx.device.swipe(x1, y1, x2, y2, duration_ms=400)` | 鼠标拖动或安卓滑动 |
| `ctx.device.key("back")` | Windows 映射到 Esc，安卓映射到返回键。另支持 `enter`、`space` 和 `up/down/left/right` |
| `ctx.wait_for("目标画面", match, timeout=15, interval=0.5)` | 将每帧传给 `match(image)` 判断，返回首次匹配的图像 |
| `ctx.sleep(seconds)` | 在剩余时间内等待 |
| `ctx.log(message)` / `ctx.save(image, "step")` | 追加日志 / 写入本轮的 `step.png` |

## 停止与排查

在运行终端按 **Ctrl+C** 停止。已发送的设备指令可能继续完成。任务默认预算 300 秒，`check` 为 45 秒。控制器操作、ADB 子进程和等待都会检查剩余时间。自定义任务里的阻塞调用需要自行设置超时，运行器无法强制打断任意 Python 代码。

运行记录保存在 `game_tasks/run/<日期时间-随机后缀>/` 下。`run.log` 是操作记录，`report.json` 包含目标、起止时间、耗时、尺寸、状态和原因。`targets.local.json` 和 `run/` 由本目录的 Git 忽略规则保护，默认不自动清理。锁文件可以保留，进程退出时系统会释放锁。

| 退出码 | 含义 |
|---|---|
| 0 | 命令执行成功，任务运行报告标记为 `done` |
| 1 | 本轮失败，见报告中的 `reason` |
| 2 | 命令行、配置读取或目标发现错误 |
| 124 | 超时 |
| 130 | 用户中断 |
