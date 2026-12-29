# profiles.json schema 1

本文件描述 GameDock 的 `profiles.py` 实现的 schema 1 清单格式。清单是用户数据，不是源码；安装只改 `run\profiles.json`，不修改 `library.json`、报告或目标程序文件。

## 顶层与存储

```json
{"schema": 1, "profiles": []}
```

- `schema` 必须是整数 `1`，不接受字符串或布尔值。
- `profiles` 必须是数组，最多 64 个 profile。
- `profiles.json` 最大 512 KiB，UTF-8（可带 BOM）。未知字段会被拒绝。
- 数据目录是 GameDock 的 `run`：打包版默认 `%LOCALAPPDATA%\GameDock\data\game_tasks\run`。直接调用 CLI 时顶层 `--root <run>` 必须位于子命令之前，例如 `python profile_cli.py --root "<run>" list`；`list --root "<run>"` 无效。未给 `--root` 时先看 `GAMEDOCK_RUN_DIR`，再在 `%LOCALAPPDATA%\GameDock\data\game_tasks` 存在时用其 `run`，否则用 CLI 自身旁边的 `run`。PowerShell helper 的 `-Root` 会自动把 `--root` 放到子命令之前。
- `install` 按 profile id 合并进现有清单，新 ID 追加，同 ID 默认报错；只有 `--replace` 才替换同 ID。写入使用 `profiles.tmp` 原子替换。
- CLI 不会自动生成 `.bak`。需要保留原清单时，由使用者在安装前把现有 `profiles.json` 复制到安全位置。
- `profile_cli.py export <profile_id> <outfile>` 导出单个 profile 对象（不是 `{"schema":1,"profiles":[...]}` 包装）；不能直接把该文件当作整包清单 `install`。已有输出文件须加 `--force` 才能覆盖。需要整包备份/迁移时，由使用者复制 `profiles.json` 或把对象包装成 `{"schema":1,"profiles":[<profile 对象>]}`，不能只写 `profiles` 数组。程序库界面提供「导入 profiles」入口，不提供整包清单的导出或编辑入口；导入同样只写 `<run>\profiles.json`，不修改 `library.json`。

## Profile

| 字段 | 必填 | 说明 |
|---|---|---|
| `id` | 否 | 必须形如 `user-<16位小写十六进制>`，且必须等于启动器路径规范化后的 `user-` + SHA-256 前 16 位（与 `library.py` 的 `game_id` 一致，`os.path.normcase(str(path))`）。省略时自动生成。 |
| `title` | 是 | 1–36 个可见字符，所有 profile 不能重名。 |
| `description` | 否 | 0–200 个可见字符；省略时由 `profiles.py` 使用默认描述 `本机游戏`，属于通用占位文案。 |
| `game` | 是 | 目标程序启动配置对象，字段如下。 |
| `scripts` | 否 | 脚本数组，默认 `[]`，最多 16 项；同 profile 内 `id` 与 `title` 都不能重复。 |

`game` 对象：

| 字段 | 必填 | 说明 |
|---|---|---|
| `launcher` | 是 | 本机绝对 `.exe` 路径，非 UNC、不能含 `..`。 |
| `args` | 否 | 字符串数组，默认 `[]`；最多 32 项，每项 ≤1024 字符且不含 NUL。 |
| `working_dir` | 否 | 本机绝对目录；省略时启动器以自身所在目录运行。启动器调用和预检使用该 `cwd`，校验/路径检查也会验证该目录。 |

Profile 的启动选项由 `game.launcher` 和每个脚本生成：

- `clean`：只启动目标程序。
- `both-<script.id>`：仅当该脚本 `run_with_game=true`，先请求启动目标程序再启动脚本。
- `script-<script.id>`：仅当该脚本 `standalone=true`，只启动脚本。

“仅启动/已发送启动指令”不等于脚本完成，也不等于目标程序内的任务完成。

## Script

| 字段 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `id` | 是 | — | 匹配 `[a-z0-9][a-z0-9_-]{0,15}`。 |
| `title` | 是 | — | 1–36 个可见字符，同 profile 内唯一。 |
| `exe` | 是 | — | 本机绝对 `.exe`，非 UNC、不能含 `..`。 |
| `args` | 否 | `[]` | 同上，最多 32 项、每项 ≤1024 字符。 |
| `working_dir` | 否 | `exe` 所在目录 | 本机绝对目录，作为脚本 `cwd`。 |
| `timeout` | 否 | `1800` | 有限数字，1–86400 秒；仅允许整数/浮点数，不接受布尔值。超时会结束该脚本进程树并记为超时失败。 |
| `run_with_game` | 否 | `true` | 任务运行前是否请求启动 `game.launcher`。 |
| `standalone` | 否 | `true` | 是否生成“仅运行脚本”启动选项。 |
| `background` | 否 | `false` | 传给任务层的后台标记；是否真的不抢前台仍取决于脚本和 GameDock 能力，不应假定。 |
| `pre_delay` | 否 | `0` | 0–60 秒；启动目标程序后、运行脚本前的等待。 |
| `success` | 否 | `[{"type":"exit_code","codes":[0]}]` | 非空规则数组。全部顶层规则通过才算成功。 |
| `update` | 否 | 无 | 独立更新入口对象，见下。 |
| `cleanup` | 否 | 仅本轮启动器/脚本 exe/更新 exe | 进程清理范围，见下。 |

`update` 对象：`exe` 必填（本机绝对 `.exe`），`args` 默认 `[]`，`working_dir` 默认更新 exe 所在目录，`timeout` 默认 `600`（1–86400 秒），`success_codes` 默认 `[0]`（最多 32 个整数，非空）。更新程序输出写入报告目录的 `update-output.log`，以退出码判定成功，不接受复杂规则。`update` 是独立入口，不会在运行主脚本前自动执行；`run_script` 预检同时检查更新 exe 与显式配置的 `update.working_dir` 存在，缺失时失败。

任务运行把脚本 stdout 与 stderr 合并写入报告目录的 `script-output.log`。`output` 规则只读取该日志末尾最近 1 MiB 的 UTF-8（解码失败用替换字符）；不是直接读取控制台颜色或终端状态。

## 隔离执行与框架更新的区别

`profile_cli.py --root "<隔离run>" run <task_id>`、`preflight <task_id>`、`update <task_id>` 分别运行主脚本、只读预检和外部脚本的独立更新入口。它们只执行任务引擎，不做界面任务结束后的自动清理；取消须在桌面/网页任务卡片点「停止」。默认数据目录须经使用者确认后加 `--allow-default-root`，隔离验证优先显式指定 `--root`。

`scripts[].update` 是外部脚本自己的更新入口。GameDock 框架更新使用 `update.py check/prepare` 和桌面「重启切换」，两者不能混用。

## 规则

`success` 是规则数组，顶层所有规则为 AND。每个规则对象都必须有 `type`。未知类型、未知字段、空规则都会使清单无效。支持类型只有以下 7 种：

### `exit_code`

| 字段 | 默认 | 说明 |
|---|---|---|
| `codes` | `[0]` | 非空整数数组，最多 32 项；进程退出码在数组内则通过。 |

### `output`

读取本次脚本合并后的 stdout/stderr 日志末尾（最多 1 MiB）。

| 字段 | 默认 | 说明 |
|---|---|---|
| `contains` | 无 | 非空字符串；出现即通过该子条件。 |
| `regex` | 无 | 合法 Python 正则；用 `re.search` 匹配。 |

`contains` 和 `regex` 至少给一个；同时给出时两者都要通过。

### `file`

读取文本结果文件。

| 字段 | 默认 | 说明 |
|---|---|---|
| `path` | 必填 | 非空路径；可以是本机绝对路径，或相对脚本工作目录。不能是 UNC、不能含 `..`，必须指向文件。 |
| `exists` | `true` | 布尔值。`true` 要求文件存在且满足内容判据；`false` 要求文件不存在，文件不存在时通过，文件存在时失败。 |
| `since_start` | `false` | 为 `true` 时默认从启动脚本时已存在文件的原长度之后读取新增字节；若启动前文件不存在，或运行中检测到文件替换、截断、inode/dev/birthtime 改变、当前大小小于基线大小，或基线内容签名（前后各 `min(size, 256 KiB)` 的 SHA-256）不一致，则从偏移 0 重新读取。签名仅覆盖首尾各至多 256 KiB；超过 512 KiB 的文件若只改写中间区域且大小、身份和首尾内容不变，可能不会被检测为 changed，也不会从头重读。 |
| `contains` | 无 | 非空字符串。 |
| `regex` | 无 | 合法 Python 正则，`re.search`。 |

`exists` 默认 `true` 时，`contains` 与 `regex` 至少给一个，否则清单校验直接以 `ValueError` 拒绝；`exists=false` 可不带内容判据。文件读取上限是当前文件大小减去基线偏移，没有额外 1 MiB 截断。

### `json`

解析 UTF-8（可带 BOM）JSON 文件并检查 JSON Pointer。

| 字段 | 默认 | 说明 |
|---|---|---|
| `path` | 必填 | 同 `file.path`，必须是文件，相对基准为脚本工作目录。 |
| `pointer` | 必填 | RFC 6901 JSON Pointer；空字符串表示整个文档；以 `/` 开头，`~1` 表示 `/`、`~0` 表示 `~`，数组下标用非负整数。 |
| `exists` | `true` | 文件不存在始终失败；JSON 解析失败始终失败。文件可解析但指针路径不存在时，`exists=false` 通过；指针存在时 `exists=false` 失败；`exists=true` 按原逻辑要求存在且满足其他条件。 |
| `equals` | 无 | 与指针值深度相等才通过；JSON 布尔值与数字不互换（`true` 不等于 `1`）。 |
| `in` | 无 | 非空数组，指针值等于其中任一项才通过；空数组会在校验时被拒绝。 |
| `regex` | 无 | 对字符串值直接匹配；非字符串值按 Python `json.dumps(ensure_ascii=False, sort_keys=True, separators=(",", ":"))` 的文本匹配（因此 `/code` 为数字 `7` 时应写 `7`，`true` 应写 `true`）。`equals`/`in` 的嵌套 JSON 值校验深度上限为 100。 |

`exists=true` 且指针存在时，`equals`、`in`、`regex` 至少给一个，否则只是结构存在检查。JSON 解析失败会判规则失败。`json` 没有 `since_start`。

### `log`

读取一个或多个匹配日志的新增内容。

| 字段 | 默认 | 说明 |
|---|---|---|
| `path` | 必填 | 相对脚本工作目录或本机绝对路径；支持 `*`、`?`、`[]` 的 glob，不允许 `..`、UNC。 |
| `since_start` | `true` | 为 `true` 时对启动时已匹配的每个日志记录基线大小、可用时的 inode/dev/birthtime 及前后各 `min(size, 256 KiB)` 的 SHA-256 内容签名，默认只读之后新增的字节；启动后新建、被替换/截断后重新增长，或基线身份/大小/签名不一致时从头读。签名仅覆盖首尾各至多 256 KiB；超过 512 KiB 的文件若只改写中间区域且大小、身份和首尾内容不变，可能不会被检测为 changed，也不会从头重读。为 `false` 读全部匹配内容。 |
| `contains` | 无 | 非空字符串；在拼接的日志文本中出现。 |
| `regex` | 无 | 合法 Python 正则，`re.search`。 |

`contains` 与 `regex` 至少给一个；同时给出时两者都要通过。每个匹配日志只读末尾最多 4 MiB；多个文件用换行拼接。找不到任何匹配文件则失败。相对 glob 解析后必须仍在脚本工作目录内；绝对 glob 不受此工作目录限制。

### `all` / `any`

| 字段 | 必填 | 说明 |
|---|---|---|
| `rules` | 是 | 非空子规则数组；`all` 为全部通过，`any` 为至少一个通过。 |

顶层 `success` 数组是隐式 AND；`all`/`any` 可以任意嵌套，但从顶层规则起算的嵌套深度最大为 4（超过 4 层会校验失败）。每个规则递归返回 `{"type","ok","detail"}`；`all`/`any` 还包含 `results` 子结果数组。

## cleanup 与进程边界

`cleanup` 对象字段都可省略，默认 `{"roots":[],"files":[],"patterns":[]}`：

| 字段 | 说明 |
|---|---|
| `roots` | 最多 32 个本机绝对目录；匹配该目录及其子目录内的进程 exe。 |
| `files` | 最多 32 个本机绝对 `.exe` 路径；精确匹配这些进程。 |
| `patterns` | 最多 32 个 `{"dir": 本机绝对目录, "glob": 文件名模式}`；`glob` 为 1–64 字符，不含 `/`、`\` 或 NUL；只匹配该目录直接子项的文件名，不递归，不区分大小写，整名匹配（`fnmatch` 语义，如 `*.exe`）。 |

清理的是**进程**，不是删除磁盘文件。默认清理启动器、脚本 exe、`script.update.exe`（若配置）及本轮启动的相关子进程；`roots` 会扩大匹配范围。自动清理只在任务结束后结束本轮新出现（相对启动前快照）且路径命中规则的进程，并保护 GameDock 自身及祖先进程。手动清理“结束相关进程”在无任务运行时按规则匹配当前进程。不要用 `taskkill` 按进程名全杀。

危险目录拒绝：清理目录不能是盘符根目录（如 `C:\`）；不能是 `C:\Windows`、`C:\Program Files`、`C:\Program Files (x86)`、`C:\Users`、当前用户目录（`USERPROFILE`/`Path.home()`），以及环境变量 `SystemRoot`、`windir`、`ProgramFiles`、`ProgramFiles(x86)`、`USERPROFILE` 指向的根目录。所有路径都拒绝 UNC 和 `..`；清理目录必须是已存在的本机绝对目录。

## 任务 ID 与路径校验

- Profile ID：`user-` + 16 位小写十六进制，基于启动器路径规范化（`os.path.normcase(str(path))`）后的 SHA-256 前 16 位；显式给出时必须匹配。所有 profile ID 不能重复。
- 脚本任务 ID：`p-<profile id 去掉 "user-" 后的前 8 位>-<script.id>`，例如 `p-1a2b3c4d-daily`；所有任务 ID 全局不能冲突，同一 profile 内脚本 `id` 唯一可避免本 profile 的冲突。
- `title` 与 `script.title` 均需 1–36 个可见字符；profile 标题全局唯一，脚本标题同 profile 内唯一。
- `validate`/`install --check-files`/`doctor` 检查：launcher、脚本 exe、脚本 working_dir、update exe 与 update working_dir、cleanup roots、cleanup patterns 的 dir。`files` 中不存在的额外 exe 不会在 `doctor` 的缺失列表里报出；仍建议确认其真实存在。
- 路径解析后若为错误类型（文件当目录、目录当 exe）也视为缺失。
