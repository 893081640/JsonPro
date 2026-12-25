"""GUI 测试第五批：数据加工 / 设置与主题 / 国际化 / 分页 / 补全 / 书签 / 异步加载 / 检查更新。"""
import base64
import json
import os
import sys
import tempfile
import time
import unittest.mock as mock

TMP = os.path.join(tempfile.gettempdir(), "jpt", "gui5")
os.makedirs(TMP, exist_ok=True)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["JB_NO_SESSION"] = "1"
os.environ["APPDATA"] = os.path.join(TMP, "appdata")
os.makedirs(os.environ["APPDATA"], exist_ok=True)

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

import json_beautifier_fluent as jf  # noqa: E402
from json_table import PAGE_SIZE  # noqa: E402

jf.SESSION_FILE = os.path.join(TMP, "session.json")
app = QApplication([])
results = []


def case(name, fn):
    try:
        ok, detail = fn()
    except Exception as exc:  # noqa: BLE001
        import traceback
        ok, detail = False, f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=2)}"
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  <-- " + detail))


def new_window():
    w = jf.FluentBeautifier()
    w._no_persist = True
    w._no_confirm = True
    w.resize(1280, 860)
    w.show()
    app.processEvents()
    return w


def wait(w, timeout=60):
    t0 = time.time()
    while w._busy and time.time() - t0 < timeout:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()


def run(w, method, *args):
    getattr(w, method)(*args)
    wait(w)


# ---------------------------------------------------------------- 新对话框
def mask_dialog():
    obj = json.loads('{"a": 1, "user": {"name": "张三", "phone": "13812345678"}, "list": [{"id": 1}]}')
    d = jf.MaskDialog(obj, None)
    try:
        text = json.dumps(d.result, ensure_ascii=False)
        ok = d.result is not None and "13812345678" not in text and d.result["a"] == 1
        return ok, d.lbl_summary.text()[:60]
    finally:
        d.deleteLater()


def mock_dialog():
    obj = {"id": 1, "name": "张三", "email": "a@b.com"}
    d = jf.MockDialog(obj, None)
    try:
        ok = d._generate() and len(d.result) == 3
        ok2 = all(set(r) == set(obj) for r in d.result)
        return ok and ok2, d.lbl.text()
    finally:
        d.deleteLater()


def mock_schema_dialog():
    schema = {"type": "object", "required": ["id", "name"],
              "properties": {"id": {"type": "integer"}, "name": {"type": "string"}}}
    d = jf.MockDialog(schema, None)
    try:
        ok = d._is_schema and d._generate() and len(d.result) == 3
        ok2 = all(isinstance(r["id"], int) and isinstance(r["name"], str) for r in d.result)
        return ok and ok2, d.lbl.text()
    finally:
        d.deleteLater()


def decode_dialog():
    raw = base64.b64encode(b'{"hello": "world"}').decode()
    d = jf.DecodeDialog(raw, None)
    try:
        ok = d.result and d.result["kind"] == "base64"
        ok2 = d.open_text == '{"hello": "world"}'
        return ok and ok2, d.lbl.text()
    finally:
        d.deleteLater()


def apply_patch_dialog():
    obj = {"a": 1}
    d = jf.ApplyPatchDialog(obj, '[{"op":"replace","path":"/a","value":9}]', None)
    try:
        ok = d.result is not None and d.result["a"] == 9
        return ok, d.lbl.text()
    finally:
        d.deleteLater()


def apply_patch_bad():
    d = jf.ApplyPatchDialog({"a": 1}, "not json", None)
    try:
        return d.result is None and "失败" in d.lbl.text() or "JSON" in d.lbl.text(), d.lbl.text()
    finally:
        d.deleteLater()


def text_prompt():
    d = jf.TextPromptDialog("t", "l", "abc", "p", None)
    try:
        ok = d.validate() and d.value() == "abc"
        d.edit.setText("")
        ok2 = not d.validate()
        return ok and ok2, ""
    finally:
        d.deleteLater()


def settings_and_shortcuts():
    w = new_window()
    try:
        d = jf.SettingsDialog(w, w)
        rows = d.tbl.rowCount()
        expected = len(jf.SHORTCUT_DEFS)
        problem = w.set_shortcut("format", "Ctrl+R")          # 被 repair 占用
        ok = rows == expected and bool(problem) and "占用" in problem
        ok2 = w.set_shortcut("format", "Ctrl+Shift+Return") is None
        ok3 = w._shortcut_value("format") == "Ctrl+Shift+Return"
        w.reset_shortcuts()
        ok4 = w._shortcut_value("format") == "Ctrl+Return"
        d.deleteLater()
        return ok and ok2 and ok3 and ok4, f"rows={rows} problem={problem}"
    finally:
        w.close()


# ---------------------------------------------------------------- 语言 / 配色 / 编辑器选项
def language_roundtrip():
    w = new_window()
    try:
        w.apply_language("en")
        ok = w.btn_format.text() == "Format" and w.btn_more.text() == "More"
        w.apply_language("zh")
        ok2 = w.btn_format.text() == "美化" and w.btn_more.text() == "更多"
        return ok and ok2, f"en={ok} zh={ok2}"
    finally:
        w.close()


def color_scheme():
    w = new_window()
    try:
        w.apply_color_scheme("monokai")
        key = jf.palette()["key"]
        ok = key in ("#f92672", "#0077aa") and w._color_scheme == "monokai"
        w.apply_color_scheme("default")
        ok2 = w._color_scheme == "default" and jf.palette()["key"] not in ("#f92672",)
        w.apply_color_scheme("不存在的方案")            # 非法值回落 default
        ok3 = w._color_scheme == "default"
        return ok and ok2 and ok3, key
    finally:
        w.close()


def editor_options():
    w = new_window()
    try:
        w.apply_font_size(14)
        ok = w.editor_in.font().pointSize() == 14 and w.editor_out.font().pointSize() == 14
        w.apply_font_size(999)                        # 夹到 24
        ok2 = w.editor_in.font().pointSize() == 24
        w.apply_font_size(10)
        w.apply_indent_guides(False)
        ok3 = w.editor_in.indent_guides is False and w.editor_out.indent_guides is False
        w.apply_indent_guides(True)
        w.apply_autocomplete(False)
        ok4 = w.editor_in.autocomplete is False and w.editor_out.autocomplete is False
        w.apply_autocomplete(True)
        return ok and ok2 and ok3 and ok4, ""
    finally:
        w.close()


# ---------------------------------------------------------------- 表格分页
def table_pagination():
    w = new_window()
    try:
        records = [{"id": i, "name": f"n{i}"} for i in range(1200)]
        w._set_input_text(json.dumps(records))
        run(w, "format_json")
        w._last_obj = w._ensure_object()
        w.set_out_view("table")
        app.processEvents()
        tbl = w.table_out
        ok = tbl._proxy.rowCount() == PAGE_SIZE
        ok2 = tbl.page_bar.isVisibleTo(tbl) and "1 / 3" in tbl.lbl_page.text()
        tbl._turn_page(1)
        ok3 = tbl._proxy.rowCount() == PAGE_SIZE and "2 / 3" in tbl.lbl_page.text()
        tbl._turn_page(1)
        ok4 = tbl._proxy.rowCount() == 200 and "3 / 3" in tbl.lbl_page.text()
        tbl.edit_filter.setText("n1199")              # 筛选跨全量数据，不只当前页
        app.processEvents()
        ok5 = tbl._proxy.rowCount() == 1
        tbl.edit_filter.setText("")
        app.processEvents()
        ok6 = tbl._proxy.rowCount() == PAGE_SIZE
        w.set_out_view("text")
        return all([ok, ok2, ok3, ok4, ok5, ok6]), tbl.lbl_page.text()
    finally:
        w.close()


# ---------------------------------------------------------------- 自动补全
def autocomplete_keys():
    w = new_window()
    try:
        ed = w.editor_in
        ed.setPlainText('{\n  "name": "x",\n  "age": 1,\n  ')
        cur = ed.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        ed.setTextCursor(cur)
        QTest.keyClicks(ed, '"')
        app.processEvents()
        comp = ed._completer
        if comp is None or not comp.popup().isVisible():
            return False, "键名补全弹窗没出来"
        keys = set(comp.model().stringList())
        if not {"name", "age"} <= keys:
            return False, f"候选不对：{keys}"
        QTest.keyClicks(ed, "na")
        app.processEvents()
        ok = comp.completionCount() == 1 and comp.currentCompletion() == "name"
        ed._insert_completion("name")
        ok2 = '"name": ' in ed.toPlainText()
        return ok and ok2, ed.toPlainText()[-24:]
    finally:
        w.close()


def autocomplete_literal():
    w = new_window()
    try:
        ed = w.editor_in
        ed.setPlainText('{"flag": ')
        cur = ed.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        ed.setTextCursor(cur)
        QTest.keyClicks(ed, "t")
        app.processEvents()
        comp = ed._completer
        if comp is None or not comp.popup().isVisible():
            return False, "字面量补全没出来"
        ok = comp.currentCompletion() == "true"
        ed._insert_completion(comp.currentCompletion())
        ok2 = ed.toPlainText() == '{"flag": true'
        return ok and ok2, ed.toPlainText()
    finally:
        w.close()


def autocomplete_disabled():
    w = new_window()
    try:
        ed = w.editor_in
        w.apply_autocomplete(False)
        ed.setPlainText('{\n  "name": "x",\n  ')
        cur = ed.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        ed.setTextCursor(cur)
        QTest.keyClicks(ed, '"')
        app.processEvents()
        ok = ed._completer is None or not ed._completer.popup().isVisible()
        return ok, "关闭后不应再弹"
    finally:
        w.close()


# ---------------------------------------------------------------- 查找 / 替换 / 书签
def find_history():
    w = new_window()
    try:
        w._set_input_text('{"alpha": 1, "beta": "alpha"}')
        w._set_find_scope("in")
        w.find_edit.setText("alpha")
        w._apply_find("alpha")
        w._find_step(1)
        ok = w._find_history and w._find_history[0] == "alpha"
        w._build_find_history_menu()
        ok2 = len(w.find_history_menu.actions()) >= 1 and w.find_history_menu.actions()[0].text() == "alpha"
        w._remember_find("beta")
        w._remember_find("alpha")
        ok3 = w._find_history[0] == "alpha" and "beta" in w._find_history
        w._clear_find_history()
        ok4 = not w._find_history
        return all([ok, ok2, ok3, ok4]), str(w._find_history)
    finally:
        w.close()


def focus_find_with_selection():
    w = new_window()
    try:
        w._set_input_text('{"alpha": 1, "beta": 2}')
        w._set_find_scope("out")
        ed = w.editor_in
        text = ed.toPlainText()
        start = text.index("beta")
        cur = ed.textCursor()
        cur.setPosition(start)
        cur.setPosition(start + 4, cur.MoveMode.KeepAnchor)
        ed.setTextCursor(cur)
        w._focus_find()
        ok = w.find_edit.text() == "beta" and w._find_scope == "in"
        ok2 = w._find_total >= 1
        return ok and ok2, f"find={w.find_edit.text()!r} scope={w._find_scope} total={w._find_total}"
    finally:
        w.close()


def replace_template():
    w = new_window()
    try:
        # 只测替换模板的 $1 转换，不真的弹模态窗口
        ok = jf.ReplaceDialog._template("$2-$1") == "\\g<2>-\\g<1>"
        ok2 = jf.ReplaceDialog._template("${name}: $1") == "\\g<name>: \\g<1>"
        ok3 = jf.ReplaceDialog._template("$$5") == "$5"
        ok4 = jf.ReplaceDialog._template("plain") == "plain"
        return all([ok, ok2, ok3, ok4]), jf.ReplaceDialog._template("$2-$1")
    finally:
        w.close()


def query_bookmarks():
    w = new_window()
    try:
        w._bookmarks = []
        w.query_edit.setText("$.alpha")
        with mock.patch.object(jf.TextPromptDialog, "exec", lambda self: 1), \
                mock.patch.object(jf.TextPromptDialog, "value", lambda self: "alpha 字段"):
            w.add_query_bookmark()
        ok = len(w._bookmarks) == 1 and w._bookmarks[0] == ["alpha 字段", "$.alpha"]
        w._bookmarks = [["alpha 字段", "$.alpha"], ["x", "$.x"]]
        w._build_bookmark_menu()
        ok2 = len(w.bookmark_menu.actions()) >= 2
        w._set_input_text('{"alpha": 1}')
        w._run_bookmark("$.alpha")
        wait(w)
        ok3 = w.query_edit.text() == "$.alpha"
        w._delete_bookmark(0)
        ok4 = len(w._bookmarks) == 1 and w._bookmarks[0][0] == "x"
        return all([ok, ok2, ok3, ok4]), str(w._bookmarks)
    finally:
        w.close()


# ---------------------------------------------------------------- 数据加工
def flatten_unflatten():
    w = new_window()
    try:
        w._set_input_text('{"a": {"b": [1, 2]}, "c": 3}')
        w._last_obj = None
        w.flatten_input()
        wait(w)
        txt = w._input_text()
        ok = "a.b.0" in txt and "c" in txt
        w._last_obj = None
        w.unflatten_input()
        wait(w)
        obj = json.loads(w._input_text())
        ok2 = obj == {"a": {"b": [1, 2]}, "c": 3}
        return ok and ok2, txt.replace("\n", " ")[:80]
    finally:
        w.close()


def export_xlsx_cli_path():
    w = new_window()
    path = os.path.join(TMP, "export_test.xlsx")
    try:
        w._set_input_text(json.dumps([{"id": 1, "name": "张三"}, {"id": 2, "name": "李四"}],
                                     ensure_ascii=False))
        run(w, "format_json")
        with mock.patch.object(jf.QFileDialog, "getSaveFileName", return_value=(path, "")):
            w.export_xlsx()
            wait(w)
        ok = os.path.exists(path) and open(path, "rb").read(2) == b"PK"
        ok2 = "export_test.xlsx" in w.status_label.text()
        return ok and ok2, w.status_label.text()
    finally:
        w.close()
        try:
            os.remove(path)
        except OSError:
            pass


def diff_export_patch():
    path = os.path.join(TMP, "diff_export.patch.json")
    d = jf.DiffDialog('{"a": 1}', None)
    try:
        d.editor_right.setPlainText('{"a": 1, "b": [1, 2]}')
        d.compare()
        ok = "差异" in d.lbl_summary.text()
        with mock.patch.object(jf.QFileDialog, "getSaveFileName", return_value=(path, "")):
            d.export_patch()
        patch = json.load(open(path, encoding="utf-8"))
        ok2 = any(op["op"] == "add" and op["path"] == "/b" and op["value"] == [1, 2] for op in patch)
        ok3 = "已导出" in d.lbl_summary.text()
        return ok and ok2 and ok3, d.lbl_summary.text()
    finally:
        d.deleteLater()
        try:
            os.remove(path)
        except OSError:
            pass


def import_yaml_xml():
    w = new_window()
    yml = os.path.join(TMP, "in.yaml")
    xml = os.path.join(TMP, "in.xml")
    try:
        with open(yml, "w", encoding="utf-8") as f:
            f.write("a: 1\nb:\n  - x\n  - y\n")
        with open(xml, "w", encoding="utf-8") as f:
            f.write('<root><a>1</a><b>x</b></root>')
        with mock.patch.object(jf.QFileDialog, "getOpenFileName", return_value=(yml, "")):
            w.import_from("yaml")
        wait(w)
        obj1 = json.loads(w._input_text())
        ok = obj1 == {"a": 1, "b": ["x", "y"]}
        with mock.patch.object(jf.QFileDialog, "getOpenFileName", return_value=(xml, "")):
            w.import_from("xml")
        wait(w)
        obj2 = json.loads(w._input_text())
        ok2 = obj2 == {"a": 1, "b": "x"}
        return ok and ok2, f"{obj1} {obj2}"
    finally:
        w.close()
        for p in (yml, xml):
            try:
                os.remove(p)
            except OSError:
                pass


def large_file_async():
    path = os.path.join(TMP, "big.json")
    try:
        n = 65000
        data = "[" + ",".join('{"i":%d,"v":"abcdefghij"}' % i for i in range(n)) + "]"
        with open(path, "w", encoding="utf-8") as f:
            f.write(data)
        size = os.path.getsize(path)
        if size < jf.FluentBeautifier.ASYNC_LOAD_BYTES:
            return False, f"样本不够大：{size}"
        w = new_window()
        try:
            w.load_path(path)
            was_busy = w._busy or w._thread is not None
            wait(w, timeout=90)
            text = w._input_text()
            ok = was_busy and len(text) == len(data) and text[:20] == data[:20]
            ok2 = w._current_path == path
            return ok and ok2, f"{size} B busy={was_busy} loaded={len(text)}"
        finally:
            w.close()
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


# ---------------------------------------------------------------- 检查更新（不走网络）
def about_update_ok():
    import json_update
    fake = {"latest": "9.9", "tag": "v9.9", "url": "https://example.com/release",
            "notes": "", "newer": True, "current": jf.APP_VERSION}
    old = json_update.check_latest
    json_update.check_latest = lambda current: fake
    d = jf.AboutDialog(None)
    try:
        d.check_update()
        t0 = time.time()
        while time.time() - t0 < 5 and "有新版本" not in d.lbl_update.text():
            app.processEvents()
            time.sleep(0.01)
        ok = "有新版本 v9.9" in d.lbl_update.text()
        ok2 = d.btn_update.text() == "打开发布页" and d._update_url == "https://example.com/release"
        ok3 = d.btn_update.isEnabled()
        return ok and ok2 and ok3, d.lbl_update.text()
    finally:
        json_update.check_latest = old
        d.deleteLater()


def about_update_fail():
    import json_update
    old = json_update.check_latest

    def boom(current):
        raise RuntimeError("GitHub 接口限流，稍后再试")

    json_update.check_latest = boom
    d = jf.AboutDialog(None)
    try:
        d.check_update()
        t0 = time.time()
        while time.time() - t0 < 5 and "检查失败" not in d.lbl_update.text():
            app.processEvents()
            time.sleep(0.01)
        ok = "检查失败" in d.lbl_update.text() and "限流" in d.lbl_update.text()
        ok2 = d.btn_update.isEnabled() and d.btn_update.text() == "检查更新"
        return ok and ok2, d.lbl_update.text()
    finally:
        json_update.check_latest = old
        d.deleteLater()


def about_info():
    text = jf.AboutDialog.report_text()
    ok = jf.APP_VERSION in text and "运行时" in text and "设置目录" in text
    return ok, text[:60].replace("\n", " ")


def portable_flag():
    """便携模式：程序目录有 portable.flag 时配置写到旁边。用临时目录模拟。"""
    import json_ui_common
    with tempfile.TemporaryDirectory() as tmp:
        old_file = json_ui_common.__file__
        old_appdata = os.environ.get("APPDATA")
        try:
            json_ui_common.__file__ = os.path.join(tmp, "json_ui_common.py")
            os.environ["APPDATA"] = os.path.join(tmp, "appdata")
            path_normal = json_ui_common.settings_path()
            flag = os.path.join(tmp, "portable.flag")
            open(flag, "w").close()
            path_portable = json_ui_common.settings_path()
            dir_portable = json_ui_common.data_dir("X")
        finally:
            json_ui_common.__file__ = old_file
            if old_appdata is not None:
                os.environ["APPDATA"] = old_appdata
    ok = path_normal.endswith(os.path.join("JsonBeautifier", "fluent.ini"))
    ok2 = path_portable == os.path.join(os.path.dirname(json_ui_common.__file__), "JsonPro.ini") or \
        path_portable.endswith("JsonPro.ini")
    ok3 = "appdata" not in path_portable and dir_portable == tmp
    return ok and ok2 and ok3, f"{path_normal} | {path_portable}"


def main():
    case("G1 脱敏对话框", mask_dialog)
    case("G2 Mock 对话框", mock_dialog)
    case("G3 Mock（Schema）", mock_schema_dialog)
    case("G4 解码对话框", decode_dialog)
    case("G5 应用 Patch 对话框", apply_patch_dialog)
    case("G6 应用 Patch 报错", apply_patch_bad)
    case("G7 文本输入对话框", text_prompt)
    case("G8 设置中心与快捷键", settings_and_shortcuts)

    case("G9 英文界面往返", language_roundtrip)
    case("G10 编辑器配色", color_scheme)
    case("G11 字体/缩进线/补全开关", editor_options)

    case("G12 表格分页", table_pagination)

    case("G13 键名补全", autocomplete_keys)
    case("G14 字面量补全", autocomplete_literal)
    case("G15 关闭补全", autocomplete_disabled)

    case("G16 查找历史", find_history)
    case("G17 选区查找", focus_find_with_selection)
    case("G18 替换捕获组模板", replace_template)
    case("G19 查询收藏", query_bookmarks)

    case("G20 扁平化与展开", flatten_unflatten)
    case("G21 导出 XLSX", export_xlsx_cli_path)
    case("G22 对比导出 Patch", diff_export_patch)
    case("G23 导入 YAML / XML", import_yaml_xml)
    case("G24 大文件异步加载", large_file_async)

    case("G25 检查更新（有新版）", about_update_ok)
    case("G26 检查更新（失败）", about_update_fail)
    case("G27 版本信息", about_info)
    case("G28 便携模式", portable_flag)

    bad = [r for r in results if not r[1]]
    print(f"\n合计 {len(results)}，失败 {len(bad)}")
    for name, _, detail in bad:
        print(" -", name, "|", detail)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
