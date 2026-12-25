"""一条命令跑完仓库里的全部测试。

    python tests/run_all.py            # 全部（缺打包产物时跳过 frozen）
    python tests/run_all.py lib cli    # 只跑名字里带 lib / cli 的

每个子脚本独立进程运行，失败互不影响；汇总各脚本自报的 PASS/FAIL 数。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = os.path.dirname(os.path.abspath(__file__))

# 顺序按「纯逻辑 → 命令行 → 界面 → 打包产物」排，先失败先停也合理
SUITES = [
    ("lib", "run_lib_tests.py"),
    ("fuzz", "run_fuzz.py"),
    ("feature", "run_feature_tests.py"),
    ("release", "run_release_tests.py"),
    ("cli-1", "run_cli_tests.py"),
    ("cli-2", "run_cli_tests2.py"),
    ("gui-1", "run_gui_tests.py"),
    ("gui-2", "run_gui_tests2.py"),
    ("gui-3", "run_gui_tests3.py"),
    ("gui-4", "run_gui_tests4.py"),
    ("gui-5", "run_gui_tests5.py"),
    ("gui-fix", "gui_fix_tests.py"),
    ("frozen", "run_frozen_tests.py"),
]

PASS_RE = re.compile(r"^PASS ", re.M)
FAIL_RE = re.compile(r"^FAIL ", re.M)


def main(argv: list[str]) -> int:
    wanted = [a.lower() for a in argv[1:]]
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    env["PYTHONIOENCODING"] = "utf-8"

    total_pass = total_fail = 0
    broken: list[str] = []
    skipped: list[str] = []
    for name, script in SUITES:
        if wanted and not any(w in name.lower() for w in wanted):
            continue
        path = os.path.join(TESTS, script)
        if not os.path.exists(path):
            skipped.append(f"{name}（缺少 {script}）")
            continue
        if script == "run_frozen_tests.py":
            exe = os.path.join(ROOT, "dist", "JsonPro", "jbcli.exe")
            if not os.path.exists(exe):
                skipped.append(f"{name}（还没打包，没有 jbcli.exe）")
                continue
        print(f"\n===== {name} · {script} =====", flush=True)
        proc = subprocess.run([sys.executable, path], cwd=ROOT, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = proc.stdout.decode("utf-8", "replace")
        passed = len(PASS_RE.findall(out))
        failed = len(FAIL_RE.findall(out))
        total_pass += passed
        total_fail += failed
        # 只回显失败行和末尾摘要，避免整屏刷过
        for line in out.splitlines():
            if line.startswith("FAIL ") or line.startswith("失败") or line.startswith("Traceback"):
                print(line)
        print(f"    {passed} 过 / {failed} 失败 · 退出码 {proc.returncode}", flush=True)
        if proc.returncode != 0 and failed == 0:
            print(f"    [脚本异常退出，没有 FAIL 行] 末尾输出：\n{out[-1200:]}")
            broken.append(name)
        elif failed:
            broken.append(name)

    print("\n================ 汇总 ================")
    print(f"断言：{total_pass} 过 / {total_fail} 失败")
    if skipped:
        print("跳过：" + "；".join(skipped))
    if broken:
        print("有问题的套件：" + "、".join(broken))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
