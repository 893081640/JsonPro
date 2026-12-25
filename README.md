<p align="center">
  <b>简体中文</b> · <a href="README.en.md">English</a>
</p>

<p align="center">
  <img src="docs/icon.png" width="112" alt="JsonPro">
</p>

<h1 align="center">JsonPro</h1>

<p align="center">
  Windows 上的 JSON 工具箱：<b>格式化 · 修复 · JSONPath 查询 · 结构对比 · 格式互转 · 数据加工 · 命令行</b><br>
  Fluent 设计界面，全程离线，不联网、不上传任何数据。
</p>

<p align="center">
  <img alt="platform" src="https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D4">
  <img alt="python" src="https://img.shields.io/badge/python-3.9%2B-3776AB">
  <img alt="license" src="https://img.shields.io/badge/license-GPL--3.0-2f6f4e">
  <img alt="version" src="https://img.shields.io/badge/version-5.1-4f8ef7">
  <a href="https://github.com/893081640/JsonPro/actions/workflows/release.yml"><img alt="build" src="https://github.com/893081640/JsonPro/actions/workflows/release.yml/badge.svg"></a>
</p>

![界面截图](docs/screenshot.png)

## 为什么会有这个工具

日常处理接口返回、日志导出、别人发来的配置文件时，格式错误往往不止一处：注释、尾逗号、单引号、少了半个括号。多数在线工具的做法是把整段内容传到服务器，出错就只回一句「解析失败」。

JsonPro 把这件事做完整：**先诊断，再修复，每一步都告诉你在第几行改了什么**；修不了的地方明确标红，而不是假装成功。所有处理都在本机完成。

## 功能一览

| 分类 | 能力 |
| --- | --- |
| 格式化 | 缩进 2 / 4 / 8 空格或 Tab，中文不转义，保留键顺序 |
| 修复 | 注释、单引号、尾逗号、裸键、括号缺失/多余/不匹配、BOM、零宽字符、双重编码、NDJSON |
| 解析 | 自动补齐括号、剥多重编码；`.jsonl` / `.ndjson` 按行合并成数组 |
| 查询 | JSONPath：取值、下标、切片、递归、过滤、`&&` / `\|\|`；结果可「仅保留命中」写回，也可切表格看「路径 / 值」 |
| 浏览 | 树形折叠视图，懒加载渲染，50 万条数据不卡；表格视图可就地改值并回写；右键复制路径 / 值 / 子树 |
| 对比 | 结构化对比（报 `$.data[2].name` 这样的路径）+ 纯文本逐行模式；同步滚动、按类型筛选、只看差异、导出 HTML |
| 转换 | JSON → YAML、JSON → XML、YAML / XML → JSON、CSV → JSON，也支持导出 CSV（UTF-8-SIG，Excel 直接开）与 XLSX（零依赖，保留前导零 `007`） |
| 加工 | 扁平化 / 展开（嵌套 ↔ 点号路径）、脱敏（手机 / 身份证 / 银行卡 / 邮箱 + 敏感字段）、Mock 数据（按 Schema 或样例，固定 seed 可复现）、JWT / Base64 / URL 解析、JSON Patch（RFC 6902）导出与套用 |
| 校验 | JSON Schema 校验，逐条列出违规路径与原因；还能从数据反推 Schema；重复键检测 |
| 整理 | 主键去重（保留首条/末条）、字段筛选、隐藏 null 与空串、查询书签收藏；多文件批量处理一次跑完 |
| 生成 | 从数据生成 TypeScript / Java / C# / Python 模型；右键「复制为」Python 字面量 / SQL INSERT / 转义串 |
| 编辑 | 键名与 `true` / `false` / `null` 自动补全、设置中心（外观 / 编辑器 / 快捷键 / 系统集成）、深浅主题与 5 套编辑器配色、中英文界面、查找历史与 `$1` 捕获组替换 |
| 命令行 | `jbcli.exe` 支持管道、通配符、批量输出、查询、对比、统计 |

## 一些细节

**修复是逐条解释的。** 报告区会写明「第 N 行：删除尾逗号」，点一下跳到原文对应行并高亮；修不了的（比如缺冒号）标红并给出准确行列。孤立代理字符 `\ud800` 这类合法转义但无法编码的内容会替换成 `�` 并说明原因，避免保存时才炸。

**大文件不装样子。** 超过 150 万字符或单行超 4000 字符时自动关闭语法高亮（逐字符着色会让界面卡死），缩进、查找、复制照常；嵌套超过 900 层直接提示「层级过深」，不会栈溢出崩溃。

**编码认得全。** UTF-8（含 BOM）、UTF-16 LE/BE、UTF-32、GB18030 自动识别，记事本存的无 BOM「Unicode」也能认出来；保存时可选 UTF-8 / UTF-8 BOM / GBK。

**编辑不丢东西。** 最多 12 个标签，各页互不干扰；退出时把内容存进 `session.json`，下次原样恢复；关掉最后一页是清空该页，不会退出程序。

**单实例 + 崩溃日志。** 重复双击不再开第二个窗口，而是把已有窗口提到前面；未捕获异常写入 `%APPDATA%\JsonBeautifier\crash.log`。

**大文件不卡，长任务能停。** 美化 / 修复 / 去重都有带阶段的进度条，随时可取消，取消后输入和结果都保持原样。

**版本号随手可见。** 标题栏是 `JsonPro v5.0.4 · 离线版`，状态栏右下角常驻 `v5.0.4`；点它（或「更多 → 关于」、命令面板搜「关于」）打开运行环境：版本、Python / PySide6 / Fluent-Widgets 版本、系统、程序与设置目录，底部「复制版本信息」可整段贴进工单。关于里还有「检查更新」，点了才联网。命令行 `JsonPro.exe --version` 同样打印版本。

**数据加工不用换工具。** 嵌套 JSON 一键摊平成 `a.b.0` 点号键（或反向展开），贴给别人前先脱敏手机号 / 身份证 / 银行卡 / 邮箱，缺测试数据就按 Schema 生成几百条 Mock（固定 seed 每次一样），再从「加工」里导出 XLSX。所有加工都在本机算，且不会偷偷改你的原文。

**大文件不摆烂。** ≥ 1.5 MB 的文件放到后台线程读取解码，读盘时窗口照样能点；表格视图每页 500 行，十万条结果也不会一口气建十万个单元格；输入键名时自动补全当前文档里已有的键。

**键盘能改。** `Ctrl+,` 打开设置中心：外观、编辑器、快捷键（14 项可改、冲突会拦）、`.json` 文件关联、界面语言都在这里。输入法、Emacs 键位党可以按自己的习惯来。

## 快捷键

| 快捷键 | 作用 | 快捷键 | 作用 |
| --- | --- | --- | --- |
| `Ctrl+Enter` | 美化 | `Ctrl+F` | 查找 |
| `Ctrl+R` | 诊断修复 | `Ctrl+T` | 新建标签 |
| `Ctrl+O` | 打开文件 | `Ctrl+W` | 关闭标签 |
| `Ctrl+S` | 另存为 JSON | `Ctrl+Z` | 撤销（含写回、仅保留命中） |
| `Ctrl+K` | 命令面板（搜全部动作） | `Ctrl+H` | 正则替换（先预演） |
| `Ctrl+G` | 跳到指定行 | `Ctrl+B` | 折叠 / 展开全部 |
| `F3` | 下一个命中 | `Shift+F3` | 上一个命中 |
| `Ctrl+,` | 设置中心（快捷键在里面改） | `Ctrl+滚轮` | 调整字号 |

## 命令行

图形版是 Windows 子系统程序，没有控制台，所以另配了 `jbcli.exe`，两者共用同一套引擎。

```bash
jbcli 输入.json -o 输出.json --indent 4
jbcli *.jsonl -o 输出目录 --dedup --dedup-key id --hide-empty --csv
jbcli 输入.json --check                 # 只校验并打印统计
type a.json | jbcli --minify            # 从管道读，压成单行
type a.json | jbcli --query "$.data[*].id"
jbcli --diff 旧.json 新.json            # 结构化对比
jbcli --version
```

多个输入文件时，`-o` 必须是目录（不存在会自动创建）；写成单个文件名会被直接拒绝，而不是依次覆盖只剩最后一个。

## 下载

到 [Releases](../../releases) 下载 `JsonPro-v5.1-win64.zip`（约 34 MB），解压即用，无需安装 Python。

> `JsonPro.exe`、`jbcli.exe` 与 `_internal\` 必须在同一目录；`_internal` 是 Qt 运行库，不能单独删除。

`packaging/` 里还带了 winget 与 Scoop 清单（`make_manifests.py` 发版后自动生成，已发布版本在 `packaging/winget/`、`packaging/scoop/`），用法见 [packaging/README.md](packaging/README.md)。

## 从源码运行

```bash
pip install -r requirements.txt
python json_beautifier_fluent.py              # 打开界面
python json_beautifier_fluent.py --selftest   # 自检（会真的建窗口、跑查询与对比）
python json_beautifier.py --smoke             # 冒烟：建窗口再关掉，不映射到桌面
```

开发与测试（`requirements-dev.txt` 里是 pytest / ruff / mypy / coverage）：

```bash
pip install -r requirements-dev.txt
python tests/run_all.py          # 全部测试：lib / fuzz / feature / release / cli / gui-1..5 / frozen
ruff check .                     # 静态检查（配置 ruff.toml）
mypy                             # 类型检查（配置 mypy.ini，覆盖纯逻辑模块）
python -m coverage run tests/run_feature_tests.py && python -m coverage report --fail-under=80
```

CI 在 push 到 `main` 或任意 PR 时自动跑 ruff、mypy、全量测试、`--selftest` 和覆盖率门禁，见 [.github/workflows/ci.yml](.github/workflows/ci.yml)。

## 打包

```bash
python build.py             # 清理 → 打包 → 自检 → 生成便携 zip（推荐）
python build.py --onefile   # 打成单文件 exe
python build.py --no-trim   # 打包后提示缺少 Qt 插件时用这个重打
python build.py --dry-run   # 只看会执行什么命令
```

产物在 `dist\`：目录版 `dist\JsonPro\`，便携包 `dist\JsonPro-v5.1-win64.zip`。exe 的文件属性会带上版本号（由 `build.py` 写入版本资源）。

发版有两条路，版本变更都记在 [CHANGELOG.md](CHANGELOG.md)：

```bash
python release.py 5.1        # 本机打包：同步版本号 → 打包自检 → 提交打 tag → 发 Release
python release.py 5.1 --ci   # 只推 tag：打包发版交给 GitHub Actions
```

推 `v*` tag 会触发 [.github/workflows/release.yml](.github/workflows/release.yml)：装依赖 → `build.py`（含自检）→ 核对 tag 与 `APP_VERSION` 一致 → 调 `release.py --notes` 生成说明 → 建 Release 并传 zip。如果 Release 已经有同名附件（本机刚发过），workflow 直接跳过；要重打就在 Actions 页手动运行并勾选 force。

## 目录结构

```
json_beautifier_fluent.py   主窗口（Fluent 窗口、标签页、查询、视图调度）
json_ui_common.py           界面公共定义（深浅配色、编辑器配色、快捷键表、配置路径）
json_editor.py              编辑器与周边控件（语法高亮、行号、折叠、补全、指标卡）
json_dialogs.py             全部对话框（设置中心、对比、脱敏、Mock、解码、Patch、关于…）
json_beautifier.py          解析引擎 + 变换 + 命令行
json_repair.py              诊断与修复
json_path.py                JSONPath 查询引擎
json_diff.py                结构化对比 + 文本对比
json_flatten.py             扁平化 / 展开（嵌套 ↔ 点号路径）
json_patch.py               JSON Patch（RFC 6902）生成与套用
json_mask.py                数据脱敏（文本 + 敏感字段）
json_mock.py                按 JSON Schema / 样例生成 Mock 数据
json_decode.py              JWT / Base64 / URL 解析
json_xlsx.py                零依赖写出 XLSX
json_convert.py             YAML / XML / CSV 互转
json_views.py               树形折叠视图
json_table.py               表格视图（排序 / 筛选 / 分页 / 就地编辑回写）
json_codegen.py             生成 TS / Java / C# / Python 模型 + 复制为
json_schema_gen.py          从数据反推 JSON Schema
json_schema_check.py        Schema 校验（依赖 jsonschema，懒加载）
json_batch.py               批量处理（多文件格式化 / 修复 / 去重）
json_i18n.py                中英文界面词条与控件翻译
json_assoc.py               .json 文件关联与右键菜单
json_update.py              检查 GitHub 最新 Release
cli_entry.py                命令行版入口（打包成 jbcli.exe）
build.py                    一键打包
release.py                  发版：同步版本号、打 tag、发 Release（--ci 交给 Actions）
packaging/                  winget / Scoop 清单与 make_manifests.py
tests/                      全部测试套件（run_all.py 一条命令跑完）
CHANGELOG.md                版本变更记录
.github/workflows/ci.yml        push / PR 时跑 lint、全量测试与覆盖率门禁
.github/workflows/release.yml   打 tag 时在 CI 里打包并发版
ruff.toml / mypy.ini / .coveragerc   静态检查、类型检查与覆盖率配置
json_beautifier.spec        PyInstaller 配置
make_icon.py / make_icon_pro.py   图标生成（Qt 绘制，无 Pillow 依赖）
app.ico                     应用图标
使用说明.txt                 完整功能说明（随发布包分发）
```

## 配置

```
%APPDATA%\JsonBeautifier\fluent.ini    窗口位置、主题、配色、快捷键、界面语言、选项、最近文件
%APPDATA%\JsonBeautifier\session.json  上次未保存的标签内容
%APPDATA%\JsonBeautifier\crash.log     崩溃日志，只在出问题时生成
```

删除该目录即可恢复到初始状态。程序目录放一个空的 `portable.flag` 即进入便携模式：配置改写到同目录的 `JsonPro.ini`，不碰 AppData（同时 `session.json` / 设置也都在程序旁）。

## 已知限制

- 仅提供 Windows 版本（Mica / 亚克力效果需 Win11 且开启「透明效果」，否则自动退回纯色底）。
- 嵌套深度上限 900 层；超出双精度范围的数字（如 `1e400`）写成 `null` 并在报告中提示——JSON 没有 `Infinity` 字面量，照原样输出会让别的工具读不了。
- 记录数超过 5 万条时跳过重复项统计，卡片显示「—」，避免大文件白等。
- 同时最多 12 个标签，开满后再打开文件会提示并取消，不会顶掉正在看的数据。

## 许可证

[GPL-3.0](LICENSE)。

采用 GPLv3 不是可选项：界面基于 [PySide6-Fluent-Widgets](https://github.com/zhiyiYo/PySide6-Fluent-Widgets)，该项目以 GPLv3 分发；因此本程序整体也必须以 GPLv3 发布。发布二进制时，源码即本仓库。

第三方组件：

| 组件 | 许可证 |
| --- | --- |
| [PySide6](https://www.qt.io/qt-for-python)（Qt for Python） | LGPLv3 / 商业 |
| [PySide6-Fluent-Widgets](https://github.com/zhiyiYo/PySide6-Fluent-Widgets) | GPLv3 |
| [jsonschema](https://github.com/python-jsonschema/jsonschema) | MIT |
| [PyYAML](https://pyyaml.org/) | MIT |
| [PyInstaller](https://pyinstaller.org/)（仅打包） | GPLv2 + 例外条款 |

## 致谢

图标与界面基于 Qt / PySide6 与 PySide6-Fluent-Widgets 实现；Fluent 视觉规范来自 Microsoft Design。
