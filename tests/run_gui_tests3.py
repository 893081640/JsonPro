"""GUI 测试第三批：状态持久化 / 转换后保留命中 / 保存编码 / 大会话。"""
import json
import os
import sys
import tempfile
import time

TMP = os.path.join(tempfile.gettempdir(), "jpt", "gui3")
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
results = []


def case(name, fn):
    try:
        ok, detail = fn()
    except Exception as exc:  # noqa: BLE001
        import traceback
        ok, detail = False, f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=2)}"
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  <-- " + detail))


def new_window(persist=False):
    w = jf.FluentBeautifier()
    w._no_persist = not persist
    w.resize(1280, 860)
    w.show()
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


def patch(value):
    old = QFileDialog.getSaveFileName
    QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: value)
    return old


# 1 转换后「保留命中」写错内容
def keep_after_convert():
    w = new_window()
    try:
        w._replace_input('{"data":[{"id":1},{"id":2}],"x":1}')
        run(w, "format_json")
        w.query_edit.setText("$.data[*].id")
        run(w, "run_query")
        query_text = w._output_text
        target = os.path.join(TMP, "k.yaml")
        old = patch((target, ""))
        try:
            w.convert_to("yaml")
        finally:
            QFileDialog.getSaveFileName = old
        before = w.editor_in.toPlainText()
        w.keep_query_results()
        app.processEvents()
        got = w.editor_in.toPlainText()
        # 转成 YAML 后查询态已清，这里应拒绝写回并提示先查询
        return (got == before and got != query_text and any("先查询" in m for m in w._toast_history),
                f"保留命中写入了：{got[:60]!r}（查询结果是 {query_text[:30]!r}）")
    finally:
        w.close()


# 2 转换后再格式化（YAML 内容能否被识别）
def convert_then_format():
    w = new_window()
    try:
        w._replace_input('{"a":1}')
        run(w, "format_json")
        old = patch(("", ""))
        try:
            w.convert_to("yaml")
        finally:
            QFileDialog.getSaveFileName = old
        w.format_json()
        wait(w)
        return (w._last_obj == {"a": 1}, f"格式化后状态：{w.status_label.text()!r}")
    finally:
        w.close()


# 3 保存 UTF-8 BOM
def save_bom():
    w = new_window()
    try:
        w._replace_input('{"a":"中"}')
        run(w, "format_json")
        target = os.path.join(TMP, "bom.json")
        w.cmb_save_enc.setCurrentText("UTF-8 带 BOM")
        old = patch((target, ""))
        try:
            w.save_output()
        finally:
            QFileDialog.getSaveFileName = old
        raw = open(target, "rb").read()
        return (raw.startswith(b"\xef\xbb\xbf"), raw[:20])
    finally:
        w.close()


# 4 保存时不带扩展名
def save_no_ext():
    w = new_window()
    try:
        w._replace_input('{"a":1}')
        run(w, "format_json")
        target = os.path.join(TMP, "noext")
        for stale in (target, target + ".json"):
            if os.path.exists(stale):
                os.remove(stale)
        old = patch((target, ""))
        try:
            w.save_output()
        finally:
            QFileDialog.getSaveFileName = old
        files = [f for f in os.listdir(TMP) if f.startswith("noext")]
        ok = files == ["noext.json"] and json.loads(
            open(target + ".json", encoding="utf-8").read()) == {"a": 1}
        return (ok, f"实际文件：{files}")
    finally:
        w.close()


# 5 窗口状态持久化
def state_persist():
    w = new_window(persist=True)
    try:
        w.cmb_indent.setCurrentText("2 空格")
        w.sw_sort.setChecked(True)
        w.sw_hide.setChecked(True)
        w.edit_keys.setText("id")
        w._no_persist = False
        w.close()
        app.processEvents()
        w2 = new_window(persist=True)
        try:
            got = (w2.cmb_indent.currentText(), w2.sw_sort.isChecked(),
                   w2.sw_hide.isChecked(), w2.edit_keys.text())
            return (got == ("2 空格", True, True, "id"), str(got))
        finally:
            w2.close()
    finally:
        w._no_persist = True


# 6 大会话：输入 9 MB
def big_session():
    w = new_window()
    try:
        big = '{"s":"' + "x" * (9 * 1024 * 1024) + '"}'
        w._no_persist = False
        w._replace_input(big)
        t0 = time.time()
        w._save_session()
        cost = time.time() - t0
        size = os.path.getsize(jf.SESSION_FILE)
        return (cost < 5 and size < 20 * 1024 * 1024,
                f"耗时 {cost:.1f}s，会话 {size/1048576:.1f} MB")
    finally:
        w._no_persist = True
        w.close()


# 7 启动时读大会话
def load_big_session():
    t0 = time.time()
    os.environ["JB_NO_SESSION"] = "0"
    try:
        w = new_window()
    finally:
        os.environ["JB_NO_SESSION"] = "1"
    cost = time.time() - t0
    try:
        size = len(w.editor_in.toPlainText()) / 1048576
        dropped = "过大" in w.status_label.text() or "未" in w.status_label.text()
        return (cost < 10 and (size > 9 or (size < 0.1 and dropped)),
                f"启动 {cost:.1f}s，输入 {size:.1f} MB，状态：{w.status_label.text()[:40]!r}")
    finally:
        w.close()
        os.remove(jf.SESSION_FILE)


# 8 树形视图 10 万条
def tree_large():
    w = new_window()
    try:
        data = [{"id": i, "name": f"n{i}"} for i in range(100000)]
        w._replace_input(json.dumps(data))
        run(w, "format_json")
        t0 = time.time()
        w.set_out_view(True)
        app.processEvents()
        cost = time.time() - t0
        root = w.tree_out.tree.topLevelItem(0)
        return (cost < 5 and 1000 <= root.childCount() <= 1001,
                f"切换 {cost:.2f}s root_children={root.childCount()}")
    finally:
        w.close()


# 9 选项面板
def options_toggle():
    w = new_window()
    try:
        w.btn_options.setChecked(True)
        app.processEvents()
        shown = w.options_card.isVisible()
        w.btn_options.setChecked(False)
        app.processEvents()
        hidden = not w.options_card.isVisible()
        return (shown and hidden, f"{shown}/{hidden}")
    finally:
        w.close()


# 10 字段全不选：对话框层拦截
def field_none():
    w = new_window()
    try:
        w._replace_input('[{"a":1,"b":2}]')
        run(w, "format_json")

        class FakeDialog:
            def __init__(self, *a, **k):
                pass
            def exec(self):
                return True
            def selected_fields(self):
                return []
        old = jf.FieldDialog
        jf.FieldDialog = FakeDialog
        try:
            w._keep_fields = ["a"]
            w.pick_fields()
            app.processEvents()
        finally:
            jf.FieldDialog = old
        return (w._keep_fields == ["a"], f"全不选后 keep_fields={w._keep_fields}")
    finally:
        w.close()


# 11 清空是否可撤销（对照：写回可撤销）
def clear_undo():
    w = new_window()
    try:
        w._replace_input('{"x":1}')
        w.editor_in.setFocus()
        w.clear_all()
        app.processEvents()
        w.editor_in.undo()
        app.processEvents()
        return (w.editor_in.toPlainText() == '{"x":1}', f"撤销后：{w.editor_in.toPlainText()[:20]!r}")
    finally:
        w.close()


# 12 关闭标签是否能撤销/提示（无提示则内容直接丢）
def close_tab_loss():
    w = new_window()
    try:
        w._replace_input('{"lost":1}')
        n = w.tab_bar.count()
        w._close_tab(0)
        app.processEvents()
        return (w.editor_in.toPlainText() == "", f"关闭后内容={w.editor_in.toPlainText()!r}，标签数 {n}->{w.tab_bar.count()}")
    finally:
        w.close()


def main():
    case("I1 转换后保留命中写错内容", keep_after_convert)
    case("I2 转换后格式化", convert_then_format)
    case("I3 保存 UTF-8 BOM", save_bom)
    case("I4 保存无扩展名", save_no_ext)
    case("I5 窗口状态持久化", state_persist)
    case("I6 大会话保存", big_session)
    case("I7 大会话启动", load_big_session)
    case("I8 树形 10 万条", tree_large)
    case("I9 选项面板", options_toggle)
    case("I10 字段全不选被拦", field_none)
    case("I11 清空可撤销", clear_undo)
    case("I12 关闭标签丢内容", close_tab_loss)

    bad = [r for r in results if not r[1]]
    print(f"\n合计 {len(results)}，失败 {len(bad)}")
    for name, _, detail in bad:
        print(" -", name, "|", detail)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
