"""JsonPro CLI 端到端测试：A 基础格式化 / B 修复 / C 编码。"""
import json
import os
import subprocess
import sys
import tempfile

ROOT = str(__import__("pathlib").Path(__file__).resolve().parents[1])
PY = sys.executable
WORK = os.path.join(tempfile.gettempdir(), "jpt")
os.makedirs(WORK, exist_ok=True)

results = []


def run(args, stdin_bytes=None):
    cmd = [PY, os.path.join(ROOT, "json_beautifier.py")] + args
    p = subprocess.run(cmd, input=stdin_bytes, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, cwd=ROOT,
                       stdin=None if stdin_bytes is not None else subprocess.DEVNULL)
    out = p.stdout.decode("utf-8", "replace")
    err = p.stderr.decode("utf-8", "replace")
    return p.returncode, out, err


def case(name, fn):
    try:
        ok, detail = fn()
    except Exception as exc:  # noqa: BLE001
        ok, detail = False, f"异常 {type(exc).__name__}: {exc}"
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  <-- " + detail))


def write(name, data, encoding="utf-8"):
    path = os.path.join(WORK, name)
    with open(path, "wb") as f:
        f.write(data.encode(encoding) if isinstance(data, str) else data)
    return path


def parse_out(out):
    """stdout 里取 JSON 正文（只跳过状态行，别把以 [ 开头的 JSON 正文也砍掉）。"""
    lines = out.splitlines()
    body = [ln for ln in lines
            if not ln.startswith(("[OK]", "[FAIL]", "[跳过]", "     ->", "     [跳过]"))]
    return json.loads("\n".join(body))


# ---------------------------------------------------------------- A 基础
def a1():
    p = write("a1.json", '{"b":1,"a":{"x":[1,2]}}')
    rc, out, err = run([p])
    obj = parse_out(out)
    return (rc == 0 and obj == {"b": 1, "a": {"x": [1, 2]}} and '\n    "b"' in out,
            f"rc={rc} out={out[:200]}")


def a2():
    p = write("a2.json", '{"a":[1]}')
    rc, out, _ = run([p, "--indent", "2"])
    return (rc == 0 and '\n  "a": [' in out, out[:160])


def a3():
    p = write("a3.json", '{"a":[1]}')
    rc, out, _ = run([p, "--indent", "Tab"])
    return (rc == 0 and '\n\t"a": [' in out, repr(out[:160]))


def a4():
    p = write("a4.json", '{"a": [1, 2], "b": {"c": null}}')
    rc, out, _ = run([p, "--minify"])
    body = out.splitlines()[-1]
    return (rc == 0 and body == '{"a":[1,2],"b":{"c":null}}', body)


def a5():
    p = write("a5.json", '{"b":1,"a":{"z":0,"y":[{"q":1,"p":2}]}}')
    rc, out, _ = run([p, "--sort-keys"])
    obj = parse_out(out)
    keys = list(obj)
    inner = list(obj["a"])
    inner2 = list(obj["a"]["y"][0])
    return (rc == 0 and keys == ["a", "b"] and inner == ["y", "z"] and inner2 == ["p", "q"],
            f"{keys} {inner} {inner2}")


def a6():
    p = write("a6.json", '{"名":"中文😀"}')
    rc, out, _ = run([p])
    return (rc == 0 and "中文😀" in out and "\\u4e2d" not in out, out[:200])


def a7():
    p = write("a7.json", '{"z":1,"a":2,"m":3}')
    rc, out, _ = run([p])
    obj = parse_out(out)
    return (rc == 0 and list(obj) == ["z", "a", "m"], str(list(obj)))


def a8():
    p = write("a8.json", '{"a": [1, 2, 3]}')
    rc, out, _ = run([p, "--check"])
    return (rc == 0 and "[OK]" in out and '"a"' not in out, out[:200])


def src_version():
    """从 json_beautifier.py 源码读 APP_VERSION，避免硬编码版本号过期。"""
    import re
    text = open(os.path.join(ROOT, "json_beautifier.py"), encoding="utf-8").read()
    m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, re.M)
    return m.group(1) if m else "?"


def a9():
    rc, out, err = run(["--version"])
    return (rc == 0 and out.strip() == f"JsonPro {src_version()}", out.strip() + err.strip())


def a10():
    p = write("a10.json", '{"a":1}')
    rc, out, _ = run([p, "-o", os.path.join(WORK, "a10.out.json")])
    data = open(os.path.join(WORK, "a10.out.json"), encoding="utf-8").read()
    return (rc == 0 and json.loads(data) == {"a": 1}, out[:160])


# ---------------------------------------------------------------- B 修复
def b(name, text, expect_repair_kw=None, args=()):
    def _():
        p = write(name + ".json", text)
        rc, out, err = run([p] + list(args))
        if rc != 0:
            return False, f"rc={rc} {out[:150]} {err[:150]}"
        try:
            parse_out(out)
        except Exception as exc:  # noqa: BLE001
            return False, f"解析输出失败 {exc}: {out[:200]}"
        if expect_repair_kw and expect_repair_kw not in out:
            return False, f"未提示「{expect_repair_kw}」: {out.splitlines()[0]}"
        return True, ""
    return _


def b20():
    p = write("b20.json", '{"a":1,}')
    rc, out, _ = run([p, "--no-repair"])
    return (rc == 1 and "[FAIL]" in out, f"rc={rc} {out[:150]}")


def b22():
    p = write("b22.json", '{"a":"\\ud800","b":"ok"}')
    rc, out, _ = run([p])
    return (rc == 0 and "\ufffd" in out and "孤立代理" in out, out[:220])


def b23():
    p = write("b23.json", '{"big":1e400,"small":-1e400,"ok":1.5}')
    rc, out, _ = run([p])
    obj = parse_out(out)
    return (rc == 0 and obj["big"] is None and obj["small"] is None and obj["ok"] == 1.5
            and "超出范围" in out, f"{obj} | {out.splitlines()[0]}")


def b24():
    # 修复后仍缺引号 / 非法 token，应报行号并退出 1
    p = write("b24.json", '{"a":1 "b":2}')
    rc, out, _ = run([p])
    return (rc == 1 and "第 1 行" in out, f"rc={rc} {out[:200]}")


# ---------------------------------------------------------------- C 编码
def c(name, text, enc, label_kw):
    def _():
        p = write(name + ".json", text, enc)
        rc, out, _ = run([p])
        if rc != 0:
            return False, f"rc={rc} {out[:150]}"
        obj = parse_out(out)
        return (obj.get("名") == "中文" and label_kw in out, f"{obj} | {out.splitlines()[0]}")
    return _


def c29():
    p = write("c29.bin", b"\x00\x01\x02\xff\xfe\x00garbage")
    rc, out, _ = run([p])
    return (rc == 1 and "[FAIL]" in out, f"rc={rc} {out[:200]}")


def main():
    case("A1 默认 4 空格且值正确", a1)
    case("A2 --indent 2", a2)
    case("A3 --indent Tab", a3)
    case("A4 --minify 单行无空格", a4)
    case("A5 --sort-keys 递归排序", a5)
    case("A6 中文不转义", a6)
    case("A7 默认保留键顺序", a7)
    case("A8 --check 只统计不输出正文", a8)
    case("A9 --version", a9)
    case("A10 -o 写文件", a10)

    case("B11 尾逗号", b("b11", '{"a":1,"b":[1,2,],}', "尾逗号"))
    case("B12 单引号", b("b12", "{'a':'x'}", "引号"))
    case("B13 注释", b("b13", '{"a":1 // 注释\n, "b":2}', "注释"))
    case("B14 裸键", b("b14", '{a:1,b:"x"}', "双引号"))
    case("B15 缺右括号", b("b15", '{"a":{"b":[1,2}', "括号"))
    case("B16 多右括号", b("b16", '{"a":1}}', "多余"))
    case("B17 BOM 头", b("b17", '\ufeff{"a":1}', "BOM"))
    case("B18 零宽字符", b("b18", '{"a":1}\u200b', "零宽"))
    case("B19 双重编码", b("b19", '"{\\"a\\":1}"', "剥"))
    case("B20 --no-repair 坏输入退出码 1", b20)
    case("B21 NDJSON 合并", b("b21", '{"a":1}\n{"a":2}\n', "NDJSON"))
    case("B22 孤立代理字符", b22)
    case("B23 超范围数字写 null", b23)
    case("B24 无法修复时报行列", b24)

    case("C24 UTF-16 LE 带 BOM", c("c24", '{"名":"中文"}', "utf-16", "UTF-16"))
    case("C25 UTF-16 BE 带 BOM", c("c25", '{"名":"中文"}', "utf-16-be", "UTF-16"))
    case("C26 UTF-16 LE 无 BOM", c("c26", '{"名":"中文"}', "utf-16-le", "UTF-16"))
    case("C27 GB18030 中文", c("c27", '{"名":"中文"}', "gb18030", "GB18030"))
    case("C28 UTF-8-SIG", c("c28", '{"名":"中文"}', "utf-8-sig", "UTF-8"))
    case("C29 二进制垃圾应报错", c29)

    bad = [r for r in results if not r[1]]
    print(f"\n合计 {len(results)}，失败 {len(bad)}")
    for name, _, detail in bad:
        print(" -", name, "|", detail)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
