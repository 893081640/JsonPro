"""随机化测试：结构操作与 JSONPath 解析的健壮性。"""
import json
import os
import random
import string
import sys
import tempfile

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from json_beautifier import (dedup_records, dumps_json, export_csv,  # noqa: E402
                             summarize, transform_obj)
from json_path import PathSyntaxError, find  # noqa: E402

random.seed(20261211)
KEYS = ["a", "b", "id", "a.b", "x y", "", "中文", "k\"q", "n1"]
problems = []


def rand_scalar():
    return random.choice([None, True, False, 0, 1, -1, 3.14, "", "x", "中文", "a.b", 10 ** 20])


def rand_node(depth=0):
    r = random.random()
    if depth >= 3 or r < 0.45:
        return rand_scalar()
    if r < 0.7:
        return [rand_node(depth + 1) for _ in range(random.randint(0, 4))]
    return {random.choice(KEYS): rand_node(depth + 1) for _ in range(random.randint(0, 4))}


def note(where, exc, obj):
    problems.append((where, type(exc).__name__, str(exc)[:120], json.dumps(obj, ensure_ascii=False)[:180]))


for i in range(400):
    obj = rand_node()
    for where, fn in (
        ("dedup", lambda o: dedup_records(o, keys=["id"])),
        ("dedup_plain", lambda o: dedup_records(o)),
        ("hide", lambda o: transform_obj(o, hide_empty=True)),
        ("fields", lambda o: transform_obj(o, keep_fields=["id"])),
        ("summarize", lambda o: summarize(o)),
        ("dumps", lambda o: dumps_json(o)),
    ):
        try:
            fn(obj)
        except Exception as exc:  # noqa: BLE001
            note(where, exc, obj)
    try:
        export_csv(obj, os.path.join(tempfile.gettempdir(), "jpt", "fuzz.csv"))
    except (ValueError, OSError):
        pass
    except Exception as exc:  # noqa: BLE001
        note("csv", exc, obj)

# JSONPath 随机表达式：只允许 PathSyntaxError，其它异常都算缺陷
ALPHABET = list("$.[]?()@'\"=<>!&|*0123456789abc_- :,")
for i in range(3000):
    expr = "".join(random.choice(ALPHABET) for _ in range(random.randint(1, 14)))
    try:
        find({"a": [1, 2], "b": {"c": 3}}, expr)
    except PathSyntaxError:
        pass
    except Exception as exc:  # noqa: BLE001
        problems.append(("path", type(exc).__name__, f"{exc} | expr={expr!r}", ""))

print(f"问题 {len(problems)} 条")
seen = set()
for where, kind, msg, obj in problems:
    key = (where, kind, msg)
    if key in seen:
        continue
    seen.add(key)
    print(f"[{where}] {kind}: {msg}\n    输入 {obj}")

# 统计去重后的唯一问题数
print("唯一问题", len(seen))
sys.exit(1 if problems else 0)
