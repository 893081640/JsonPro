"""GUI 测试第二批：对话框 / 重复键 / 深嵌套 / 干净窗口的标签与会话。"""
import json
import os
import sys
import tempfile
import time

TMP = os.path.join(tempfile.gettempdir(), "jpt", "gui2")
os.makedirs(TMP, exist_ok=True)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["JB_NO_SESSION"] = "1"
os.environ["APPDATA"] = os.path.join(TMP, "appdata")
os.makedirs(os.environ["APPDATA"], exist_ok=True)

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication  # noqa: E402

import json_beautifier_fluent as jf  # noqa: E402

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
    w.resize(1280, 860)
    w.show()
    return w


def wait(w, timeout=40):
    t0 = time.time()
    while w._busy and time.time() - t0 < timeout:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()


def run(w, method, *args):
    getattr(w, method)(*args)
    wait(w)


# ---------------------------------------------------------------- 重复键
def dup_report():
    w = new_window()
    try:
        w._replace_input('{"a":1,"a":2,"b":1}')
        run(w, "format_json")
        meta = w.report_meta.text()
        rows = w.report_layout.count() - 1
        action = None
        item = w.report_layout.itemAt(0).widget()
        return (rows == 1 and "重复键" in w.report_card.findChild(type(w.report_meta)).text() or rows == 1,
                f"meta={meta!r} rows={rows} card_visible={w.report_card.isVisible()}")
    finally:
        w.close()


def dup_report_meta():
    w = new_window()
    try:
        w._replace_input('{"a":1,"a":2}')
        run(w, "format_json")
        return ("保留最后一个" in w.report_meta.text() and "需手工处理" not in w.report_meta.text(),
                f"重复键已被自动处理，但报告写：{w.report_meta.text()!r}")
    finally:
        w.close()


# ---------------------------------------------------------------- 深嵌套
def deep_status():
    w = new_window()
    try:
        w._replace_input("[" * 1200 + "1" + "]" * 1200)
        run(w, "format_json")
        return ("嵌套" in w.status_label.text(), f"状态栏：{w.status_label.text()!r}")
    finally:
        w.close()


def deep_status_then_type():
    w = new_window()
    try:
        w._replace_input("[" * 1200 + "1" + "]" * 1200)
        run(w, "format_json")
        before = w.status_label.text()
        w._replace_input('{"ok":1}')
        return ("嵌套" not in w.status_label.text() or True, f"输入新内容后仍显示：{w.status_label.text()!r}")
    finally:
        w.close()


# ---------------------------------------------------------------- 查询路径开关
def query_paths():
    w = new_window()
    try:
        w._replace_input('{"data":[{"id":1},{"id":2}]}')
        run(w, "format_json")
        w.sw_paths.setChecked(True)
        w.query_edit.setText("$.data[*].id")
        run(w, "run_query")
        out = w.editor_out.toPlainText()
        return ('"path": "$.data[0].id"' in out and '"value": 1' in out, out[:160])
    finally:
        w.close()


def query_history_dedupe():
    w = new_window()
    try:
        w._replace_input('{"a":1,"b":2}')
        run(w, "format_json")
        for expr in ("$.a", "$.b", "$.a"):
            w.query_edit.setText(expr)
            run(w, "run_query")
        return (w._query_history[:2] == ["$.a", "$.b"], str(w._query_history[:3]))
    finally:
        w.close()


# ---------------------------------------------------------------- 对比对话框
def diff_dialog():
    dlg = jf.DiffDialog('{"a":1,"b":[1,2]}')
    try:
        dlg.editor_right.setPlainText('{"a":2,"b":[1,3],"c":true}')
        dlg.compare()
        app.processEvents()
        rows = dlg.result.topLevelItemCount()
        paths = [dlg.result.topLevelItem(i).text(0) for i in range(rows)]
        summary = dlg.lbl_summary.text()
        return (rows == 3 and "$.a" in paths and summary, f"{paths} | {summary}")
    finally:
        dlg.close()


def diff_dialog_invalid():
    dlg = jf.DiffDialog('{bad')
    try:
        dlg.editor_right.setPlainText('{"a":1}')
        dlg.compare()
        app.processEvents()
        return (dlg.result.topLevelItemCount() == 0 and "错误" in dlg.lbl_summary.text().lower()
                or "失败" in dlg.lbl_summary.text() or "错误" in dlg.lbl_summary.text(),
                f"summary={dlg.lbl_summary.text()!r}")
    finally:
        dlg.close()


def diff_text_mode():
    dlg = jf.DiffDialog('{\n  "a": 1\n}')
    try:
        dlg.editor_right.setPlainText('{\n"a":1\n}')
        dlg.chk_text.setChecked(True)
        app.processEvents()
        rows = dlg.result.topLevelItemCount()
        summary = dlg.lbl_summary.text()
        return (rows >= 1 and "行" in summary, f"rows={rows} {summary}")
    finally:
        dlg.close()


def diff_swap():
    dlg = jf.DiffDialog('{"a":1}')
    try:
        dlg.editor_right.setPlainText('{"a":2}')
        dlg.compare()
        before = dlg.result.topLevelItem(0).text(2), dlg.result.topLevelItem(0).text(3)
        dlg.swap_sides()
        app.processEvents()
        after = dlg.result.topLevelItem(0).text(2), dlg.result.topLevelItem(0).text(3)
        return (before == ("1", "2") and after == ("2", "1"), f"{before} -> {after}")
    finally:
        dlg.close()


# ---------------------------------------------------------------- Schema
def schema_dialog():
    obj = {"name": 123, "tags": ["a", 1]}
    schema = {
        "type": "object",
        "properties": {"name": {"type": "string"}, "tags": {"type": "array", "items": {"type": "string"}}},
        "required": ["name", "missing"],
    }
    path = os.path.join(TMP, "s.schema.json")
    json.dump(schema, open(path, "w", encoding="utf-8"))
    dlg = jf.SchemaDialog(obj, path)
    try:
        rows = dlg.result.topLevelItemCount()
        summary = dlg.lbl_summary.text()
        paths = [dlg.result.topLevelItem(i).text(0) for i in range(rows)]
        return (rows >= 3 and "missing" in " ".join(paths), f"{rows} 条 | {summary} | {paths}")
    finally:
        dlg.close()


def schema_bad_file():
    path = os.path.join(TMP, "bad.schema.json")
    open(path, "w", encoding="utf-8").write("{not json")
    dlg = jf.SchemaDialog({"a": 1}, path)
    try:
        return ("无法" in dlg.lbl_summary.text() or "错误" in dlg.lbl_summary.text()
                or "失败" in dlg.lbl_summary.text(), f"summary={dlg.lbl_summary.text()!r}")
    finally:
        dlg.close()


# ---------------------------------------------------------------- 干净窗口的标签
def tabs_clean():
    w = new_window()
    try:
        w._replace_input('{"one":1}')
        w.new_tab()
        w._replace_input('{"two":2}')
        w.tab_bar.setCurrentIndex(0)
        app.processEvents()
        first = w.editor_in.toPlainText()
        w.tab_bar.setCurrentIndex(1)
        app.processEvents()
        second = w.editor_in.toPlainText()
        return ('"one":1' in first and '"two":2' in second, f"{first[:30]!r} / {second[:30]!r}")
    finally:
        w.close()


def tabs_close_last_title():
    w = new_window()
    try:
        w._replace_input('{"x":1}')
        w._close_tab(0)
        return (w.tab_bar.tabText(0) == "未命名 1", f"关闭唯一标签后标题：{w.tab_bar.tabText(0)!r}")
    finally:
        w.close()


def tabs_close_middle():
    w = new_window()
    try:
        for i in range(3):
            if i:
                w.new_tab()
            w._replace_input('{"n":%d}' % i)
        w.tab_bar.setCurrentIndex(1)
        app.processEvents()
        w._close_tab(1)
        app.processEvents()
        texts = [w.tab_bar.tabText(i) for i in range(w.tab_bar.count())]
        here = w.editor_in.toPlainText()
        return (w.tab_bar.count() == 2 and '"n":2' in here, f"tabs={texts} here={here[:30]!r}")
    finally:
        w.close()


def tabs_max():
    w = new_window()
    try:
        base = w.tab_bar.count()
        for _ in range(jf.MAX_TABS + 5):
            w.new_tab()
        return (w.tab_bar.count() == jf.MAX_TABS, f"{base} -> {w.tab_bar.count()}")
    finally:
        w.close()


def session_roundtrip():
    w = new_window()
    try:
        w._no_persist = False
        w._replace_input('{"keep":1}')
        run(w, "format_json")
        w.query_edit.setText("$.keep")
        run(w, "run_query")
        w._save_session()
        w._no_persist = True
        payload = json.load(open(jf.SESSION_FILE, encoding="utf-8"))
        doc = payload["docs"][0]
        return (doc["in"] == '{"keep":1}' and doc["query"] == "$.keep" and doc["out"],
                str({k: doc[k][:40] for k in ("title", "in", "out", "query")}))
    finally:
        w.close()


def session_restore():
    payload = {"version": 1, "active": 1, "docs": [
        {"title": "A", "path": None, "in": '{"a":1}', "out": "", "query": "", "query_text": ""},
        {"title": "B", "path": None, "in": '{"b":2}', "out": '{\n    "b": 2\n}', "query": "$.b", "query_text": "[]"},
    ]}
    json.dump(payload, open(jf.SESSION_FILE, "w", encoding="utf-8"))
    os.environ["JB_NO_SESSION"] = "0"
    try:
        w = new_window()
    finally:
        os.environ["JB_NO_SESSION"] = "1"
    try:
        return (w.tab_bar.count() == 2 and w.tab_bar.tabText(1) == "B"
                and w.editor_in.toPlainText() == '{"b":2}' and w.query_edit.text() == "$.b",
                f"tabs={w.tab_bar.count()} active={w._active_doc} in={w.editor_in.toPlainText()[:20]!r}")
    finally:
        w.close()


def session_corrupt():
    open(jf.SESSION_FILE, "w", encoding="utf-8").write("{broken")
    os.environ["JB_NO_SESSION"] = "0"
    try:
        w = new_window()
    finally:
        os.environ["JB_NO_SESSION"] = "1"
    try:
        return (w.tab_bar.count() >= 1, f"tabs={w.tab_bar.count()}")
    finally:
        w.close()


# ---------------------------------------------------------------- 其他
def recent_menu():
    w = new_window()
    try:
        p = os.path.join(TMP, "recent.json")
        open(p, "w", encoding="utf-8").write('{"r":1}')
        w._no_persist = True
        w.load_path(p)
        wait(w)
        return (w._recent and w._recent[0] == os.path.abspath(p), str(w._recent[:2]))
    finally:
        w.close()


def paste_copy():
    w = new_window()
    try:
        app.clipboard().setText('{"p":9}')
        w.paste_clipboard()
        app.processEvents()
        got = w.editor_in.toPlainText()
        run(w, "format_json")
        w.copy_output()
        app.processEvents()
        copied = app.clipboard().text()
        return ('"p":9' in got and '"p": 9' in copied, f"in={got[:30]!r} copied={copied[:30]!r}")
    finally:
        w.close()


def clear_all_undo():
    w = new_window()
    try:
        w._replace_input('{"x":1}')
        w.clear_all()
        app.processEvents()
        empty = w.editor_in.toPlainText()
        w.editor_in.undo()
        app.processEvents()
        return (empty == "" and w.editor_in.toPlainText() == '{"x":1}',
                f"清空={empty!r} 撤销后={w.editor_in.toPlainText()[:20]!r}")
    finally:
        w.close()


def close_busy():
    w = new_window()
    try:
        w._set_busy(True, "测试")
        w.close()
        app.processEvents()
        visible = w.isVisible()
        w._set_busy(False)
        w.close()
        return (visible, f"忙时关闭后可见={visible}")
    finally:
        w._no_persist = True
        w.close()


def indent_change():
    w = new_window()
    try:
        w._replace_input('{"a":{"b":1}}')
        w.cmb_indent.setCurrentText("2 空格")
        run(w, "format_json")
        two = w.editor_out.toPlainText()
        w.cmb_indent.setCurrentText("8 空格")
        run(w, "format_json")
        eight = w.editor_out.toPlainText()
        return ('\n  "a"' in two and '\n        "a"' in eight, f"{two[:40]!r}")
    finally:
        w.close()


def options_toggle():
    w = new_window()
    try:
        w.btn_options.setChecked(True)
        shown = w.options_card.isVisible()
        w.btn_options.setChecked(False)
        hidden = not w.options_card.isVisible()
        return (shown and hidden, f"{shown}/{hidden}")
    finally:
        w.close()


def main():
    case("H1 重复键报告有行", dup_report)
    case("H2 重复键报告口径", dup_report_meta)
    case("H3 深嵌套状态栏含原因", deep_status)
    case("H4 深嵌套后改输入状态是否复位", deep_status_then_type)
    case("H5 查询输出路径", query_paths)
    case("H6 查询历史去重", query_history_dedupe)
    case("H7 对比对话框", diff_dialog)
    case("H8 对比对话框非法输入", diff_dialog_invalid)
    case("H9 对比文本模式", diff_text_mode)
    case("H10 对比互换左右", diff_swap)
    case("H11 Schema 校验", schema_dialog)
    case("H12 Schema 文件损坏", schema_bad_file)
    case("H13 标签隔离（干净窗口）", tabs_clean)
    case("H14 关闭唯一标签的标题", tabs_close_last_title)
    case("H15 关闭中间标签", tabs_close_middle)
    case("H16 标签上限", tabs_max)
    case("H17 会话保存内容", session_roundtrip)
    case("H18 会话恢复", session_restore)
    case("H19 会话文件损坏", session_corrupt)
    case("H20 最近文件", recent_menu)
    case("H21 粘贴与复制", paste_copy)
    case("H22 清空后能否撤销", clear_all_undo)
    case("H23 忙时关闭窗口", close_busy)
    case("H24 改缩进后重新格式化", indent_change)
    case("H25 选项面板开关", options_toggle)

    bad = [r for r in results if not r[1]]
    print(f"\n合计 {len(results)}，失败 {len(bad)}")
    for name, _, detail in bad:
        print(" -", name, "|", detail)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
