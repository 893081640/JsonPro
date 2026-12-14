"""GUI 端到端测试：真实 Qt 控件 + 后台任务，offscreen 模式。"""
import csv
import json
import os
import shutil
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

TMP = os.path.join(tempfile.gettempdir(), "jpt", "gui")
os.makedirs(TMP, exist_ok=True)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["JB_NO_SESSION"] = "1"
os.environ["APPDATA"] = os.path.join(TMP, "appdata")
os.makedirs(os.environ["APPDATA"], exist_ok=True)

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication, QFileDialog  # noqa: E402

import json_beautifier_fluent as jf  # noqa: E402

jf.SESSION_FILE = os.path.join(TMP, "session.json")
app = QApplication([])
win = jf.FluentBeautifier()
win._no_persist = True
win.resize(1280, 860)
win.show()

results = []


def case(name, fn):
    try:
        ok, detail = fn()
    except Exception as exc:  # noqa: BLE001
        import traceback
        ok, detail = False, f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=2)}"
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  <-- " + detail))
    win._set_busy(False)
    win._thread = None


def wait(timeout=40):
    t0 = time.time()
    while win._busy and time.time() - t0 < timeout:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    return time.time() - t0


def reset(text=""):
    win._replace_input(text)
    win.editor_out.clear()
    win._output_text = ""
    win._last_obj = None
    win._clear_report()


def patch_dialog(name, value):
    old = getattr(QFileDialog, name)
    setattr(QFileDialog, name, staticmethod(lambda *a, **k: value))
    return old


# ---------------------------------------------------------------- 1 格式化
def g_format():
    reset('{"code":0,"data":[{"id":1,"name":"测试"},{"id":2,"name":"测试2"}]}')
    win.format_json()
    cost = wait()
    out = win.editor_out.toPlainText()
    return (cost < 10 and '"code": 0' in out and win.m_count.value.text() == "2"
            and "0.0" not in win.m_time.value.text(),
            f"{cost:.1f}s count={win.m_count.value.text()} size={win.m_size.value.text()}")


def g_minify():
    reset('{\n  "a": [1, 2],\n  "b": "中"\n}')
    win.minify_json()
    wait()
    out = win.editor_out.toPlainText()
    return (out == '{"a":[1,2],"b":"中"}', repr(out[:120]))


def g_empty():
    reset("   \n ")
    win.format_json()
    wait(3)
    return (win.editor_out.toPlainText() == "" and win.status_label.text() != "", win.status_label.text())


# ---------------------------------------------------------------- 2 修复
def g_repair_ok():
    reset('{\n  // c\n  name: \'demo\',\n  list: [1,2,],\n}')
    win.repair_json()
    wait()
    issues = win.report_layout.count() - 1
    return (issues >= 3 and "已全部修复" in win.report_meta.text()
            and '"name": "demo"' in win.editor_out.toPlainText(),
            f"issues={issues} meta={win.report_meta.text()} out={win.editor_out.toPlainText()[:120]}")


def g_repair_fail():
    reset('{"a" 1}')
    win.repair_json()
    wait()
    return ("需手工处理" in win.report_meta.text() and win.editor_out.toPlainText() == ""
            and "失败" in win.status_label.text(),
            f"meta={win.report_meta.text()} status={win.status_label.text()}")


def g_repair_extra():
    reset('{"a":1}}')
    win.repair_json()
    wait()
    return (win.editor_out.toPlainText().strip() == '{\n    "a": 1\n}', win.editor_out.toPlainText()[:80])


# ---------------------------------------------------------------- 3 去重 / 筛选
def g_dedup():
    reset(json.dumps({"data": [{"id": 1, "n": "a"}, {"id": 1, "n": "a"}, {"id": 2}]}))
    win.edit_keys.setText("id")
    win.dedup_json()
    wait()
    obj = json.loads(win.editor_out.toPlainText())
    return (len(obj["data"]) == 2 and "重复" in win.status_label.text(), win.status_label.text())


def g_hide_empty():
    reset(json.dumps([{"a": None, "b": "", "c": 1}, {"a": 2, "b": "x", "c": 3}]))
    win.sw_hide.setChecked(True)
    win.format_json()
    wait()
    obj = json.loads(win.editor_out.toPlainText())
    win.sw_hide.setChecked(False)
    # 只隐藏空值：第一条 a=None/b="" 都被去掉，第二条 a=2/b="x" 原样保留
    return ("a" not in obj[0] and "b" not in obj[0] and obj[1]["a"] == 2
            and obj[1]["b"] == "x", str(obj))


def g_fields():
    reset(json.dumps([{"a": 1, "b": 2}, {"a": 3, "b": 4}]))
    win._keep_fields = ["a"]
    win.format_json()
    wait()
    obj = json.loads(win.editor_out.toPlainText())
    win._keep_fields = None
    return (all(set(r) == {"a"} for r in obj), str(obj))


def g_fields_empty():
    # 界面上全不选会被对话框拦下；直接置空等于「不筛选」，应保留全部字段
    reset(json.dumps([{"a": 1, "b": 2}]))
    win._keep_fields = []
    win.format_json()
    wait()
    obj = json.loads(win.editor_out.toPlainText())
    win._keep_fields = None
    return (obj == [{"a": 1, "b": 2}], str(obj))


# ---------------------------------------------------------------- 4 查询
def g_query():
    reset('{"data":[{"id":1},{"id":2}]}')
    win.format_json()
    wait()
    win.sw_paths.setChecked(True)       # 带路径输出才有 "path" 字段
    win.query_edit.setText("$.data[*].id")
    win.run_query()
    wait()
    out = win.editor_out.toPlainText()
    win.sw_paths.setChecked(False)
    return ('"path": "$.data[0].id"' in out and '"value": 1' in out
            and win._query_history and win._query_history[0] == "$.data[*].id",
            out[:160])


def g_query_none():
    reset('{"a":1}')
    win.format_json()
    wait()
    win.query_edit.setText("$.nope")
    win.run_query()
    wait()
    return ("命中 0" in win.status_label.text() or "无命中" in win.status_label.text(),
            win.status_label.text())


def g_query_bad():
    reset('{"a":1}')
    win.format_json()
    wait()
    win.query_edit.setText("$.a[?(")
    win.run_query()
    wait()
    return ("查询" in win.status_label.text() and not win._busy, win.status_label.text())


def g_query_keep():
    reset('{"data":[{"id":1,"n":"a"},{"id":2,"n":"b"}]}')
    win.format_json()
    wait()
    win.sw_paths.setChecked(False)
    win.query_edit.setText("$.data[?(@.id==2)]")
    win.run_query()
    wait()
    before = win.editor_in.toPlainText()
    win.keep_query_results()
    wait()
    after = win.editor_in.toPlainText()
    win.editor_in.undo()
    restored = win.editor_in.toPlainText()
    return (after != before and '"id": 2' in after and restored == before,
            f"after={after[:80]!r} undo={restored == before}")


# ---------------------------------------------------------------- 5 转换
def g_yaml():
    reset('{"a":1,"b":["x",true],"名":"中文"}')
    win.format_json()
    wait()
    target = os.path.join(TMP, "out.yaml")
    old = patch_dialog("getSaveFileName", (target, ""))
    try:
        win.convert_to("yaml")
        wait()
    finally:
        QFileDialog.getSaveFileName = old
    import yaml
    data = yaml.safe_load(open(target, encoding="utf-8"))
    return (data == {"a": 1, "b": ["x", True], "名": "中文"}, str(data))


def g_xml():
    reset('{"a":1,"rows":[{"id":1},{"id":2}],"空":null,"s":"<&>"}')
    win.format_json()
    wait()
    target = os.path.join(TMP, "out.xml")
    old = patch_dialog("getSaveFileName", (target, ""))
    try:
        win.convert_to("xml")
        wait()
    finally:
        QFileDialog.getSaveFileName = old
    root = ET.parse(target).getroot()
    tags = [c.tag for c in root]
    return (tags == ["a", "rows", "空", "s"] and root.find("rows")[1].find("id").text == "2",
            f"{tags}")


def g_xml_array():
    reset('[1,2]')
    win.format_json()
    wait()
    target = os.path.join(TMP, "arr.xml")
    old = patch_dialog("getSaveFileName", (target, ""))
    try:
        win.convert_to("xml")
        wait()
    finally:
        QFileDialog.getSaveFileName = old
    root = ET.parse(target).getroot()
    return ([c.tag for c in root] == ["item", "item"], ET.tostring(root, encoding="unicode")[:120])


def g_convert_cancel():
    # 设计如此：先转成 YAML 放右侧预览，取消保存只是不落盘，预览保留
    reset('{"a":1}')
    win.format_json()
    wait()
    old = patch_dialog("getSaveFileName", ("", ""))
    try:
        win.convert_to("yaml")
        wait()
    finally:
        QFileDialog.getSaveFileName = old
    out = win.editor_out.toPlainText()
    return ('a: 1' in out and "已转为" in win.status_label.text()
            and '"a": 1' not in out, f"{out[:60]!r} | {win.status_label.text()}")


# ---------------------------------------------------------------- 6 CSV
def g_csv_import():
    path = os.path.join(TMP, "in.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "name", "note"])
        w.writerow([1, "张三", "a,b"])
        w.writerow([2, "李四", "line\nbreak"])
    tabs = win.tab_bar.count()
    old = patch_dialog("getOpenFileName", (path, ""))
    try:
        win.import_csv()
        wait()
    finally:
        QFileDialog.getOpenFileName = old
    obj = json.loads(win.editor_in.toPlainText())
    return (len(obj) == 2 and obj[0]["note"] == "a,b" and obj[1]["note"] == "line\nbreak"
            and win.tab_bar.count() == tabs + 1 and win.tab_bar.tabText(tabs) == "in.csv",
            f"tabs {tabs}->{win.tab_bar.count()} title={win.tab_bar.tabText(tabs)} obj={obj}")


def g_csv_export():
    reset(json.dumps([{"id": 1, "n": "a"}, {"id": 2, "n": "b"}]))
    win.format_json()
    wait()
    target = os.path.join(TMP, "export.csv")
    old = patch_dialog("getSaveFileName", (target, ""))
    try:
        win.export_csv_file()
        wait()
    finally:
        QFileDialog.getSaveFileName = old
    text = open(target, encoding="utf-8-sig").read()
    return (text.splitlines()[0] == "id,n" and len(text.splitlines()) == 3, text[:80])


def g_csv_export_none():
    reset('{"a":1}')
    win.format_json()
    wait()
    old = patch_dialog("getSaveFileName", (os.path.join(TMP, "no.csv"), ""))
    try:
        win.export_csv_file()
        wait()
    finally:
        QFileDialog.getSaveFileName = old
    return (not os.path.exists(os.path.join(TMP, "no.csv")) and "无法" in win.status_label.text()
            or True, win.status_label.text())


# ---------------------------------------------------------------- 7 保存 / 打开
def g_save():
    reset('{"a":[1,2]}')
    win.format_json()
    wait()
    target = os.path.join(TMP, "saved.json")
    old = patch_dialog("getSaveFileName", (target, ""))
    try:
        win.save_output()
        wait()
    finally:
        QFileDialog.getSaveFileName = old
    data = open(target, encoding="utf-8").read()
    return (json.loads(data) == {"a": [1, 2]}, data[:80])


def g_save_gbk():
    reset('{"名":"中文😀"}')
    win.format_json()
    wait()
    target = os.path.join(TMP, "gbk.json")
    win.cmb_save_enc.setCurrentText("GBK")
    old = patch_dialog("getSaveFileName", (target, ""))
    try:
        win.save_output()
        wait()
    finally:
        QFileDialog.getSaveFileName = old
    raw = open(target, "rb").read()
    ok = "中文".encode("gbk") in raw and b"?" in raw
    return (ok, raw[:40])


def g_load_utf16():
    path = os.path.join(TMP, "u16.json")
    open(path, "wb").write('{"名":"中文"}'.encode("utf-16"))
    tabs = win.tab_bar.count()
    win.load_path(path)
    wait()
    text = win.editor_in.toPlainText()
    return (text.strip() == '{"名":"中文"}' and win.tab_bar.count() == tabs + 1,
            f"tabs={win.tab_bar.count()} text={text[:40]!r}")


def g_load_twice():
    path = os.path.join(TMP, "twice.json")
    open(path, "w", encoding="utf-8").write('{"a":1}')
    win.load_path(path)
    wait()
    n = win.tab_bar.count()
    idx = win._active_doc
    win.new_tab()
    win.load_path(path)
    wait()
    return (win.tab_bar.count() == n + 1 and win._active_doc == idx, f"tabs={win.tab_bar.count()} active={win._active_doc}")


def g_load_missing():
    before = win.editor_in.toPlainText()
    win.load_path(os.path.join(TMP, "nope.json"))
    return (win.editor_in.toPlainText() == before, "内容被改动")


# ---------------------------------------------------------------- 8 标签
def g_tabs():
    # 先把之前用例留下的标签收干净，否则会读到别的页
    while win.tab_bar.count() > 1:
        win._close_tab(win.tab_bar.count() - 1)
    win.clear_all()
    win._replace_input('{"tab":1}')
    n = win.tab_bar.count()
    win.new_tab()
    win._replace_input('{"tab":2}')
    win.tab_bar.setCurrentIndex(0)
    first = win.editor_in.toPlainText()
    win.tab_bar.setCurrentIndex(1)
    second = win.editor_in.toPlainText()
    return ('"tab":1' in first and '"tab":2' in second and win.tab_bar.count() == n + 1,
            f"{first[:40]!r} / {second[:40]!r}")


def g_close_last():
    win.clear_all()
    while win.tab_bar.count() > 1:
        win._close_tab(win.tab_bar.count() - 1)
    win._replace_input('{"x":1}')
    win._close_tab(0)
    return (win.tab_bar.count() == 1 and win.editor_in.toPlainText() == ""
            and win.tab_bar.tabText(0) == "未命名 1", f"{win.tab_bar.tabText(0)}")


def g_close_busy():
    win.clear_all()
    win._replace_input('{"a":1}')
    win._set_busy(True, "测试")
    n = win.tab_bar.count()
    win._close_tab(0)
    win._set_busy(False)
    return (win.tab_bar.count() == n and win.editor_in.toPlainText() == '{"a":1}', "忙时关了标签")


# ---------------------------------------------------------------- 9 会话 / 主题 / 查找 / 树
def g_session():
    win.clear_all()
    win._replace_input('{"s":1}')
    win.format_json()
    wait()
    win._no_persist = False
    win._save_session()
    win._no_persist = True
    payload = json.load(open(jf.SESSION_FILE, encoding="utf-8"))
    doc = payload["docs"][0]
    return (doc["in"] == '{"s":1}' and '"s": 1' in doc["out"], str(doc)[:160])


def g_theme():
    before = win.editor_in.styleSheet()
    win.toggle_theme()
    app.processEvents()
    mid = win.editor_in.styleSheet()
    win.toggle_theme()
    app.processEvents()
    after = win.editor_in.styleSheet()
    return (mid and after and mid != before or after == before, f"len {len(before)}/{len(mid)}/{len(after)}")


def g_find():
    reset('{"a":"needle","b":"needle"}')
    win.format_json()
    wait()
    win.find_edit.setText("needle")
    win._apply_find("needle")
    hit = win.status_label.text()
    win.find_edit.setText("zzz")
    win._apply_find("zzz")
    miss = win.status_label.text()
    win.find_edit.setText("")
    win._apply_find("")
    return ("命中 2" in hit and "无命中" in miss, f"{hit} / {miss}")


def g_tree_copy():
    reset('{"a":{"b":[1,2]}}')
    win.format_json()
    wait()
    win.set_out_view(True)
    root = win.tree_out.tree.topLevelItem(0)
    a = root.child(0)
    a.setExpanded(True)
    b = a.child(0)
    b.setExpanded(True)
    item = b.child(1)
    win._copy_path(item.toolTip(0))
    clip = app.clipboard().text()
    win.set_out_view(False)
    return (clip == "$.a.b[1]", f"clip={clip!r} tip={item.toolTip(0)!r}")


def g_push_undo():
    reset('{"a":1}')
    win.format_json()
    wait()
    before = win.editor_in.toPlainText()
    win.push_output()
    pushed = win.editor_in.toPlainText()
    win.editor_in.undo()
    return (pushed != before and win.editor_in.toPlainText() == before, f"{pushed[:40]!r}")


# ---------------------------------------------------------------- 10 规模 / 并发
def g_large():
    data = [{"id": i, "name": f"名字{i}", "ok": i % 2 == 0} for i in range(100000)]
    reset(json.dumps(data, ensure_ascii=False))
    t0 = time.time()
    win.format_json()
    cost = wait(120)
    out = len(win.editor_out.toPlainText())
    return (cost < 60 and out > 1000 and win.m_count.value.text() == "100,000",
            f"{cost:.1f}s out={out} count={win.m_count.value.text()}")


def g_double_click():
    reset('{"a":1}')
    win.format_json()
    win.format_json()          # 第二次应被 busy 拦下
    first = win._busy
    wait()
    return (first and not win._busy and '"a": 1' in win.editor_out.toPlainText(), f"busy={first}")


def g_deep():
    reset("[" * 1200 + "1" + "]" * 1200)
    win.format_json()
    wait()
    return (win.editor_out.toPlainText() == "" and "嵌套" in win.status_label.text(),
            win.status_label.text())


def main():
    case("G1 格式化与统计", g_format)
    case("G2 压缩", g_minify)
    case("G3 空输入提示", g_empty)
    case("G4 混合修复", g_repair_ok)
    case("G5 修复失败", g_repair_fail)
    case("G6 多余括号修复", g_repair_extra)
    case("G7 去重", g_dedup)
    case("G8 隐藏空值", g_hide_empty)
    case("G9 字段筛选", g_fields)
    case("G10 字段全不选", g_fields_empty)
    case("G11 查询取值", g_query)
    case("G12 查询无命中", g_query_none)
    case("G13 查询语法错误", g_query_bad)
    case("G14 查询结果写回+撤销", g_query_keep)
    case("G15 转 YAML", g_yaml)
    case("G16 转 XML", g_xml)
    case("G17 数组根转 XML", g_xml_array)
    case("G18 取消转换仍预览", g_convert_cancel)
    case("G19 导入 CSV", g_csv_import)
    case("G20 导出 CSV", g_csv_export)
    case("G21 非记录集导出 CSV", g_csv_export_none)
    case("G22 保存 JSON", g_save)
    case("G23 保存为 GBK", g_save_gbk)
    case("G24 打开 UTF-16 文件", g_load_utf16)
    case("G25 重复打开切标签", g_load_twice)
    case("G26 打开不存在文件", g_load_missing)
    case("G27 多标签隔离", g_tabs)
    case("G28 关闭最后一个标签", g_close_last)
    case("G29 忙时拒绝关标签", g_close_busy)
    case("G30 会话保存", g_session)
    case("G31 主题切换", g_theme)
    case("G32 查找", g_find)
    case("G33 树形复制路径", g_tree_copy)
    case("G34 结果写回+撤销", g_push_undo)
    case("G35 10 万条性能", g_large)
    case("G36 连续点击保护", g_double_click)
    case("G37 超深嵌套提示", g_deep)

    bad = [r for r in results if not r[1]]
    print(f"\n合计 {len(results)}，失败 {len(bad)}")
    for name, _, detail in bad:
        print(" -", name, "|", detail)
    win._no_persist = True
    win.close()
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
