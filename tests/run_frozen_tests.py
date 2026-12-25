"""打包版 jbcli.exe 与源码行为对照：编码 / 管道 / 退出码 / 子功能。"""
import os
import subprocess
import sys
import tempfile

ROOT = str(__import__("pathlib").Path(__file__).resolve().parents[1])
EXE = os.path.join(ROOT, "dist", "JsonPro", "jbcli.exe")
PY = sys.executable
SRC = os.path.join(ROOT, "json_beautifier.py")
WORK = os.path.join(tempfile.gettempdir(), "jpt", "frozen")
os.makedirs(WORK, exist_ok=True)
results = []


def run(cmd, stdin=None, args=()):
    p = subprocess.run(cmd + list(args), input=stdin,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       stdin=None if stdin is not None else subprocess.DEVNULL)
    return p.returncode, p.stdout, p.stderr


def case(name, fn):
    try:
        ok, detail = fn()
    except Exception as exc:  # noqa: BLE001
        ok, detail = False, f"{type(exc).__name__}: {exc}"
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  <-- " + detail))


def both(args, stdin=None):
    return run([EXE], stdin, args), run([PY, SRC], stdin, args)


def write(name, data, enc="utf-8"):
    p = os.path.join(WORK, name)
    open(p, "wb").write(data.encode(enc) if isinstance(data, str) else data)
    return p


def same_output(args, stdin=None, normalize=False):
    (rc1, out1, err1), (rc2, out2, err2) = both(args, stdin)
    if normalize:
        out1 = out1.replace(EXE.encode(), b"X").replace(SRC.encode(), b"X")
        out2 = out2.replace(EXE.encode(), b"X").replace(SRC.encode(), b"X")
    return (rc1 == rc2 and out1 == out2, f"rc {rc1}/{rc2}\nEXE={out1[:200]!r}\nSRC={out2[:200]!r}")


def f_version():
    (rc1, out1, err1), (rc2, out2, err2) = both(["--version"])
    ok = (rc1 == rc2 == 0 and out1.strip() == out2.strip()
          and out1.strip().startswith(b"JsonPro "))
    return (ok, f"EXE={out1.strip()!r} SRC={out2.strip()!r}")


def f_basic():
    p = write("f1.json", '{"名":"中文😀","a":[1,2]}')
    return same_output([p])


def f_stdin_chinese():
    return same_output(["-"], '{"名":"中文😀"}'.encode("utf-8"))


def f_stdin_gbk():
    # GBK 字节管道：源码与打包版都应识别
    return same_output(["-"], '{"名":"中文"}'.encode("gbk"))


def f_stdin_utf16():
    return same_output(["-"], '{"名":"中文"}'.encode("utf-16"))


def f_bom_file():
    p = write("f2.json", '\ufeff{"a":1}')
    return same_output([p])


def f_gb18030_file():
    p = write("f3.json", '{"名":"𠀀喆"}', "gb18030")
    return same_output([p])


def f_bad_json():
    p = write("f4.json", '{"a" 1}')
    return same_output([p])


def f_repair_gap():
    # 单引号 + 注释：修复能力补齐后，打包版与源码都该成功且输出一致
    p = write("f5.json", "{'a':1 // c\n}")
    return same_output([p])


def f_query():
    p = write("f6.json", '{"data":[{"id":1},{"id":2}]}')
    return same_output([p, "--query", "$.data[*].id"])


def f_diff():
    a = write("f7a.json", '{"a":1}')
    b = write("f7b.json", '{"a":2}')
    return same_output(["--diff", a, b])


def f_csv():
    p = write("f8.json", '[{"id":1},{"id":2}]')
    target = os.path.join(WORK, "f8.out.csv")   # CSV 跟着输出文件命名
    if os.path.exists(target):
        os.remove(target)
    (rc1, out1, _), _ = both([p, "-o", os.path.join(WORK, "f8.out.json"), "--csv"])
    raw = open(target, "rb").read() if os.path.exists(target) else b""
    return (rc1 == 0 and raw.startswith(b"\xef\xbb\xbf") and b"id" in raw, f"rc={rc1} csv={raw[:40]!r}")


def f_check():
    p = write("f9.json", '[{"id":1},{"id":1}]')
    return same_output([p, "--check"])


def f_help():
    (rc1, out1, err1), (rc2, out2, err2) = both(["--help"])

    def norm(raw):
        text = raw.decode("utf-8", "replace")
        for name in ("json_beautifier.py", "jbcli.exe", "jbcli"):
            text = text.replace(name, "X")
        return " ".join(text.split())      # argparse 按 prog 名宽度换行，先归一

    a, b = norm(out1 + err1), norm(out2 + err2)
    return (rc1 == rc2 == 0 and a == b, f"rc {rc1}/{rc2} len {len(a)}/{len(b)}")


def f_exit_code_multi():
    good = write("f10a.json", '{"a":1}')
    bad = write("f10b.json", '{bad')
    (rc1, out1, _), (rc2, out2, _) = both([good, bad])
    return (rc1 == rc2 == 1 and b"[OK]" in out1 and b"[FAIL]" in out1, f"rc {rc1}/{rc2}")


def f_unicode_path():
    p = write("中文 目录/文件 (1).json", '{"a":1}')
    return same_output([p])


def main():
    os.makedirs(os.path.join(WORK, "中文 目录"), exist_ok=True)
    case("V1 --version", f_version)
    case("V2 基本格式化", f_basic)
    case("V3 管道 UTF-8 中文", f_stdin_chinese)
    case("V4 管道 GBK", f_stdin_gbk)
    case("V5 管道 UTF-16", f_stdin_utf16)
    case("V6 BOM 文件", f_bom_file)
    case("V7 GB18030 生僻字", f_gb18030_file)
    case("V8 坏 JSON 报错", f_bad_json)
    case("V9 CLI 修复缺口", f_repair_gap)
    case("V10 查询", f_query)
    case("V11 对比", f_diff)
    case("V12 CSV 导出", f_csv)
    case("V13 --check", f_check)
    case("V14 --help 一致", f_help)
    case("V15 多文件混合退出码", f_exit_code_multi)
    case("V16 中文路径", f_unicode_path)

    bad = [r for r in results if not r[1]]
    print(f"\n合计 {len(results)}，失败 {len(bad)}")
    for name, _, detail in bad:
        print(" -", name, "|", detail)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
