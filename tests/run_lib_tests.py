"""库层边界测试：转换 / CSV / JSONPath / 对比 / 修复。"""
import csv
import io
import json
import os
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from json_convert import csv_to_records, to_xml, to_yaml  # noqa: E402
from json_diff import diff, guess_key, text_diff  # noqa: E402
from json_path import PathSyntaxError, find, values  # noqa: E402
from json_repair import diagnose_and_repair  # noqa: E402
import yaml  # noqa: E402

results = []


def case(name, fn):
    try:
        ok, detail = fn()
    except Exception as exc:  # noqa: BLE001
        ok, detail = False, f"{type(exc).__name__}: {exc}"
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  <-- " + detail))


# ---------------------------------------------------------------- YAML
YAML_CASES = {
    "布尔样字符串": {"a": "true", "b": "false", "c": "yes", "d": "no", "e": "on", "f": "off"},
    "空与null样": {"a": "", "b": "null", "c": "~", "d": "None"},
    "数字样": {"a": "123", "b": "1.5", "c": "1e3", "d": "0123", "e": "0x10", "f": "-7"},
    "结构字符": {"a": "a: b", "b": "- x", "c": "#tag", "d": "{x}", "e": "[y]", "f": "@v", "g": "*h", "h": "&i", "i": "!j"},
    "空白": {"a": " x", "b": "x ", "c": "\tx", "d": "line\nbreak", "e": "\n"},
    "引号": {"a": 'he said "hi"', "b": "it's", "c": "\\"},
    "中文与emoji": {"名": "中文😀测试", "emoji": "🎯"},
    "长字符串": {"a": "x" * 500, "b": "词" * 200},
    "特殊键": {"a b": 1, "a:b": 2, "": 3, "1": 4, "-x": 5, "中文键": 6},
    "嵌套": {"a": [{"b": [1, 2, {"c": None}]}]},
    "标量根": [1, "x", True, None],
}


def y(name, obj):
    def _():
        text = to_yaml(obj)
        back = yaml.safe_load(text)
        return (back == obj, f"往返不一致\n{text[:300]}\n---\n{back!r}")
    return _


# ---------------------------------------------------------------- XML
XML_CASES = {
    "普通": {"a": 1, "b": "x", "c": True, "d": None},
    "数组": {"rows": [{"id": 1}, {"id": 2}]},
    "标量数组": {"xs": [1, 2, 3]},
    "空容器": {"a": [], "b": {}, "c": ""},
    "特殊键": {"a b": 1, "a:b": 2, "": 3, "1x": 4, "-y": 5, "中文": 6},
    "冲突键": {"a b": 1, "a_b": 2, "a-b": 3},
    "转义": {"a": "<x>&y", "b": 'q"z'},
    "控制字符": {"a": "x\u0001y", "b": "\ufffe"},
    "深层": {"a": {"b": {"c": {"d": 1}}}},
    "数组嵌套数组": {"m": [[1, 2], [3]]},
}


def x(name, obj):
    def _():
        text = to_xml(obj)
        root = ET.fromstring(text)
        # 根下键集合应覆盖所有合法键
        tags = [c.tag for c in root]
        expect = len(obj) if isinstance(obj, dict) else 1
        return (len(tags) == expect, f"子元素 {tags} 期望 {expect}\n{text[:300]}")
    return _


def x_array_root():
    text = to_xml([1, 2, 3])
    root = ET.fromstring(text)
    return (root.tag == "root" and [c.tag for c in root] == ["item"] * 3, text[:200])


def x_scalar_root():
    text = to_xml("hello")
    root = ET.fromstring(text)
    return (root.text == "hello", text)


def x_roundtrip_text():
    obj = {"a": "<&>", "b": "中文", "c": "x\ny"}
    root = ET.fromstring(to_xml(obj))
    got = {c.tag: c.text or "" for c in root}
    return (got["a"] == "<&>" and got["b"] == "中文" and got["c"] == "x\ny", str(got))


def x_float():
    text = to_xml({"v": 1.0, "w": 1e20, "z": 0.1})
    root = ET.fromstring(text)
    got = {c.tag: c.text for c in root}
    return (got["v"] == "1" and got["z"] == "0.1", str(got))


# ---------------------------------------------------------------- CSV
def csv_case(name, text, check):
    def _():
        recs = csv_to_records(text)
        return check(recs)
    return _


def c_csv_basic():
    recs = csv_to_records("id,name\n1,张三\n2,李四\n")
    return (recs == [{"id": 1, "name": "张三"}, {"id": 2, "name": "李四"}], str(recs))


def c_csv_quotes():
    text = 'id,note\n1,"a,b"\n2,"line1\nline2"\n3,"he said ""hi"""\n'
    recs = csv_to_records(text)
    return (recs[0]["note"] == "a,b" and recs[1]["note"] == "line1\nline2"
            and recs[2]["note"] == 'he said "hi"', str(recs))


def c_csv_bom():
    recs = csv_to_records("\ufeffid,name\n1,a\n")
    return (list(recs[0]) == ["id", "name"], str(recs))


def c_csv_dup_header():
    recs = csv_to_records("id,id,name\n1,2,a\n")
    return (list(recs[0]) == ["id", "id_1", "name"], str(recs))


def c_csv_spaces():
    recs = csv_to_records(" id , name \n1,a\n")
    return (list(recs[0]) == ["id", "name"], str(recs))


def c_csv_leading_zero():
    recs = csv_to_records("code,n\n007,1\n")
    return (recs[0]["code"] == "007" and recs[0]["n"] == 1, str(recs))


def c_csv_bool():
    recs = csv_to_records("a,b,c,d\nTRUE,True,FALSE,false\n")
    return (recs[0]["b"] is True and recs[0]["d"] is False, str(recs))


def c_csv_empty():
    try:
        csv_to_records("")
    except ValueError as exc:
        return ("表头" in str(exc), str(exc))
    return (False, "空 CSV 未报错")


def c_csv_header_only():
    try:
        csv_to_records("a,b\n")
    except ValueError as exc:
        return ("数据" in str(exc), str(exc))
    return (False, "只有表头未报错")


def c_csv_uneven():
    recs = csv_to_records("a,b\n1,2,3\n4\n")
    return (recs[0] == {"a": 1, "b": 2} and recs[1] == {"a": 4, "b": ""}, str(recs))


def c_csv_crlf():
    recs = csv_to_records("a,b\r\n1,2\r\n")
    return (recs == [{"a": 1, "b": 2}], str(recs))


def c_csv_blank_lines():
    recs = csv_to_records("a,b\n\n1,2\n\n")
    return (recs == [{"a": 1, "b": 2}], str(recs))


def c_csv_pathological():
    # 10 万行性能
    import time
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "name", "v"])
    for i in range(100000):
        w.writerow([i, f"n{i}", i * 1.5])
    t0 = time.time()
    recs = csv_to_records(buf.getvalue())
    cost = time.time() - t0
    return (len(recs) == 100000 and cost < 15, f"{len(recs)} 行 {cost:.1f}s")


# ---------------------------------------------------------------- JSONPath
OBJ = {
    "store": {
        "book": [
            {"title": "A", "price": 8, "tags": ["x"]},
            {"title": "B", "price": 12, "tags": []},
            {"title": "C", "price": 20},
        ],
        "bike": {"price": 100},
    },
    "空": None,
    "空格 键": {"a.b": 1},
}


def p(name, fn):
    def _():
        ok, detail = fn()
        return ok, detail
    return _


def p_basic():
    got = values(OBJ, "$.store.book[*].title")[0]
    return (got == ["A", "B", "C"], str(got))


def p_index():
    return (values(OBJ, "$.store.book[-1].title")[0] == ["C"], "")


def p_slice():
    got = values(OBJ, "$.store.book[0:2].price")[0]
    return (got == [8, 12], str(got))


def p_slice_step():
    got = values(OBJ, "$.store.book[::2].title")[0]
    return (got == ["A", "C"], str(got))


def p_slice_zero():
    try:
        got = values(OBJ, "$.store.book[::0]")[0]
    except Exception as exc:  # noqa: BLE001
        return (True, f"报错（可接受）：{type(exc).__name__}: {exc}")
    return (False, f"步长 0 被静默当成 1，返回 {len(got)} 项")


def p_recurse():
    got = values(OBJ, "$..price")[0]
    return (got == [8, 12, 20, 100], str(got))


def p_filter_gt():
    got = values(OBJ, "$.store.book[?(@.price>10)].title")[0]
    return (got == ["B", "C"], str(got))


def p_filter_and():
    got = values(OBJ, "$.store.book[?(@.price>10 && @.price<20)].title")[0]
    return (got == ["B"], str(got))


def p_filter_or():
    got = values(OBJ, "$.store.book[?(@.price<10 || @.price>=20)].title")[0]
    return (got == ["A", "C"], str(got))


def p_filter_exists():
    got = values(OBJ, "$.store.book[?(@.tags)].title")[0]
    return (got == ["A", "B"], str(got))


def p_filter_not():
    got = values(OBJ, "$.store.book[?(!@.tags)].title")[0]
    return (got == ["C"], str(got))


def p_filter_null():
    got = values(OBJ, "$[?(@.x==null)]")
    return (got[0] == [], f"{got[0][:3]}")


def p_keys():
    got = values(OBJ, "$['空格 键']['a.b']")
    return (got[0] == [1], str(got[0]))


def p_multi_keys():
    obj = {"a": 1, "b": 2, "c": 3}
    got = values(obj, "$['a','c']")[0]
    return (got == [1, 3], str(got))


def p_root():
    return (values(OBJ, "$")[0] == [OBJ], "")


def p_wild_dict():
    got = values({"a": 1, "b": 2}, "$.*")[0]
    return (got == [1, 2], str(got))


def p_no_match():
    return (values(OBJ, "$.nope.deep")[0] == [], "")


def p_limit():
    data = list(range(100))
    got, trunc = find(data, "$[*]", limit=10)
    return (len(got) == 10 and trunc, f"{len(got)} {trunc}")


def p_limit_zero():
    data = list(range(100))
    got, trunc = find(data, "$[*]", limit=0)
    return (len(got) == 100 and not trunc, f"{len(got)} {trunc}")


def bad_path(name, expr, kw):
    def _():
        try:
            find(OBJ, expr)
        except PathSyntaxError as exc:
            return (kw in str(exc), f"信息：{exc}")
        except Exception as exc:  # noqa: BLE001
            return (False, f"抛了非 PathSyntaxError：{type(exc).__name__}: {exc}")
        return (False, "没有报错")
    return _


def p_compare_types():
    obj = {"rows": [{"v": 1}, {"v": "1"}, {"v": True}, {"v": None}]}
    got = values(obj, "$.rows[?(@.v==1)]")[0]
    return (len(got) == 2, f"匹配 {len(got)} 条（1 与 \"1\"）")


def p_unicode_filter():
    obj = {"rows": [{"名": "张三"}, {"名": "李四"}]}
    got = values(obj, "$.rows[?(@.名=='张三')].名")[0]
    return (got == ["张三"], str(got))


# ---------------------------------------------------------------- diff
def d_types():
    changes, _ = diff({"a": 1}, {"a": True})
    return (len(changes) == 1 and changes[0].kind != "same", str(changes))


def d_add_remove():
    changes, _ = diff({"a": 1}, {"b": 2})
    paths = sorted(c.path for c in changes)
    return (paths == ["$.a", "$.b"], str(paths))


def d_array_grow():
    changes, _ = diff([1, 2], [1, 2, 3])
    return (len(changes) == 1 and changes[0].path == "$[2]", str([c.path for c in changes]))


def d_array_shrink():
    changes, _ = diff([1, 2, 3], [1])
    return (len(changes) == 2, str([c.path for c in changes]))


def d_key_align():
    a = [{"id": 1, "v": "x"}, {"id": 2, "v": "y"}]
    b = [{"id": 2, "v": "y"}, {"id": 1, "v": "z"}]
    changes, _ = diff(a, b, array_key="id")
    return (len(changes) == 1 and changes[0].path == "$[id=1].v", str([c.path for c in changes]))


def d_key_missing():
    a = [{"id": 1}, {"v": 2}]
    b = [{"id": 1}, {"v": 3}]
    changes, _ = diff(a, b, array_key="id")
    return (len(changes) >= 1, str([c.path for c in changes]))


def d_guess_key():
    a = [{"id": 1}, {"id": 2}]
    b = [{"id": 1}, {"id": 2}]
    return (guess_key(a, b) == "id", str(guess_key(a, b)))


def d_text_diff():
    changes, trunc = text_diff('{"a":1}\n', '{"a":2}\n')
    return (len(changes) >= 1, str([c.path for c in changes]))


def d_deep():
    a = {"a": {"b": {"c": [1, {"d": 1}]}}}
    b = {"a": {"b": {"c": [1, {"d": 2}]}}}
    changes, _ = diff(a, b)
    return (changes and changes[0].path == "$.a.b.c[1].d", str([c.path for c in changes]))


def d_nonfinite():
    changes, _ = diff({"a": float("inf")}, {"a": None})
    return (len(changes) == 1, str([c.path for c in changes]))


# ---------------------------------------------------------------- repair
def r_mixed():
    text = """{
      // 配置
      name: 'demo',
      list: [1, 2, 3,],
      nested: {a: 1, b: [2, 3},
    }"""
    res = diagnose_and_repair(text)
    return (res["ok"] and res["obj"]["name"] == "demo" and len(res["issues"]) >= 3,
            f"ok={res['ok']} issues={[(i.kind, i.fixed) for i in res['issues']]}")


def r_unfixable():
    res = diagnose_and_repair('{"a" 1}')
    return (not res["ok"] and any(not i.fixed for i in res["issues"]),
            f"ok={res['ok']} {[(i.kind, i.fixed) for i in res['issues']]}")


def r_extra_bracket():
    res = diagnose_and_repair('{"a":1}}')
    return (res["ok"], f"ok={res['ok']} {[(i.kind, i.fixed) for i in res['issues']]}")


def r_comment_only():
    res = diagnose_and_repair('{"a":1 /* c */ }')
    return (res["ok"] and res["obj"] == {"a": 1}, str(res["obj"]))


def r_unclosed_string():
    res = diagnose_and_repair('{"a":"未闭合}')
    return (True, f"ok={res['ok']} obj={res['obj']!r} issues={[(i.kind, i.fixed) for i in res['issues']]}")


def r_big():
    import time
    body = ",".join(f'"k{i}":{i}' for i in range(20000))
    text = "{" + body + ",}"
    t0 = time.time()
    res = diagnose_and_repair(text)
    return (res["ok"] and time.time() - t0 < 20, f"{time.time()-t0:.1f}s")


def main():
    for name, obj in YAML_CASES.items():
        case("Y " + name, y(name, obj))
    for name, obj in XML_CASES.items():
        case("X " + name, x(name, obj))
    case("X 数组根", x_array_root)
    case("X 标量根", x_scalar_root)
    case("X 文本往返", x_roundtrip_text)
    case("X 浮点", x_float)

    case("C CSV 基本", c_csv_basic)
    case("C CSV 引号/逗号/换行", c_csv_quotes)
    case("C CSV BOM", c_csv_bom)
    case("C CSV 重名表头", c_csv_dup_header)
    case("C CSV 表头空格", c_csv_spaces)
    case("C CSV 前导零", c_csv_leading_zero)
    case("C CSV 布尔", c_csv_bool)
    case("C CSV 空文件", c_csv_empty)
    case("C CSV 只有表头", c_csv_header_only)
    case("C CSV 列数不齐", c_csv_uneven)
    case("C CSV CRLF", c_csv_crlf)
    case("C CSV 空行", c_csv_blank_lines)
    case("C CSV 10 万行性能", c_csv_pathological)

    case("P 取值", p_basic)
    case("P 负下标", p_index)
    case("P 切片", p_slice)
    case("P 切片步长", p_slice_step)
    case("P 切片步长 0", p_slice_zero)
    case("P 递归", p_recurse)
    case("P 过滤 >", p_filter_gt)
    case("P 过滤 &&", p_filter_and)
    case("P 过滤 ||", p_filter_or)
    case("P 过滤 存在性", p_filter_exists)
    case("P 过滤 取反", p_filter_not)
    case("P 过滤 null", p_filter_null)
    case("P 引号键", p_keys)
    case("P 多键", p_multi_keys)
    case("P 根节点", p_root)
    case("P 字典通配", p_wild_dict)
    case("P 无命中", p_no_match)
    case("P 截断标记", p_limit)
    case("P limit=0 不限", p_limit_zero)
    case("P 语法：空表达式", bad_path("空", "", "请输入"))
    case("P 语法：不以 $ 开头", bad_path("x", "a.b", "要以 $"))
    case("P 语法：未闭合", bad_path("x", "$[1", "闭合"))
    case("P 语法：单等号", bad_path("x", "$[?(@.a=1)]", ""))
    case("P 语法：空方括号", bad_path("x", "$[]", "空方括号"))
    case("P 语法：切片非整数", bad_path("x", "$[a:b]", "整数"))
    case("P 类型比较", p_compare_types)
    case("P 中文过滤", p_unicode_filter)

    case("D 类型变化", d_types)
    case("D 增删键", d_add_remove)
    case("D 数组变长", d_array_grow)
    case("D 数组变短", d_array_shrink)
    case("D 主键对齐", d_key_align)
    case("D 主键缺失", d_key_missing)
    case("D 猜主键", d_guess_key)
    case("D 文本对比", d_text_diff)
    case("D 深层路径", d_deep)
    case("D 非有限数", d_nonfinite)

    case("R 混合修复", r_mixed)
    case("R 无法修复", r_unfixable)
    case("R 多余括号", r_extra_bracket)
    case("R 注释", r_comment_only)
    case("R 未闭合字符串", r_unclosed_string)
    case("R 2 万字段性能", r_big)

    bad = [r for r in results if not r[1]]
    print(f"\n合计 {len(results)}，失败 {len(bad)}")
    for name, _, detail in bad:
        print(" -", name, "|", detail)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
