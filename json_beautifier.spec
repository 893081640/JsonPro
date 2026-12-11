# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller 打包配置 —— 由 build.py 调用，不要直接手敲 PyInstaller 参数。

build.py 通过环境变量传参：
    JB_ONEFILE=1          打成单文件（默认 onedir 目录版，启动快）
    JB_NO_TRIM=1          不裁剪 Qt 插件（打包后报“缺少平台插件”时用）
    JB_ICON=<path>        图标文件
    JB_VERSION_FILE=<path> Windows 版本资源（文件属性里的版本号）

设计原则：
  1. 只收集真正用到的 Qt 模块 —— PyInstaller 本身只跟随 import，这里只做排除兜底；
  2. Qt 插件目录按白名单裁剪（platforms/styles/imageformats/tls 等），
     裁剪前会校验 qwindows.dll 仍在，异常则整体回滚，不会打出跑不起来的包；
  3. qfluentwidgets 的 qss/图片不是 Python 模块，必须用 collect_data_files 显式收集。
"""
import os

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

BASE = os.path.abspath(SPECPATH)
ONEFILE = os.environ.get("JB_ONEFILE") == "1"
NO_TRIM = os.environ.get("JB_NO_TRIM") == "1"

ENTRY = os.path.join(BASE, "json_beautifier_fluent.py")

# 名称统一从入口文件读，避免改一处漏一处
import re as _re
with open(ENTRY, encoding="utf-8") as _fh:
    APP_NAME = _re.search(r'^APP_NAME\s*=\s*"([^"]+)"', _fh.read(), _re.M).group(1)
EXE_NAME = APP_NAME.replace(" ", "")  # 可执行文件名
ENTRY_CLI = os.path.join(BASE, "cli_entry.py")   # 控制台版，打包成 jbcli.exe
CLI_NAME = "jbcli"


# ------------------------------------------------------------------ 资源
datas = []
for _name in ("app.ico",):   # 说明书由 build.py 复制到 exe 旁边，不必打进 _internal
    _path = os.path.join(BASE, _name)
    if os.path.exists(_path):
        datas.append((_path, "."))

try:
    # 界面库的样式表与图标资源
    datas += collect_data_files("qfluentwidgets")
except Exception as exc:  # 包不存在时不影响其他部分，build.py 已提前检查
    print(f"[spec] 收集 qfluentwidgets 资源失败：{exc}")

try:
    # jsonschema 的元 schema 是 JSON 数据文件，不收集会在校验时报找不到
    datas += collect_data_files("jsonschema_specifications")
except Exception as exc:
    print(f"[spec] 收集 jsonschema 元 schema 失败：{exc}")

hiddenimports = ["PySide6.QtSvg"]  # FluentIcon 靠 QSvgRenderer 渲染
hiddenimports += ["jsonschema", "jsonschema_specifications", "yaml", "referencing"]
try:
    # 界面库内部有按需导入的分支，全量子模块更稳（代价只是几 MB 的 .pyc）
    hiddenimports += collect_submodules("qfluentwidgets")
except Exception as exc:
    print(f"[spec] 扫描 qfluentwidgets 子模块失败：{exc}")

# multimedia 子包只有播放器/视频控件用，本工具不需要；
# 它一进来就会拖进 QtMultimedia + QtQuick/Qml + FFmpeg，约 32 MB
hiddenimports = [m for m in hiddenimports if not m.startswith("qfluentwidgets.multimedia")]


# ------------------------------------------------------------------ 排除
# 只列“确定用不到”的：没被 import 的模块本来就不会进来，这里防的是被间接拖进来
excludes = [
    # 其他 GUI / 文档框架
    "tkinter", "turtle", "turtledemo", "idlelib",
    # 科学计算与图像（本工具只用标准库 + Qt）
    "numpy", "pandas", "scipy", "matplotlib", "PIL", "cv2", "sklearn",
    # 开发期工具
    "pytest", "_pytest", "IPython", "jupyter", "notebook", "sphinx",
    "setuptools", "pkg_resources", "pip", "wheel", "distutils",
    "pydoc", "doctest", "unittest", "test", "lib2to3",
    # 确定没用到的 Qt 模块（PySide6 的 hook 有时会连带拉进来）
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel", "PySide6.QtWebSockets", "PySide6.QtWebView",
    "PySide6.QtQuick", "PySide6.QtQuick3D", "PySide6.QtQuickWidgets", "PySide6.QtQuickControls2",
    "PySide6.QtQml", "PySide6.QtQmlModels",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DInput", "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation", "PySide6.Qt3DExtras",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs",
    "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDesigner", "PySide6.QtUiTools",
    "PySide6.QtHelp", "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtPositioning",
    "PySide6.QtLocation", "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtSerialBus",
    "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtStateMachine",
    "PySide6.QtTextToSpeech", "PySide6.QtSpatialAudio", "PySide6.QtHttpServer",
    "PySide6.QtNetworkAuth", "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtDBus",
    # 多媒体与 QML 栈：本工具只用传统 QWidget，这些进来会连带 ~32 MB
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
    "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtQml", "PySide6.QtQmlModels",
    "PySide6.QtOpenGLWidgets",
]


# ------------------------------------------------------------------ 分析
a = Analysis(
    [ENTRY],
    pathex=[BASE],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

# 命令行版单独分析：不碰 Qt，只带引擎与标准库，分析快、体积小
a_cli = Analysis(
    [ENTRY_CLI],
    pathex=[BASE],
    binaries=[],
    datas=[],
    hiddenimports=["yaml", "jsonschema", "jsonschema_specifications", "referencing",
                   "json_path", "json_diff"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes + ["PySide6", "shiboken6", "qfluentwidgets"],
    noarchive=False,
)


# ------------------------------------------------------------------ 裁剪 Qt 插件
KEEP_PLUGINS = (
    "platforms",              # qwindows.dll —— 没有它程序根本起不来
    "styles",                 # 原生控件样式
    "imageformats",           # png/jpg/ico 读写
    "iconengines",            # ico 图标引擎
    "tls",                    # HTTPS
    "networkinformation",
    "platforminputcontexts",  # 中文输入法
    "generic",
)


def _plugin_group(dest):
    """从 'PySide6/Qt/plugins/platforms/qwindows.dll' 取出 'platforms'；不是插件返回 None。"""
    parts = dest.replace("\\", "/").split("/")
    if "plugins" not in parts:
        return None
    idx = parts.index("plugins")
    return parts[idx + 1] if idx + 1 < len(parts) else ""


def _trim(items):
    kept, dropped = [], 0
    for item in items:
        group = _plugin_group(item[0])
        if group is None or group in KEEP_PLUGINS:
            kept.append(item)
        else:
            dropped += 1
    return kept, dropped


# PySide6 的 hook 会无条件塞进软件 OpenGL 和多语言翻译，本工具都用不到
DROP_DLL_NAMES = ("opengl32sw.dll",)
DROP_DLL_PREFIXES = ("qt6pdf", "qt6quick", "qt6qml", "qt6multimedia", "qt6spatialaudio",
                     "avcodec-", "avformat-", "avutil-", "avdevice-", "swscale-", "swresample-")
KEEP_TRANSLATIONS = ("zh_cn.qm", "_en.qm")

# 构建机的 PATH 上常有第三方目录（本机 D:\Java\jdk1.8\bin、GitHub runner 的 C:\msys64\usr\bin），
# 里面带着 api-ms-win-*.dll 这类 API-set stub。PyInstaller 按名字搜索 DLL 时会把外部副本收进来，
# 而 Windows 10+ 由系统 API set 解析，包内不需要 —— 只保留 Python 安装目录自带的那份。
API_SET_STUB_PREFIX = "api-ms-win-"
import sys as _sys
PY_PREFIX = os.path.abspath(_sys.prefix).replace("\\", "/").lower().rstrip("/")


def _is_foreign(item):
    """源路径是否来自 Python 安装目录之外（相对路径视为包内文件，不算外部）。"""
    src = str(item[1]).replace("\\", "/")
    if not os.path.isabs(src):
        return False
    return not src.lower().startswith(PY_PREFIX + "/")


def _drop_foreign_stubs(items):
    """丢掉从外部目录捡来的 API-set stub。返回 (保留项, 去掉个数)。"""
    kept, dropped = [], 0
    for item in items:
        low = item[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
        if low.startswith(API_SET_STUB_PREFIX) and _is_foreign(item):
            dropped += 1
            continue
        kept.append(item)
    return kept, dropped


# python.org 官方 Python 的 _ssl / _hashlib 依赖无后缀的 libcrypto-3.dll / libssl-3.dll；
# Git for Windows（注册表 PATH 里的 mingw64\bin）另有一套 -x64 命名的，PyInstaller 会一并收进来。
# 实测包内只有 libssl-3-x64 引用 libcrypto-3-x64，没有任何模块引用 libssl-3-x64 —— 纯冗余。
# 反向不能做：standalone 构建的 Python 只有 -x64 一套，丢了 https 就废，所以必须两套齐全才丢。
OPENSSL_OFFICIAL = ("libcrypto-3.dll", "libssl-3.dll")
OPENSSL_MINGW = ("libcrypto-3-x64.dll", "libssl-3-x64.dll")


def _drop_openssl_dupes(items):
    """官方无后缀版齐全时，丢掉 Git 带上来的 -x64 副本。返回 (保留项, 去掉个数)。"""
    names = {item[0].replace("\\", "/").rsplit("/", 1)[-1].lower() for item in items}
    if not all(n in names for n in OPENSSL_OFFICIAL):
        return items, 0
    kept, dropped = [], 0
    for item in items:
        low = item[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
        if low in OPENSSL_MINGW:
            dropped += 1
            continue
        kept.append(item)
    return kept, dropped


def _slim_binaries(items):
    """去掉确定不用的 DLL 与多余翻译文件。返回 (保留项, 去掉个数)。"""
    kept, dropped = [], 0
    for item in items:
        dest = item[0].replace("\\", "/")
        low = dest.rsplit("/", 1)[-1].lower()
        if low in DROP_DLL_NAMES or low.startswith(DROP_DLL_PREFIXES):
            dropped += 1
            continue
        if "/translations/" in dest.lower() and not low.endswith(KEEP_TRANSLATIONS):
            dropped += 1
            continue
        kept.append(item)
    return kept, dropped


if not NO_TRIM:
    new_binaries, dropped_b = _trim(a.binaries)
    new_datas, dropped_d = _trim(a.datas)
    new_binaries, dropped_s = _slim_binaries(new_binaries)
    # 翻译文件在 datas 里，同样只留中英文
    new_datas, dropped_t = _slim_binaries(new_datas)
    dropped_s += dropped_t
    # 构建机 PATH 上的 JDK / MSYS2 会带来外部 API-set stub
    new_binaries, dropped_m = _drop_foreign_stubs(new_binaries)
    new_datas, dropped_n = _drop_foreign_stubs(new_datas)
    dropped_s += dropped_m + dropped_n
    # 两套 OpenSSL 同时在时，丢掉 Git 的 -x64 那份
    new_binaries, dropped_o = _drop_openssl_dupes(new_binaries)
    dropped_s += dropped_o
    # 安全闸：平台插件必须还在，否则宁可整包不裁剪（不同版本布局可能是 platforms/ 或 PySide6/Qt/plugins/…）
    has_platform = any(entry[0].replace("\\", "/").endswith(("platforms/qwindows.dll", "qwindows.dll"))
                       for entry in new_binaries)
    if has_platform:
        a.binaries, a.datas = new_binaries, new_datas
        print(f"[spec] 已裁剪 Qt 插件 {dropped_b + dropped_d} 个、多余文件 {dropped_s} 个"
              f"（外部 API-set stub {dropped_m + dropped_n} 个、OpenSSL 副本 {dropped_o} 个），"
              f"保留 {len(KEEP_PLUGINS)} 组插件")
    else:
        print("[spec] 未找到 platforms/qwindows，跳过插件裁剪（避免打出无法启动的包）")
    # 命令行版只有解释器与几个 C 扩展，同样过一遍瘦身
    a_cli.binaries, _ = _slim_binaries(a_cli.binaries)
    a_cli.binaries, _ = _drop_foreign_stubs(a_cli.binaries)
    a_cli.binaries, _ = _drop_openssl_dupes(a_cli.binaries)
else:
    print("[spec] JB_NO_TRIM=1，保留全部 Qt 插件")


# ------------------------------------------------------------------ 打包
pyz = PYZ(a.pure)

_icon = os.environ.get("JB_ICON") or os.path.join(BASE, "app.ico")
if not os.path.exists(_icon):
    if os.environ.get("JB_ICON"):
        print(f"[spec] 图标不存在，忽略：{_icon}")
    _icon = None
_version = os.environ.get("JB_VERSION_FILE") or None
if _version and not os.path.exists(_version):
    print(f"[spec] 版本资源不存在，忽略：{_version}")
    _version = None

if ONEFILE:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name=EXE_NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        icon=_icon,
        version=_version,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=EXE_NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        icon=_icon,
        version=_version,
    )
    # 控制台版：与界面版共用同一个 _internal，只是子系统不同
    pyz_cli = PYZ(a_cli.pure)
    exe_cli = EXE(
        pyz_cli,
        a_cli.scripts,
        [],
        exclude_binaries=True,
        name=CLI_NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=True,
        disable_windowed_traceback=False,
        icon=_icon,
        version=_version,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        exe_cli,
        a_cli.binaries,
        a_cli.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name=EXE_NAME,
    )
