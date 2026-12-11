#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
JsonPro · 一键打包脚本

用法：
    python build.py                  清理 + 打包（目录版）+ 自检 + 便携 zip
    python build.py --onefile        打成单文件 exe（启动慢，体积大，适合单发）
    python build.py --no-zip         不生成 zip
    python build.py --no-verify      跳过打包后自检
    python build.py --keep-build     保留 build/ 缓存（增量，快但可能带上旧模块）
    python build.py --no-trim        不裁剪 Qt 插件（报“缺少平台插件”时用）
    python build.py --no-clean       不清理旧产物，直接覆盖（旧目录删不动时用）
    python build.py --dry-run        只打印将要执行的命令，不真的打包

打包前请确保：
    pip install -r requirements.txt
"""
from __future__ import annotations

import argparse
import hashlib
import locale
import os
import re
import shutil
import subprocess
import sys
import time
from collections import deque
from pathlib import Path
from typing import NoReturn

BASE = Path(__file__).resolve().parent
SPEC = BASE / "json_beautifier.spec"
ENTRY = BASE / "json_beautifier_fluent.py"
MANUAL = BASE / "使用说明.txt"
ICON = BASE / "app.ico"
BUILD_DIR = BASE / "build"
DIST_DIR = BASE / "dist"
PYI_WORK = BUILD_DIR / "pyi"
VERSION_FILE = BUILD_DIR / "version_info.txt"

TOTAL_STEPS = 6


# ------------------------------------------------------------------ 输出
def _tty() -> bool:
    return sys.stdout.isatty() and os.environ.get("NO_COLOR") is None


class C:
    _on = _tty()
    GRAY = "\033[90m" if _on else ""
    GREEN = "\033[32m" if _on else ""
    YELLOW = "\033[33m" if _on else ""
    RED = "\033[31m" if _on else ""
    BOLD = "\033[1m" if _on else ""
    OFF = "\033[0m" if _on else ""


def step(index: int, text: str) -> None:
    print(f"\n{C.BOLD}[{index}/{TOTAL_STEPS}]{C.OFF} {text}")


def note(text: str) -> None:
    print(f"      {text}")


def ok(text: str) -> None:
    print(f"      {C.GREEN}{text}{C.OFF}")


def warn(text: str) -> None:
    print(f"      {C.YELLOW}{text}{C.OFF}")


def bad(text: str) -> None:
    print(f"      {C.RED}{text}{C.OFF}")


def die(text: str, hint: str = "") -> NoReturn:
    bad(text)
    if hint:
        print(f"\n{hint}")
    sys.exit(1)


def human(num: int) -> str:
    size = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ------------------------------------------------------------------ 元信息
def read_meta() -> tuple[str, str]:
    text = ENTRY.read_text(encoding="utf-8")
    name = re.search(r'^APP_NAME\s*=\s*"([^"]+)"', text, re.M)
    ver = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, re.M)
    if not name or not ver:
        die("无法从入口文件读取 APP_NAME / APP_VERSION", "请检查 json_beautifier_fluent.py 顶部的常量。")
    return name.group(1), ver.group(1)


def version_tuple(ver: str) -> tuple[int, int, int, int]:
    nums = []
    for part in ver.split(".")[:4]:
        digits = re.match(r"\d+", part)
        nums.append(int(digits.group()) if digits else 0)
    return tuple((nums + [0, 0, 0, 0])[:4])


def write_version_file(ver: str, name: str, filename: str) -> Path:
    v = version_tuple(ver)
    vt = ", ".join(str(x) for x in v)
    text = f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({vt}),
    prodvers=({vt}),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '080404B0',
        [StringStruct('CompanyName', ''),
         StringStruct('FileDescription', '{name} · 离线版'),
         StringStruct('FileVersion', '{ver}.0'),
         StringStruct('InternalName', 'json_beautifier'),
         StringStruct('LegalCopyright', ''),
         StringStruct('OriginalFilename', '{filename}'),
         StringStruct('ProductName', '{name}'),
         StringStruct('ProductVersion', '{ver}.0')])
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""
    VERSION_FILE.parent.mkdir(parents=True, exist_ok=True)
    VERSION_FILE.write_text(text, encoding="utf-8")
    return VERSION_FILE


# ------------------------------------------------------------------ 步骤
def check_env() -> dict:
    step(1, "检查环境")
    if sys.version_info < (3, 9):
        die(f"Python 版本过低：{sys.version.split()[0]}，需要 3.9 以上")

    for path in (ENTRY, SPEC):
        if not path.exists():
            die(f"缺少文件：{path.name}")

    missing = []
    versions = {}
    for mod, pkg in (("PyInstaller", "pyinstaller"), ("PySide6", "PySide6"),
                     ("qfluentwidgets", "PySide6-Fluent-Widgets")):
        try:
            module = __import__(mod)
            versions[mod] = getattr(module, "__version__", "?")
        except Exception:
            missing.append(pkg)
    if missing:
        die("缺少依赖：" + "、".join(missing),
            "安装后重试：\n    pip install -r requirements.txt\n"
            "（PySide6 界面库的正确包名是 PySide6-Fluent-Widgets）")

    try:
        major = int(str(versions["PyInstaller"]).split(".")[0])
    except ValueError:
        major = 0
    if major < 6:
        die(f"PyInstaller {versions['PyInstaller']} 太旧，需要 6.x（onedir 的 _internal 布局）")

    note(f"Python        {sys.version.split()[0]}  ({sys.executable})")
    note(f"PyInstaller   {versions['PyInstaller']}")
    note(f"PySide6       {versions['PySide6']}")
    note(f"qfluentwidgets {versions['qfluentwidgets']}")
    if not ICON.exists():
        warn("没有 app.ico，exe 将使用默认图标（可运行 python make_icon.py 生成）")
    if not MANUAL.exists():
        warn("没有 使用说明.txt，便携包将不含说明书")
    return versions


def clean(keep_build: bool, skip: bool = False) -> None:
    step(2, "清理旧产物")
    if skip:
        warn("--no-clean，跳过清理（交给 PyInstaller 覆盖写入）")
        return
    removed = []

    def drop(path: Path, label: str) -> None:
        if not path.exists():
            return
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
            removed.append(label)
        except PermissionError:
            die(f"无法删除 {label}，可能正被占用",
                "请先关闭正在运行的「JsonPro.exe」，或退出资源管理器预览后重试。")

    drop(DIST_DIR, "dist/")
    if keep_build:
        note("保留 build/ 缓存（--keep-build）")
    else:
        drop(BUILD_DIR, "build/")
    for cache in BASE.rglob("__pycache__"):
        if "_legacy" not in str(cache):
            drop(cache, str(cache.relative_to(BASE)))

    ok("已清理：" + ("、".join(removed) if removed else "无旧产物"))


def build(onefile: bool, no_trim: bool, dry_run: bool) -> float:
    step(3, "生成版本资源")
    name, ver = read_meta()
    path = write_version_file(ver, name, f"{exe_stem(name)}.exe")
    note(f"{path.relative_to(BASE)}  ·  版本 {ver}.0")

    step(4, "运行 PyInstaller")
    env = dict(os.environ)
    env.update({
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "JB_ONEFILE": "1" if onefile else "0",
        "JB_NO_TRIM": "1" if no_trim else "0",
        "JB_VERSION_FILE": str(path),
    })
    if ICON.exists():
        env["JB_ICON"] = str(ICON)

    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm",
           "--distpath", str(DIST_DIR), "--workpath", str(PYI_WORK), str(SPEC)]
    note(f"模式：{'单文件 onefile' if onefile else '目录版 onedir'}  ·  插件裁剪：{'关闭' if no_trim else '开启'}")
    note(" ".join(cmd))
    if dry_run:
        warn("--dry-run，跳过实际打包")
        return 0.0

    started = time.perf_counter()
    tail: deque[str] = deque(maxlen=40)
    proc = subprocess.Popen(cmd, cwd=str(BASE), env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace", bufsize=1)
    for line in proc.stdout:  # type: ignore[union-attr]
        line = line.rstrip()
        if not line:
            continue
        tail.append(line)
        if line.startswith(("INFO: Building", "INFO: Analyzing", "WARNING:", "ERROR:", "[spec]")):
            print(f"      {C.GRAY}{line[:160]}{C.OFF}")
    proc.wait()
    elapsed = time.perf_counter() - started

    if proc.returncode != 0:
        print()
        bad("PyInstaller 失败，最后 40 行输出：")
        for line in tail:
            print(f"  {line}")
        die("打包中止", "常见原因：\n"
            "  · 依赖没装全 → pip install -r requirements.txt\n"
            "  · 缺少 qwindows.dll / 报插件缺失 → python build.py --no-trim\n"
            "  · dist 里的 exe 还在运行 → 关掉再试")
    ok(f"打包完成，用时 {elapsed:.1f} s")
    return elapsed


def exe_stem(name: str) -> str:
    """产物文件名去掉空格：JsonPro -> JsonPro"""
    return name.replace(" ", "")


def exe_path(onefile: bool, name: str) -> Path:
    stem = exe_stem(name)
    return (DIST_DIR / f"{stem}.exe") if onefile else (DIST_DIR / stem / f"{stem}.exe")


def verify(onefile: bool, name: str) -> bool:
    step(5, "校验产物")
    exe = exe_path(onefile, name)
    if not exe.exists():
        bad(f"没找到产物：{exe}")
        return False

    if onefile:
        size = exe.stat().st_size
        note(f"{exe.relative_to(BASE)}  {human(size)}")
    else:
        folder = DIST_DIR / exe_stem(name)
        files = [p for p in folder.rglob("*") if p.is_file()]
        size = sum(p.stat().st_size for p in files)
        note(f"{exe.relative_to(BASE)}  {human(size)}  ·  {len(files):,} 个文件")
        if MANUAL.exists():
            target = folder / MANUAL.name
            if not target.exists():
                shutil.copy2(MANUAL, target)
            note(f"说明书已放到 {target.relative_to(BASE)}")

    started = time.perf_counter()
    try:
        result = subprocess.run([str(exe), "--smoke"], cwd=str(exe.parent),
                                timeout=180, capture_output=True)
    except subprocess.TimeoutExpired:
        bad("自检超时（180 s）——启动异常慢，检查是否被杀软拦截")
        return False
    except OSError as exc:
        bad(f"无法启动产物：{exc}")
        return False
    cost = time.perf_counter() - started

    if result.returncode != 0:
        bad(f"自检失败，退出码 {result.returncode}（{cost:.1f} s）")
        err = (result.stderr or b"").decode("utf-8", "replace").strip()
        if err:
            for line in err.splitlines()[-12:]:
                print(f"  {line}")
        return False

    ok(f"自检 --smoke 通过（{cost:.1f} s，窗口已创建并关闭）")

    if not onefile:
        # 控制台版一起验：--version 走完整启动路径但不需要界面
        cli = DIST_DIR / exe_stem(name) / "jbcli.exe"
        if not cli.exists():
            bad(f"没找到命令行版：{cli}")
            return False
        try:
            probe = subprocess.run([str(cli), "--version"], cwd=str(cli.parent),
                                   timeout=120, capture_output=True)
        except (subprocess.TimeoutExpired, OSError) as exc:
            bad(f"命令行版启动失败：{exc}")
            return False
        if probe.returncode != 0:
            bad(f"命令行版自检失败，退出码 {probe.returncode}")
            err = (probe.stderr or b"").decode("utf-8", "replace").strip()
            for line in err.splitlines()[-8:]:
                print(f"  {line}")
            return False
        # 管道里子进程的编码可能是 UTF-8 也可能是本地代码页，按顺序试
        raw = probe.stdout or b""
        out = ""
        for enc in ("utf-8", "gbk"):
            try:
                out = raw.decode(enc).strip()
                break
            except UnicodeDecodeError:
                continue
        else:
            out = raw.decode("utf-8", "replace").strip()
        ok(f"命令行版正常（{out[:60]}）")

        # 冻结版 stdio 绑在 ANSI 代码页，以前管道喂中文必失败（U+FFFD → GBK 编码异常）。
        # 每次打包都喂一段中文核对输出，避免这个坑再回来。
        sample = '{"名":"中文","n":[1,2]}'
        try:
            pipe = subprocess.run([str(cli), "--minify"], cwd=str(cli.parent),
                                  input=sample.encode("utf-8"),
                                  timeout=120, capture_output=True)
        except (subprocess.TimeoutExpired, OSError) as exc:
            bad(f"命令行版管道测试失败：{exc}")
            return False
        got = (pipe.stdout or b"").decode("utf-8", "replace")
        if pipe.returncode != 0 or sample not in got:
            bad(f"命令行版经管道读中文异常，退出码 {pipe.returncode}")
            for line in got.strip().splitlines()[-6:]:
                print(f"  {line}")
            return False
        ok("命令行版管道读中文正常")
    return True


def make_zip(onefile: bool, name: str, ver: str) -> Path:
    step(6, "打包便携 zip")
    stem = f"{name.replace(' ', '')}-v{ver}-win64"
    target = DIST_DIR / stem

    if onefile:
        staging = BUILD_DIR / "portable"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        shutil.copy2(exe_path(True, name), staging / f"{exe_stem(name)}.exe")
        if MANUAL.exists():
            shutil.copy2(MANUAL, staging / MANUAL.name)
        archive = shutil.make_archive(str(target), "zip", root_dir=str(staging))
    else:
        archive = shutil.make_archive(str(target), "zip",
                                      root_dir=str(DIST_DIR), base_dir=exe_stem(name))

    path = Path(archive)
    ok(f"{path.relative_to(BASE)}  {human(path.stat().st_size)}")
    note(f"SHA256 {sha256(path)}")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="JsonPro · 一键打包",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例：python build.py --onefile --no-zip")
    parser.add_argument("--onefile", action="store_true", help="单文件 exe（默认目录版）")
    parser.add_argument("--no-zip", action="store_true", help="不生成便携 zip")
    parser.add_argument("--no-verify", action="store_true", help="跳过打包后自检")
    parser.add_argument("--keep-build", action="store_true", help="保留 build/ 缓存")
    parser.add_argument("--no-clean", action="store_true", help="不清理 dist/build，直接覆盖打包")
    parser.add_argument("--no-trim", action="store_true", help="不裁剪 Qt 插件")
    parser.add_argument("--dry-run", action="store_true", help="只打印命令，不打包")
    args = parser.parse_args()

    name, ver = read_meta()
    started = time.perf_counter()

    print(f"{C.BOLD}{name} · 打包{C.OFF}")
    print("-" * 64)
    print(f"目录   {BASE}")
    print(f"版本   {ver}")
    print(f"模式   {'onefile 单文件' if args.onefile else 'onedir 目录版'}")
    print("-" * 64)

    check_env()
    clean(args.keep_build, args.no_clean)
    build(args.onefile, args.no_trim, args.dry_run)
    if args.dry_run:
        print("\n--dry-run 结束，未产生任何产物。")
        return 0

    passed = True if args.no_verify else verify(args.onefile, name)
    if args.no_zip:
        print(f"\n{C.GRAY}[跳过] 生成 zip（--no-zip）{C.OFF}")
    else:
        make_zip(args.onefile, name, ver)

    total = time.perf_counter() - started
    print("\n" + "-" * 64)
    if passed:
        print(f"{C.GREEN}完成{C.OFF}  用时 {total:.1f} s   产物目录 {DIST_DIR}")
        return 0
    print(f"{C.RED}产物已生成但自检未通过{C.OFF}  用时 {total:.1f} s")
    print("  先手工双击 exe 看能否启动；若报缺少 Qt 平台插件，用 --no-trim 重打一次。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
