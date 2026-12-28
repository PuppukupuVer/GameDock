# 第三方组件与许可证声明

GameDock 根项目按 GNU Affero General Public License v3.0（AGPL-3.0）许可，完整许可证原文见根目录 [LICENSE](LICENSE)。第三方依赖保留其各自许可证，不因本项目的根许可而改变。

## 运行时与构建依赖

- **Pillow**：版本 12.3.0，许可证为 MIT-CMU。上游源码：<https://github.com/python-pillow/Pillow>。
- **WebView2 SDK**：版本 1.0.4402.50，许可证为 BSD-3-Clause。上游项目：<https://developer.microsoft.com/microsoft-edge/webview2/>。
- **CPython**：版本 3.14.6，许可证为 PSF-2.0。上游源码：<https://github.com/python/cpython>。

## 许可证文本位置

构建出的 Windows runtime 中，随附第三方 Python 发行包的完整许可证文本保存在 `Lib/site-packages/<发行包>.dist-info/`（部分包位于其 `licenses/` 子目录）中，WebView2 SDK 的许可证位于 `WebView2-LICENSE.txt`，均未删除或修改。源码仓库的 [LICENSES/](LICENSES/) 保存 ok-script 的许可证原文，供源码分发时查阅；具体权利义务以各项目随附的许可证原文为准。

## 参考项目

`ok-script` 是参考项目，当前不将其代码作为本项目自有代码再许可。

- **ok-script**：许可证为 Apache-2.0，并附加 Commons Clause License Condition v1.0 与 additional terms。上游源码：<https://github.com/ok-oldking/ok-script>；许可证原文见 [LICENSES/ok-script-LICENSE.txt](LICENSES/ok-script-LICENSE.txt)。该许可尤其包含不得销售（Sell）的 Commons Clause 限制，以及在使用、引用或衍生项目中合理显著标注 ok-script 并链接到其网站或 GitHub 仓库等附加条款；如未来确认复制或改编了其代码，需要按 Apache-2.0 + Commons Clause + additional terms 处理。

当前审计仅确认 `game_tasks/controllers/win32.py` 中 `key_lparam` 的注释涉及 ok-script / Windows 键盘消息格式，并保留该归属线索；这属于注释/格式参考，不构成对是否复制或改编代码的法律定性。若未来确认复制或改编了 ok-script 的代码，应按其完整许可证处理。

以上说明用于记录项目许可证与第三方组件信息，不构成对具体分发或使用场景的绝对法律保证。发布者应自行复核，必要时咨询专业律师。
