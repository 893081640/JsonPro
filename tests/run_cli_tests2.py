"""JsonPro CLI 测试第二批：数据操作 / 对比 / 文件 IO / 边界。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = str(__import__("pathlib").Path(__file__).resolve().parents[1])
PY = sys.executable
WORK = os.path.join(tempfile.gettempdir(), "jpt")
os.makedirs(WORK, exist_ok=True)

results = []


def run(args, stdin_bytes=None, timeout=180):
    cmd = [PY, os.path.join(ROOT, "json_beautifier.py")] + args
    p = subprocess.run(cmd, input=stdin_bytes, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, cwd=ROOT, timeout=timeout,
                       stdin=None if stdin_bytes is not None else subprocess.DEVNULL)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def case(name, fn):
    try:
        ok, detail = fn()
    except Exception as exc:  # noqa: BLE001
        ok, detail = False, f"异常 {type(exc).__name__}: {exc}"
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  <-- " + detail))


def write(name, data, encoding="utf-8"):
    path = os.path.join(WORK, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data.encode(encoding) if isinstance(data, str) else data)
    return path


def body_of(out):
    """去掉状态行与 -> 行后的 JSON 正文。"""
    lines = [ln for ln in out.splitlines() if not ln.startswith(("     ->", "     [跳过]"))]
    if lines and lines[0].startswith(("[OK]", "[FAIL]")):
        lines = lines[1:]
    return "\n".join(lines).strip()


def obj_of(out):
    return json.loads(body_of(out))


# ---------------------------------------------------------------- D 数据操作
RECORDS = [
    {"id": 1, "name": "a", "v": None},
    {"id": 2, "name": "b", "v": ""},
    {"id": 1, "name": "a", "v": None},
    {"id": 3, "name": "c", "v": "x"},
]


def d1():
    p = write("d1.json", json.dumps(RECORDS, ensure_ascii=False))
    rc, out, _ = run([p, "--dedup"])
    obj = obj_of(out)
    return (rc == 0 and len(obj) == 3 and "去重 1 条" in out, f"len={len(obj)} {out.splitlines()[0]}")


def d2():
    p = write("d2.json", json.dumps(RECORDS, ensure_ascii=False))
    rc, out, _ = run([p, "--dedup", "--dedup-key", "id"])
    obj = obj_of(out)
    return (rc == 0 and [r["id"] for r in obj] == [1, 2, 3], str([r["id"] for r in obj]))


def d3():
    p = write("d3.json", json.dumps(RECORDS, ensure_ascii=False))
    rc, out, _ = run([p, "--dedup", "--dedup-key", "id", "--dedup-keep", "last"])
    obj = obj_of(out)
    return (rc == 0 and [r["id"] for r in obj] == [2, 1, 3], str([r["id"] for r in obj]))


def d4():
    data = [{"id": 1, "c": "x", "n": 1}, {"id": 1, "c": "x", "n": 2}, {"id": 1, "c": "y", "n": 3}]
    p = write("d4.json", json.dumps(data))
    rc, out, _ = run([p, "--dedup", "--dedup-key", "id,c"])
    obj = obj_of(out)
    return (rc == 0 and len(obj) == 2, f"len={len(obj)}")


def d5():
    data = {"code": 0, "data": [{"id": 1}, {"id": 1}, {"id": 2}]}
    p = write("d5.json", json.dumps(data))
    rc, out, _ = run([p, "--dedup", "--dedup-key", "id"])
    obj = obj_of(out)
    return (rc == 0 and obj["code"] == 0 and len(obj["data"]) == 2, json.dumps(obj)[:160])


def d6():
    p = write("d6.json", json.dumps(RECORDS, ensure_ascii=False))
    rc, out, _ = run([p, "--hide-empty"])
    obj = obj_of(out)
    # v 为 null/空串的被隐藏（共 3 个），v="x" 这条要留着
    kept = [r for r in obj if r.get("v") == "x"]
    hidden_ok = all("v" not in r for r in obj if r.get("v") != "x")
    return (rc == 0 and hidden_ok and len(kept) == 1 and "隐藏 3" in out,
            f"{obj} | {out.splitlines()[0]}")


def d7():
    p = write("d7.json", json.dumps(RECORDS, ensure_ascii=False))
    rc, out, _ = run([p, "--fields", "id,name"])
    obj = obj_of(out)
    return (rc == 0 and all(set(r) == {"id", "name"} for r in obj), str(obj)[:160])


def d8():
    p = write("d8.json", json.dumps({"a": None, "b": "", "c": 0}, ensure_ascii=False))
    rc, out, _ = run([p, "--hide-empty"])
    obj = obj_of(out)
    return (rc == 0 and obj == {"c": 0}, json.dumps(obj))


def d9():
    p = write("d9.json", json.dumps(RECORDS, ensure_ascii=False))
    out_csv = os.path.join(WORK, "d9.csv")
    if os.path.exists(out_csv):
        os.remove(out_csv)
    rc, out, _ = run([p, "-o", out_csv.replace(".csv", ".json"), "--csv"])
    if rc != 0:
        return False, out[:200]
    got = out_csv
    if not os.path.exists(got):
        return False, f"没生成 {got}；输出：{out[-200:]}"
    raw = open(got, "rb").read()
    text = raw.decode("utf-8-sig")
    return (text.startswith("id,name,v") or text.startswith("id,name,v\r\n"), text[:80])


def d10():
    p = write("d10.json", '{"a":1,"b":2}')
    rc, out, _ = run([p, "--csv"])
    return (rc == 0 and "[跳过]" in out and "CSV" in out, out[-200:])


def d11():
    data = {"data": [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]}
    p = write("d11.json", json.dumps(data))
    rc, out, _ = run([p, "--query", "$.data[*].id"])
    obj = obj_of(out)
    return (rc == 0 and [m["value"] for m in obj] == [1, 2], json.dumps(obj)[:200])


def d12():
    data = [{"id": 1, "st": "正常"}, {"id": 2, "st": "异常"}, {"id": 3, "st": "正常"}]
    p = write("d12.json", json.dumps(data, ensure_ascii=False))
    rc, out, _ = run([p, "--query", "$[?(@.st=='正常')].id"])
    obj = obj_of(out)
    return (rc == 0 and [m["value"] for m in obj] == [1, 3], json.dumps(obj, ensure_ascii=False)[:200])


def d13():
    p = write("d13.json", '{"a":{"b":[1,2]}}')
    rc, out, _ = run([p, "--query", "$.nope"])
    obj = obj_of(out)
    return (rc == 0 and obj == [] and "命中 0" in out, out[:200])


def d14():
    p = write("d14.json", '{"a":1}')
    rc, out, _ = run([p, "--query", "$.a[?("])
    return (rc == 1 and "[FAIL]" in out, f"rc={rc} {out[:200]}")


def d15():
    p = write("d15.json", json.dumps(RECORDS))
    rc, out, _ = run([p, "--dedup", "--hide-empty", "--query", "$[*].id"])
    obj = obj_of(out)
    return (rc == 0 and len(obj) == 3, json.dumps(obj)[:200])


# ---------------------------------------------------------------- E diff
def e1():
    a = write("e1a.json", '{"a":1,"b":{"c":2}}')
    b_ = write("e1b.json", '{"a":1,"b":{"c":3},"d":4}')
    rc, out, _ = run(["--diff", a, b_])
    return (rc == 0 and "$.b.c" in out and "$.d" in out, out[:300])


def e2():
    a = write("e2a.json", '[{"id":1,"v":"a"},{"id":2,"v":"b"}]')
    b_ = write("e2b.json", '[{"id":1,"v":"a"},{"id":2,"v":"c"}]')
    rc, out, _ = run(["--diff", a, b_, "--diff-key", "id"])
    # 按主键对齐后路径用 [id=2] 标记（界面可一键转成 $[?(@.id==2)]）
    return (rc == 0 and "[id=2].v" in out and '"b" → "c"' in out.replace("->", "→"),
            out[:300])


def e3():
    a = write("e3a.json", '{"a":1}')
    rc, out, _ = run(["--diff", a, os.path.join(WORK, "nope.json")])
    return (rc == 1 and "[FAIL]" in out, f"rc={rc} {out[:200]}")


def e4():
    a = write("e4a.json", '{"a":1}')
    b_ = write("e4b.json", '{"a":1}')
    rc, out, _ = run(["--diff", a, b_])
    return (rc == 0 and ("无差异" in out or "0 条变更" in out), out[:200])


# ---------------------------------------------------------------- F 文件 IO
def f1():
    rc, out, _ = run(["-"], '{"管道":1}'.encode())
    return (rc == 0 and '"管道": 1' in out, out[:200])


def f2():
    target = os.path.join(WORK, "f2.out.json")
    if os.path.exists(target):
        os.remove(target)
    rc, out, _ = run(["-", "-o", target], '{"a":[1]}'.encode())
    return (rc == 0 and os.path.exists(target) and json.load(open(target, encoding="utf-8")) == {"a": [1]},
            f"rc={rc} exists={os.path.exists(target)}")


def f3():
    d = os.path.join(WORK, "f3dir")
    os.makedirs(d, exist_ok=True)
    rc, out, _ = run(["-", "-o", d + os.sep], '{"a":1}'.encode())
    return (rc == 2 and "不能是目录" in out + _, f"rc={rc} {out[:200]}")


def f4():
    a = write("f4a.json", '{"a":1}')
    b_ = write("f4b.json", '{"b":2}')
    d = os.path.join(WORK, "f4out")
    os.makedirs(d, exist_ok=True)
    rc, out, _ = run([a, b_, "-o", d])
    files = sorted(os.listdir(d))
    return (rc == 0 and len(files) == 2 and all(f.endswith("_格式化.json") for f in files), str(files))


def f5():
    a = write("f5a.json", '{"a":1}')
    b_ = write("f5b.json", '{"b":2}')
    rc, out, _ = run([a, b_, "-o", os.path.join(WORK, "f5out.json")])
    return (rc == 2 and "必须是" in out + _, f"rc={rc} {out[:200]}")


def f6():
    write("f6_1.json", '{"a":1}')
    write("f6_2.json", '{"a":2}')
    rc, out, _ = run([os.path.join(WORK, "f6_*.json")])
    return (rc == 0 and out.count("[OK]") == 2, out[:300])


def f7():
    rc, out, _ = run([os.path.join(WORK, "missing.json")])
    return (rc == 1 and "[FAIL]" in out, f"rc={rc} {out[:160]}")


def f8():
    rc, out, _ = run([WORK])
    return (rc == 1 and "[FAIL]" in out, f"rc={rc} {out[:160]}")


def f9():
    target = os.path.join(WORK, "nodir", "x.json")
    p = write("f9.json", '{"a":1}')
    rc, out, _ = run([p, "-o", target])
    return (rc == 1 and "[FAIL]" in out, f"rc={rc} {out[:200]}")


def f10():
    d = os.path.join(WORK, "新建 目录")
    if os.path.exists(d):
        shutil.rmtree(d)
    p = write("f10.json", '{"a":1}')
    rc, out, _ = run([p, "-o", d + os.sep])
    return (rc == 0 and os.path.isdir(d) and os.listdir(d), f"rc={rc} {out[:200]}")


def f11():
    p = write("中文 名(1).json", '{"a":1}')
    rc, out, _ = run([p])
    return (rc == 0 and '"a": 1' in out, out[:160])


def f12():
    # 管道 + --check 不应输出正文
    rc, out, _ = run(["-", "--check"], '{"a":1}'.encode())
    return (rc == 0 and '"a"' not in out, out[:160])


# ---------------------------------------------------------------- G 边界
def g1():
    p = write("g1.json", "")
    rc, out, _ = run([p])
    return (rc == 1 and "为空" in out, f"rc={rc} {out[:160]}")


def g2():
    p = write("g2.json", " \n\t\r\n ")
    rc, out, _ = run([p])
    return (rc == 1 and "为空" in out, f"rc={rc} {out[:160]}")


def g3():
    outs = []
    for i, (text, expect) in enumerate([("null", None), ("123", 123), ('"str"', "str"), ("true", True)]):
        p = write(f"g3_{i}.json", text)
        rc, out, _ = run([p])
        if rc != 0:
            return False, f"{text} rc={rc} {out[:120]}"
        try:
            got = obj_of(out)
        except Exception as exc:  # noqa: BLE001
            return False, f"{text} 输出解析失败 {exc}: {out[:120]}"
        outs.append((text, got, expect))
    return (all(g == e for _, g, e in outs), str(outs))


def g4():
    depth = 800
    p = write("g4.json", "[" * depth + "1" + "]" * depth)
    rc, out, _ = run([p])
    return (rc == 0, f"rc={rc} {out[:200]}")


def g5():
    depth = 950
    p = write("g5.json", "[" * depth + "1" + "]" * depth)
    rc, out, _ = run([p])
    return (rc == 1 and "嵌套层级过深" in out, f"rc={rc} {out[:200]}")


def g6():
    depth = 5000
    p = write("g6.json", "[" * depth + "1" + "]" * depth)
    rc, out, _ = run([p])
    return (rc == 1, f"rc={rc} {out[:160]}")


def g7():
    data = [{"id": i, "name": f"n{i}", "ok": i % 2 == 0} for i in range(200000)]
    p = write("g7.json", json.dumps(data, ensure_ascii=False))
    t0 = time.time()
    rc, out, _ = run([p, "-o", os.path.join(WORK, "g7.out.json")])
    cost = time.time() - t0
    return (rc == 0 and cost < 30, f"rc={rc} 耗时 {cost:.1f}s")


def g8():
    p = write("g8.json", '{"a":1,"a":2,"b":{"c":1,"c":2}}')
    rc, out, _ = run([p])
    return (rc == 0 and "重复键" in out, out.splitlines()[0])


def g9():
    p = write("g9.bin", b'\xef\xbb\xbf{"a":1}\x00\x00')
    rc, out, _ = run([p])
    return (True, f"rc={rc} {out[:120]}")


def g10():
    # 100 万字符的单行字符串
    text = '{"s":"' + "x" * 1_000_000 + '"}'
    p = write("g10.json", text)
    t0 = time.time()
    rc, out, _ = run([p, "-o", os.path.join(WORK, "g10.out.json")])
    return (rc == 0 and time.time() - t0 < 20, f"rc={rc} {time.time()-t0:.1f}s")


def g11():
    # 键名含引号 / 换行，查询路径格式化
    p = write("g11.json", '{"a\\"b":{"c\\nd":1}}')
    rc, out, _ = run([p, "--query", "$['a\"b']['c\\nd']"])
    return (rc == 0 and "命中 1" in out, f"rc={rc} {out[-200:]}")


def g12():
    # 空数组 / 空对象
    p = write("g12.json", '{"a":[],"b":{}}')
    rc, out, _ = run([p])
    return (rc == 0 and obj_of(out) == {"a": [], "b": {}}, out[:160])


def main():
    case("D1 去重（整条内容）", d1)
    case("D2 去重（主键 id）", d2)
    case("D3 去重保留末条", d3)
    case("D4 去重（多主键）", d4)
    case("D5 去重（包裹结构回写）", d5)
    case("D6 隐藏 null/空串", d6)
    case("D7 字段筛选", d7)
    case("D8 隐藏空值（顶层对象）", d8)
    case("D9 导出 CSV（UTF-8-SIG）", d9)
    case("D10 非记录集导出 CSV 应跳过", d10)
    case("D11 查询取值", d11)
    case("D12 查询过滤（中文值）", d12)
    case("D13 查询无命中", d13)
    case("D14 查询语法错误", d14)
    case("D15 去重+隐藏+查询组合", d15)

    case("E1 结构化对比", e1)
    case("E2 对比按主键对齐", e2)
    case("E3 对比缺文件", e3)
    case("E4 无差异", e4)

    case("F1 管道输入", f1)
    case("F2 管道 + -o 文件", f2)
    case("F3 管道 + -o 目录应报错", f3)
    case("F4 多文件输出到目录", f4)
    case("F5 多文件 + -o 文件应报错", f5)
    case("F6 通配符展开", f6)
    case("F7 文件不存在", f7)
    case("F8 目录当输入", f8)
    case("F9 输出目录不存在", f9)
    case("F10 -o 带分隔符自动建目录", f10)
    case("F11 中文带空格文件名", f11)
    case("F12 管道 + --check", f12)

    case("G1 空文件", g1)
    case("G2 纯空白", g2)
    case("G3 顶层标量", g3)
    case("G4 800 层嵌套", g4)
    case("G5 950 层应拒绝", g5)
    case("G6 5000 层不崩溃", g6)
    case("G7 20 万条性能", g7)
    case("G8 重复键提示", g8)
    case("G9 BOM + 尾部 NUL", g9)
    case("G10 百万字符字符串", g10)
    case("G11 特殊键名查询", g11)
    case("G12 空数组/空对象", g12)

    bad = [r for r in results if not r[1]]
    print(f"\n合计 {len(results)}，失败 {len(bad)}")
    for name, _, detail in bad:
        print(" -", name, "|", detail)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
