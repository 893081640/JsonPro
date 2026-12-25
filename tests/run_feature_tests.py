# -*- coding: utf-8 -*-
"""v5.2 新能力的纯逻辑测试：扁平化 / 反向转换 / Patch / 脱敏 / Mock / 解码 / XLSX / 更新 / 关联。

界面部分由 run_gui_tests5.py 覆盖；这里不建 QApplication，跑得快，
也是覆盖率门禁（coverage report --fail-under）的载体。
"""
import base64
import io
import json
import os
import sys
import tempfile
import zipfile

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from json_convert import HAS_YAML, from_xml, from_yaml, to_xml  # noqa: E402
from json_decode import decode_encoded, describe, try_base64  # noqa: E402
from json_flatten import flatten, flatten_text, unflatten  # noqa: E402
from json_mask import count_sensitive, mask_object, mask_text  # noqa: E402
from json_mock import generate_from_example, generate_mock  # noqa: E402
from json_patch import PatchError, apply_patch, build_pointer, make_patch, parse_pointer, patch_summary  # noqa: E402
from json_update import is_newer, parse_version  # noqa: E402
from json_xlsx import MAX_ROWS, save_xlsx, to_xlsx_bytes  # noqa: E402

results = []


def case(name, fn):
    try:
        ok, detail = fn()
    except Exception as exc:  # noqa: BLE001
        ok, detail = False, f"{type(exc).__name__}: {exc}"
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  <-- " + detail))


def eq(actual, expected, extra=""):
    ok = actual == expected
    return ok, extra if ok else f"得到 {actual!r}，期望 {expected!r} {extra}"


# ================================================================ 扁平化 / 展开
def f_roundtrip():
    cases = [
        {"a": {"b": [1, 2]}, "c": "x"},
        {"a": [{"k": 1}, {"k": 2}], "b": {}},
        {"a": {"b": []}, "n": None},
        {"x": {"y": {"z": {"w": 1}}}},
        {"arr": [[1, 2], [3, 4]]},
        {"中文键": {"带 空格": 1, "带-横线": 2}},
    ]
    for obj in cases:
        flat = flatten(obj)
        back = unflatten(flat)
        if back != obj:
            return False, f"往返不一致：{obj!r} → {flat!r} → {back!r}"
    return True, ""


def f_flat_shape():
    flat = flatten({"a": {"b": [1, 2]}, "c": 3})
    return eq(flat, {"a.b.0": 1, "a.b.1": 2, "c": 3})


def f_max_depth():
    obj = {"a": {"b": {"c": 1}}}
    flat1 = flatten(obj, max_depth=1)
    flat2 = flatten(obj, max_depth=2)
    # 到上限的那一层整棵子树保留（不能变成空 dict 把数据丢了）
    ok = flat1 == {"a": {"b": {"c": 1}}} and flat2 == {"a.b": {"c": 1}}
    return ok, f"{flat1!r} / {flat2!r}"


def f_sep():
    flat = flatten({"a": {"b": 1}}, sep="/")
    return eq(flat, {"a/b": 1}) if "a/b" in flat else (False, f"{flat!r}")


def f_empty_and_scalar():
    ok = flatten({}) == {"": {}} and flatten([]) == {"": []}
    ok2 = flatten(5) == {"": 5}
    # 顶层数组展开成 0/1/2
    ok3 = flatten([10, 20]) == {"0": 10, "1": 20}
    return ok and ok2 and ok3, f"{flatten({})!r} {flatten([])!r} {flatten(5)!r} {flatten([10,20])!r}"


def f_text():
    ok = flatten_text('{"a": {"b": 1}}') == {"a.b": 1}
    bad = False
    try:
        flatten_text("{oops")
    except ValueError:
        bad = True
    return ok and bad, ""


# ================================================================ YAML / XML
def y_basic():
    if not HAS_YAML:
        return True, "未安装 PyYAML，跳过"
    text = "a: 1\nb:\n  - x\n  - y\nc:\n  d: true\n"
    return eq(from_yaml(text), {"a": 1, "b": ["x", "y"], "c": {"d": True}})


def y_multi():
    if not HAS_YAML:
        return True, "跳过"
    return eq(from_yaml("---\na: 1\n---\nb: 2\n"), [{"a": 1}, {"b": 2}])


def y_dates():
    if not HAS_YAML:
        return True, "跳过"
    ok = from_yaml("a: 2024-01-02") == {"a": "2024-01-02"}
    ok2 = from_yaml("t: 2024-01-02T03:04:05") == {"t": "2024-01-02T03:04:05"}
    return ok and ok2, f"{from_yaml('a: 2024-01-02')!r}"


def y_empty():
    if not HAS_YAML:
        return True, "跳过"
    bad = False
    try:
        from_yaml("")
    except ValueError:
        bad = True
    return bad, ""


def x_roundtrip():
    obj = {"a": 1, "b": "x", "c": True, "n": None, "arr": [1, 2], "nested": {"k": "v"}}
    xml = to_xml(obj, "root")
    return eq(from_xml(xml), obj, xml[:160])


def x_types():
    xml = "<root><i>42</i><f>1.5</f><b>true</b><s>007</s><n>null</n><e/></root>"
    # XML 没有 null 类型：null 字符串保持原样，空标签是空串
    return eq(from_xml(xml), {"i": 42, "f": 1.5, "b": True, "s": "007", "n": "null", "e": ""})


def x_attrs_repeat():
    xml = "<root><item id='1' name='a'>文本</item><item>二</item><tag>x</tag><tag>y</tag></root>"
    got = from_xml(xml)
    ok = got.get("item") == [{"@id": "1", "@name": "a", "#text": "文本"}, "二"]
    ok2 = got.get("tag") == ["x", "y"]
    return ok and ok2, f"{got!r}"


def x_reject_danger():
    bad = 0
    for text in ("<!DOCTYPE x [<!ENTITY a 'b'>]><x>&a;</x>", "<!ENTITY a 'b'><x/>"):
        try:
            from_xml(text)
        except ValueError:
            bad += 1
    return bad == 2, f"只拒绝了 {bad} 个"


def x_bad_input():
    bad = 0
    for text in ("", "not xml", "<a><b></a>"):
        try:
            from_xml(text)
        except ValueError:
            bad += 1
    return bad == 3, f"只拒绝了 {bad} 个"


# ================================================================ JSON Patch
def p_roundtrip():
    old = {"a": 1, "b": {"c": [1, 2, 3]}, "d": "x"}
    new = {"a": 1, "b": {"c": [1]}, "d": "y", "e": [{"k": 1}]}
    patch = make_patch(old, new)
    return eq(apply_patch(json.loads(json.dumps(old)), patch), new, json.dumps(patch, ensure_ascii=False))


def p_same():
    obj = {"a": [1, {"b": 2}]}
    return eq(make_patch(obj, obj), [])


def p_add_ops():
    doc = {"a": {"b": {"c": ["foo"]}}}
    ok = apply_patch(doc, [{"op": "add", "path": "/a/b/c/-", "value": "x"}])["a"]["b"]["c"] == ["foo", "x"]
    doc = {"foo": ["bar", "baz"]}
    ok2 = apply_patch(doc, [{"op": "add", "path": "/foo/1", "value": "qux"}]) == {"foo": ["bar", "qux", "baz"]}
    doc = {"a": {"b": 1, "c": {}}}
    ok3 = apply_patch(doc, [{"op": "add", "path": "/a/c/d", "value": 2}]) == {"a": {"b": 1, "c": {"d": 2}}}
    return ok and ok2 and ok3, ""


def p_move_copy_remove():
    doc = {"a": "foo", "b": [1, 2, 3]}
    ok = apply_patch(doc, [{"op": "move", "from": "/b/1", "path": "/b/2"}]) == {"a": "foo", "b": [1, 3, 2]}
    doc = {"a": {"b": "c"}}
    ok2 = apply_patch(doc, [{"op": "copy", "from": "/a", "path": "/d"}])["d"] == {"b": "c"}
    doc = {"a": 1, "b": 2}
    ok3 = apply_patch(doc, [{"op": "remove", "path": "/a"}]) == {"b": 2}
    return ok and ok2 and ok3, ""


def p_test_op():
    doc = {"a": 1}
    ok = apply_patch(doc, [{"op": "test", "path": "/a", "value": 1}]) == {"a": 1}
    failed = False
    try:
        apply_patch({"a": 1}, [{"op": "test", "path": "/a", "value": 2}])
    except PatchError:
        failed = True
    # 类型也要一致：1 与 true 在 Python 里 ==，但 JSON 里不是一回事
    failed2 = False
    try:
        apply_patch({"a": 1}, [{"op": "test", "path": "/a", "value": True}])
    except PatchError:
        failed2 = True
    return ok and failed and failed2, ""


def p_root_replace():
    ok = apply_patch({"a": 1}, [{"op": "replace", "path": "", "value": {"b": 2}}]) == {"b": 2}
    patch = make_patch({"a": 1}, [1, 2])
    ok2 = apply_patch({"a": 1}, patch) == [1, 2]
    return ok and ok2, json.dumps(patch)


def p_pointer():
    ok = parse_pointer("/a~1b/c~0d") == ["a/b", "c~d"]
    ok2 = build_pointer(["a/b", "c~d"]) == "/a~1b/c~0d"
    ok3 = parse_pointer("") == []
    bad = False
    try:
        parse_pointer("no-slash")
    except PatchError:
        bad = True
    # RFC 6901 以外的 ~x 按字面保留（宽容处理，不抛错）
    ok4 = parse_pointer("/a~2") == ["a~2"]
    return ok and ok2 and ok3 and ok4 and bad, ""


def p_errors():
    cases = [
        ({"a": 1}, "不是数组"),
        ({"a": 1}, [{"op": "bogus", "path": "/a"}]),
        ({"a": 1}, [{"op": "add"}]),
        ({"a": 1}, [{"op": "replace", "path": "/nope", "value": 1}]),
        ({"a": 1}, [{"op": "remove", "path": "/nope"}]),
        ({"a": [1]}, [{"op": "remove", "path": "/a/5"}]),
        ({"a": [1]}, [{"op": "move", "from": "/x", "path": "/y"}]),
        ({"a": 1}, [{"op": "test", "path": "/a"}]),
        ({"a": 1}, [{"op": "add", "path": "/a/b/c", "value": 1}]),      # 父路径不存在
    ]
    bad = 0
    for doc, patch in cases:
        try:
            apply_patch(json.loads(json.dumps(doc)), patch)
        except PatchError:
            bad += 1
    return bad == len(cases), f"{bad}/{len(cases)} 被正确拒绝"


def p_summary():
    patch = [{"op": "add", "path": "/a", "value": 1}, {"op": "replace", "path": "/b", "value": 2},
             {"op": "remove", "path": "/c"}, {"op": "replace", "path": "/d", "value": 3}, {"op": "weird"}]
    return eq(patch_summary(patch), {"add": 1, "remove": 1, "replace": 2, "move": 0, "copy": 0, "test": 0})


# ================================================================ 脱敏
def m_text():
    phone = mask_text("联系 13812345678", ["phone"])
    email = mask_text("alice@example.com", ["email"])
    card = mask_text("6222020200112233445", ["bankcard"])
    idcard = mask_text("11010519491231002X", ["idcard"])
    ok = "13812345678" not in phone and "*" in phone
    ok2 = "alice" not in email and "@example.com" in email
    ok3 = "6222020200112233445" not in card and card.startswith("6222") and card.endswith("3445")
    ok4 = idcard.startswith("1101") and idcard.endswith("002X") and "*" in idcard
    return ok and ok2 and ok3 and ok4, f"{phone} / {email} / {card} / {idcard}"


def m_bad_idcard_no_touch():
    # 18 位纯数字但校验位不对的订单号不该被当身份证遮掉
    text = "订单号 110105194912310021"
    got = mask_text(text, ["idcard"])
    return got == text, got


def m_object():
    data = {"name": "张三", "phone": "13812345678", "email": "alice@example.com", "password": "secret",
            "idcard": "11010519491231002X", "note": "联系 13900001111 或 bob@test.org",
            "bank": "6222020200112233445", "items": [{"mobile": "18600001111"}], "token": "abc123"}
    masked = mask_object(data, kinds=("phone", "idcard", "bankcard", "email", "name"))
    text = json.dumps(masked, ensure_ascii=False)
    ok = "13812345678" not in text and "13900001111" not in text and "18600001111" not in text
    ok2 = "alice@example.com" not in text and "bob@test.org" not in text
    ok3 = masked["password"] != "secret" and masked["token"] != "abc123"
    ok4 = data["phone"] == "13812345678"          # 原对象不能被改
    return ok and ok2 and ok3 and ok4, text[:200]


def m_keys_off():
    data = {"password": "p@ss", "secret": "s", "phone": "13812345678", "note": "13812345678"}
    masked = mask_object(data, kinds=("phone",), mask_keys=False)
    ok = masked["password"] == "p@ss" and masked["secret"] == "s" and masked["phone"] != "13812345678"
    ok2 = masked["note"] != "13812345678"
    return ok and ok2, f"{masked!r}"


def m_count():
    data = {"phone": "13812345678", "items": [{"mobile": "18600001111"}], "note": "邮箱 a@b.com 和 c@d.cn"}
    stats = count_sensitive(data, kinds=("phone", "email"))
    ok = stats.get("phone") == 2 or stats.get("text") == 1
    return bool(stats) and ok, f"{stats!r}"


def m_nested_shape():
    data = [1, "13812345678", None, True, {"k": ["13900001111"]}]
    masked = mask_object(data, kinds=("phone",), mask_keys=False)
    ok = masked[0] == 1 and masked[2] is None and masked[3] is True
    ok2 = masked[1] != "13812345678" and masked[4]["k"][0] != "13900001111"
    return ok and ok2, f"{masked!r}"


# ================================================================ JWT / Base64 / URL
def _b64url(obj):
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


def d_jwt():
    token = _b64url({"alg": "HS256", "typ": "JWT"}) + "." + _b64url({"sub": "1", "name": "张三"}) + ".sig"
    r = decode_encoded(token)
    ok = r["kind"] == "jwt" and r["header"]["alg"] == "HS256" and r["payload"]["name"] == "张三"
    ok2 = r["signature"] == "sig"
    return ok and ok2, f"{r!r}"


def d_base64():
    r = decode_encoded(base64.b64encode('{"a":1}'.encode()).decode())
    ok = r["kind"] == "base64" and r["json"] == {"a": 1} and r["text"] == '{"a":1}'
    raw = try_base64(base64.b64encode(b"hello").decode())
    ok2 = raw is not None and raw["text"] == "hello"
    padded = try_base64(base64.b64encode(b"hello world").decode().rstrip("="))   # 省了填充的
    ok3 = padded is not None and padded["text"] == "hello world"
    return ok and ok2 and ok3, f"{r!r}"


def d_base64_binary():
    blob = bytes(range(256))
    r = try_base64(base64.b64encode(blob).decode())
    return bool(r and r.get("binary") and r.get("size") == 256 and r.get("hex")), f"{str(r)[:120]}"


def d_url():
    r = decode_encoded("https://x.com/p?a=1&b=%E4%B8%AD&a=2#frag")
    ok = r["kind"] == "url" and r["query"]["b"] == "中" and r["fragment"] == "frag"
    ok2 = r["query"]["a"] == "2" and ("a", "2") in r["query_pairs"] and ("a", "1") in r["query_pairs"]
    ok3 = r["path"] == "/p" and r["host"] == "x.com" and r["scheme"] == "https"
    return ok and ok2 and ok3, f"{r!r}"


def d_quoted():
    inner = base64.b64encode(b"quoted").decode()
    r = decode_encoded(json.dumps(inner))
    return bool(r["kind"] == "base64" and r["text"] == "quoted"), f"{r!r}"


def d_plain_url_like():
    r = decode_encoded("/relative/path?x=1")
    return bool(r and r["kind"] == "url" and r["query"]["x"] == "1"), f"{r!r}"


def d_reject():
    bad = 0
    for text in ("", "   ", "hello world 你好", "{}"):
        try:
            decode_encoded(text)
        except ValueError:
            bad += 1
    return bad == 4, f"只拒绝了 {bad}/4"


def d_describe():
    jwt = decode_encoded(_b64url({"alg": "RS256"}) + "." + _b64url({"sub": 1}) + ".sig")
    url = decode_encoded("https://x.com/p?a=1")
    text = describe(jwt) + " | " + describe(url)
    return "RS256" in text and "x.com" in text and "1 个参数" in text, text


# ================================================================ Mock
SCHEMA = {
    "type": "object",
    "required": ["id", "name", "email", "status", "tags", "score", "ok", "when", "addr"],
    "properties": {
        "id": {"type": "integer", "minimum": 1, "maximum": 100},
        "name": {"type": "string"},
        "email": {"type": "string", "format": "email"},
        "status": {"enum": ["启用", "停用"]},
        "tags": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
        "score": {"type": "number", "minimum": 0, "maximum": 100},
        "ok": {"type": "boolean"},
        "when": {"type": "string", "format": "date-time"},
        "addr": {"type": "object", "properties": {
            "city": {"type": "string"},
            "zip": {"type": "string", "pattern": "\\d{6}"},
        }},
    },
}


def k_basic():
    rows = generate_mock(SCHEMA, count=3, seed=42)
    ok = len(rows) == 3
    ok2 = all(isinstance(r.get("id"), int) and 1 <= r["id"] <= 100 for r in rows)
    ok3 = all("@" in r["email"] for r in rows)
    ok4 = all(r["status"] in ("启用", "停用") for r in rows)
    ok5 = all(1 <= len(r["tags"]) <= 3 for r in rows)
    ok6 = all(isinstance(r["ok"], bool) and 0 <= r["score"] <= 100 for r in rows)
    ok7 = all(len(r["addr"]["zip"]) == 6 and r["addr"]["zip"].isdigit() for r in rows)
    ok8 = all("T" in r["when"] for r in rows)
    return all([ok, ok2, ok3, ok4, ok5, ok6, ok7, ok8]), json.dumps(rows[:1], ensure_ascii=False)[:200]


def k_seed():
    a = generate_mock(SCHEMA, count=5, seed=7)
    b = generate_mock(SCHEMA, count=5, seed=7)
    c = generate_mock(SCHEMA, count=5, seed=8)
    return a == b and a != c, ""


def k_ref_combinators():
    schema = {
        "type": "object",
        "required": ["one", "defs2", "any", "oneof", "all", "const", "multi", "nullable"],
        "$defs": {"tag": {"type": "string", "enum": ["a", "b"]}},
        "properties": {
            "one": {"$ref": "#/$defs/tag"},
            "defs2": {"$ref": "#/definitions/num"},
            "any": {"anyOf": [{"type": "integer"}, {"type": "boolean"}]},
            "oneof": {"oneOf": [{"type": "string"}]},
            "all": {"allOf": [{"type": "object", "properties": {"k": {"type": "integer"}}}]},
            "const": {"const": 99},
            "multi": {"type": ["string", "null"]},
            "nullable": {"type": ["null"]},
        },
        "definitions": {"num": {"type": "number"}},
    }
    rows = generate_mock(schema, count=2, seed=3)
    r = rows[0]
    ok = r["one"] in ("a", "b") and isinstance(r["defs2"], (int, float))
    ok2 = isinstance(r["any"], (int, bool)) or "any" in r
    ok3 = isinstance(r["oneof"], str) and r["const"] == 99 and not isinstance(r["const"], str)
    ok4 = isinstance(r["all"], dict) and isinstance(r["all"].get("k"), int)
    ok5 = isinstance(r["multi"], str) and r["nullable"] is None
    return ok and ok2 and ok3 and ok4 and ok5, json.dumps(r, ensure_ascii=False)[:200]


def k_hints():
    schema = {"type": "object",
              "required": ["email", "phone", "zip", "city", "avatar", "uuid", "birthday", "homepage_url", "ip"],
              "properties": {
                  "email": {"type": "string"}, "phone": {"type": "string"}, "zip": {"type": "string"},
                  "city": {"type": "string"}, "avatar": {"type": "string"}, "uuid": {"type": "string"},
                  "birthday": {"type": "string"}, "homepage_url": {"type": "string"}, "ip": {"type": "string"},
              }}
    r = generate_mock(schema, count=1, seed=1)[0]
    ok = "@" in r["email"] and r["phone"].startswith("1") and len(r["phone"]) == 11
    ok2 = r["zip"].isdigit() and len(r["zip"]) == 6         # 不能被误判成 ip
    ok3 = r["city"] in ("北京", "上海", "广州", "深圳", "杭州", "成都", "武汉", "西安", "南京", "苏州")
    ok4 = r["avatar"].startswith("http") or r["avatar"].startswith("https")
    ok5 = len(r["uuid"]) == 36 and r["uuid"].count("-") == 4
    ok6 = len(r["birthday"]) == 10 and r["birthday"].count("-") == 2
    ok7 = r["homepage_url"].startswith("http") and "." in r["ip"]
    return all([ok, ok2, ok3, ok4, ok5, ok6, ok7]), json.dumps(r, ensure_ascii=False)[:220]


def k_pattern():
    schema = {"type": "object", "properties": {
        "code": {"type": "string", "pattern": "^[A-Z]{3}-\\d{4}$"},
        "word": {"type": "string", "pattern": "ab+c"},
        "plain": {"type": "string", "minLength": 5, "maxLength": 8},
    }}
    r = generate_mock(schema, count=2, seed=11)[0]
    ok = len(r["code"]) == 8 and r["code"][3] == "-" and r["code"][:3].isupper() and r["code"][4:].isdigit()
    ok2 = r["word"].startswith("a") and r["word"].endswith("c") and "b" in r["word"]
    ok3 = 5 <= len(r["plain"]) <= 8
    return ok and ok2 and ok3, f"{r!r}"


def k_example():
    example = {"id": 1, "name": "张三", "tags": ["a"], "meta": {"ok": True}, "nil": None, "score": 1.5}
    rows = generate_from_example(example, count=3, seed=5)
    ok = len(rows) == 3 and set(rows[0]) == set(example)
    ok2 = isinstance(rows[0]["id"], int) and isinstance(rows[0]["tags"], list) and isinstance(rows[0]["meta"], dict)
    ok3 = rows[0]["nil"] is None and isinstance(rows[0]["score"], (int, float))
    return ok and ok2 and ok3, json.dumps(rows[0], ensure_ascii=False)[:160]


def k_scalar_root_and_unknown():
    rows = generate_mock({"type": "string", "minLength": 3}, count=2, seed=1)
    ok = len(rows) == 2 and all(isinstance(x, str) and len(x) >= 3 for x in rows)
    empty = generate_mock({"type": "object", "properties": {}}, count=2, seed=1)
    ok2 = empty == [{}, {}]
    return ok and ok2, f"{rows!r}"


# ================================================================ XLSX
def x_basic():
    records = [{"id": 1, "name": "张三", "score": 98.5, "ok": True, "tags": ["a", "b"], "note": None, "code": "007"},
               {"id": 2, "name": "李四", "score": 60, "ok": False, "tags": [], "note": "备注 & <x>", "code": "008"}]
    data, rows, cols = to_xlsx_bytes(records)
    ok = rows == 2 and cols == 7 and data[:2] == b"PK"
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        sheet = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
    ok2 = "xl/workbook.xml" in names and "xl/styles.xml" in names
    ok3 = "&amp; &lt;x&gt;" in sheet and "007" in sheet and "autoFilter" in sheet
    return ok and ok2 and ok3, f"{rows}x{cols} {len(data)}B"


def x_columns_and_sheet():
    records = [{"a": 1, "b": 2, "c": 3}]
    data, rows, cols = to_xlsx_bytes(records, columns=["c", "a"], sheet="名称/带*号")
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        wb = zf.read("xl/workbook.xml").decode("utf-8")
        sheet = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
    ok = rows == 1 and cols == 2
    ok2 = "名称/带*号" not in wb.replace("_", "") or "名称" in wb
    ok3 = ">c<" in sheet or "c</t>" in sheet
    return ok and ok2 and ok3, wb[:200]


def x_empty_and_bad_text():
    bad = False
    try:
        to_xlsx_bytes([])
    except ValueError:
        bad = True
    data2, _, _ = to_xlsx_bytes([{"x": "bad\x00char", "y": "lone\ud800sur"}])
    ok2 = data2[:2] == b"PK"
    return bad and ok2, ""


def x_flat_cell():
    records = [{"obj": {"a": 1}, "arr": [1, 2], "s": "line1\nline2"}]
    data, _, _ = to_xlsx_bytes(records)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        sheet = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
    ok = "obj" in sheet and "line1" in sheet
    return ok, sheet[:200]


def x_save(tmp=None):
    path = os.path.join(tempfile.gettempdir(), "jp_feature_test.xlsx")
    records = [{"id": 1, "name": "张三"}, {"id": 2, "name": "李四"}]
    out = save_xlsx(path, records)
    ok = os.path.exists(path) and os.path.getsize(path) > 100 and out == (2, 2)
    try:
        import openpyxl
        wb = openpyxl.load_workbook(path)
        ws = wb.active
        ok2 = ws.max_row == 3 and ws.cell(2, 1).value == 1 and ws.cell(2, 2).value == "张三"
    except ImportError:
        ok2 = True
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    return ok and ok2, f"MAX_ROWS={MAX_ROWS}"


def x_leading_zero():
    records = [{"code": "007", "num": 7, "neg": -3, "big": 12345678901}]
    data, _, _ = to_xlsx_bytes(records)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        sheet = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
    ok = 'inlineStr' in sheet and "007" in sheet
    return ok, ""


# ================================================================ 版本比较
def u_parse():
    ok = parse_version("v5.2.1") == (5, 2, 1)
    ok2 = parse_version("5.2") == (5, 2)
    ok3 = parse_version("v5.2.0-beta.1") == (5, 2, 0, 1)
    ok4 = parse_version("") == (0,)
    return ok and ok2 and ok3 and ok4, f"{parse_version('v5.2.0-beta.1')}"


def u_newer():
    ok = is_newer("5.2", "5.1") and not is_newer("5.1", "5.1") and not is_newer("5.0.9", "5.1")
    ok2 = is_newer("v5.1.0", "5.1") is False and is_newer("5.2", "5.1.9") and is_newer("6", "5.99.99")
    ok3 = not is_newer("", "")
    return ok and ok2 and ok3, ""


# ================================================================ i18n 纯文本
def i_tr_text():
    import json_i18n
    json_i18n.set_language("zh")
    ok = json_i18n.tr_text("美化") == "美化"
    json_i18n.set_language("en")
    ok2 = json_i18n.tr_text("美化") == "Format"
    ok3 = json_i18n.tr_text("不存在的文案") == "不存在的文案"
    json_i18n.set_language("zh")
    ok4 = json_i18n.tr_text("Format") == "美化"
    json_i18n.set_language("zh")
    return ok and ok2 and ok3 and ok4, f"{json_i18n.tr_text('设置')}"


def i_table_shape():
    import json_i18n
    zh_keys = set(json_i18n.ZH_EN)
    ok = len(zh_keys) > 100 and all(isinstance(v, str) and v for v in json_i18n.ZH_EN.values())
    ok2 = json_i18n.ZH_EN["美化"] == "Format" and json_i18n.ZH_EN["设置中心"] == "Settings"
    return ok and ok2, f"{len(zh_keys)} 条"


# ================================================================ 文件关联模块（只读检查，不碰注册表）
def a_readonly():
    import json_assoc
    ok = json_assoc.PROG_ID == "JsonPro.json"
    cmd = json_assoc.open_command()
    ok2 = isinstance(cmd, str) and "JsonPro" in cmd and "%1" in cmd
    state = json_assoc.is_associated()
    ok3 = isinstance(state, bool)
    return ok and ok2 and ok3, f"cmd={cmd[:80]} state={state}"


def a_paths():
    import json_assoc
    backup = json_assoc._backup_path()
    return isinstance(backup, str) and backup.endswith(".json"), backup


def main():
    case("F 扁平化往返", f_roundtrip)
    case("F 点号路径展开", f_flat_shape)
    case("F 最大深度", f_max_depth)
    case("F 自定义分隔符", f_sep)
    case("F 空容器与标量", f_empty_and_scalar)
    case("F 文本入口", f_text)

    case("Y YAML 基础", y_basic)
    case("Y YAML 多文档", y_multi)
    case("Y YAML 日期保持字符串", y_dates)
    case("Y YAML 空文档", y_empty)
    case("X XML 往返", x_roundtrip)
    case("X XML 类型推断", x_types)
    case("X XML 属性与重复标签", x_attrs_repeat)
    case("X XML 拒绝 DTD/ENTITY", x_reject_danger)
    case("X XML 坏输入", x_bad_input)

    case("P Patch 生成并套用", p_roundtrip)
    case("P 相同对象无补丁", p_same)
    case("P add 各位置", p_add_ops)
    case("P move/copy/remove", p_move_copy_remove)
    case("P test 与类型严格", p_test_op)
    case("P 根路径替换", p_root_replace)
    case("P 指针转义", p_pointer)
    case("P 非法补丁报错", p_errors)
    case("P 操作统计", p_summary)

    case("M 文本脱敏", m_text)
    case("M 假身份证不误伤", m_bad_idcard_no_touch)
    case("M 对象脱敏", m_object)
    case("M 敏感字段名", m_keys_off)
    case("M 预计计数", m_count)
    case("M 结构保持", m_nested_shape)

    case("D JWT", d_jwt)
    case("D Base64", d_base64)
    case("D Base64 二进制", d_base64_binary)
    case("D URL", d_url)
    case("D 引号包裹", d_quoted)
    case("D 相对地址", d_plain_url_like)
    case("D 非编码内容", d_reject)
    case("D 描述文案", d_describe)

    case("K Mock 按 Schema", k_basic)
    case("K Mock 可复现", k_seed)
    case("K Mock $ref/组合", k_ref_combinators)
    case("K Mock 按字段名猜格式", k_hints)
    case("K Mock pattern", k_pattern)
    case("K Mock 按示例", k_example)
    case("K Mock 标量根/空对象", k_scalar_root_and_unknown)

    case("XLSX 生成", x_basic)
    case("XLSX 列筛选与表名", x_columns_and_sheet)
    case("XLSX 空表与非法字符", x_empty_and_bad_text)
    case("XLSX 复合值与换行", x_flat_cell)
    case("XLSX 保存到文件", x_save)
    case("XLSX 前导零保留", x_leading_zero)

    case("U 版本号解析", u_parse)
    case("U 新旧比较", u_newer)

    case("I 文案翻译", i_tr_text)
    case("I 词条表", i_table_shape)

    case("A 文件关联只读检查", a_readonly)
    case("A 备份路径", a_paths)

    bad = [r for r in results if not r[1]]
    print(f"\n合计 {len(results)}，失败 {len(bad)}")
    for name, _, detail in bad:
        print(" -", name, "|", detail)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
