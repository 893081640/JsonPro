"""GUI 测试第四批：表格视图 / 查找选项 / 折叠 / 命令面板 / 生成 / 批量 / 取消 / 对比。"""
import json
import os
import sys
import tempfile
import time

TMP = os.path.join(tempfile.gettempdir(), "jpt", "gui4")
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

RECORDS = [{"id": 1, "名称": "甲", "tags": []},
           {"id": 2, "名称": "乙", "tags": ["x"]}]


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


def feed(w, obj):
    w._set_input_text(json.dumps(obj, ensure_ascii=False))
    run(w, "format_json")


# ---------------------------------------------------------------- 表格视图
def table_view():
    w = new_window()
    try:
        feed(w, RECORDS)
        w.set_out_view("table")
        model = w.table_out.table.model()
        if model.rowCount() != 2:
            return False, f"行数 {model.rowCount()}"
        if model.columnCount() != 3:
            return False, f"列数 {model.columnCount()}"
        model.setData(model.index(0, 1), "改了")
        if w._last_obj[0]["名称"] != "改了":
            return False, "对象没更新"
        if "改了" not in w.editor_out.toPlainText():
            return False, "文本没同步"
        return True, ""
    finally:
        w.close()


def table_scroll_restore():
    w = new_window()
    try:
        big = [{"i": i, "s": "x" * 20} for i in range(300)]
        feed(w, big)
        w.set_out_view("table")
        w.table_out.table.verticalScrollBar().setValue(50)
        state = w.table_out.scroll_state()
        w.table_out.table.verticalScrollBar().setValue(0)
        w.table_out.restore_scroll(state)
        value = w.table_out.table.verticalScrollBar().value()
        return value == 50, f"滚动恢复到 {value}"
    finally:
        w.close()


# ---------------------------------------------------------------- 查找 / 折叠 / 跳行
def find_options():
    w = new_window()
    try:
        # x / X / x1 三段：大小写、整词、正则各能验出区别
        w.editor_out.setPlainText('{"a":"x","b":"X","c":"x1"}')
        w._set_find_scope("out")
        w.editor_out.set_find_query('"x"', case=False, whole=False, regex=False)
        if w.editor_out.match_count() != 2:
            return False, f"不区分大小写命中 {w.editor_out.match_count()}"
        w.editor_out.set_find_query('"x"', case=True, whole=False, regex=False)
        if w.editor_out.match_count() != 1:
            return False, f"区分大小写命中 {w.editor_out.match_count()}"
        w.editor_out.set_find_query("x", case=True, whole=True, regex=False)
        if w.editor_out.match_count() != 1:
            return False, f"整词命中 {w.editor_out.match_count()}"
        w.editor_out.set_find_query("x", case=False, whole=True, regex=False)
        if w.editor_out.match_count() != 2:
            return False, f"整词+不区分命中 {w.editor_out.match_count()}"
        w.editor_out.set_find_query('"[xX]"', regex=True)
        if w.editor_out.match_count() != 2:
            return False, f"正则命中 {w.editor_out.match_count()}"
        try:
            w.editor_out.set_find_query("(", regex=True)
        except ValueError:
            return True, ""
        return False, "坏正则没报错"
    finally:
        w.close()


def find_navigation():
    w = new_window()
    try:
        w.editor_out.setPlainText('{\n "a": 1\n}\n{\n "a": 2\n}')
        w._set_find_scope("out")
        w._apply_find('"a"')
        if w.editor_out.match_count() != 2:
            return False, f"命中 {w.editor_out.match_count()}"
        before = w.editor_out.current_match()
        w._find_step(1)
        after = w.editor_out.current_match()
        return before != after, f"跳转前后都是 {before}"
    finally:
        w.close()


def folds_and_goto():
    w = new_window()
    try:
        w._set_input_text('{\n  "a": [\n    1,\n    2\n  ],\n  "b": 2\n}')
        w.toggle_folds()
        if not w.editor_in._folds:
            return False, "折叠全部没生效"
        w.toggle_folds()
        if w.editor_in._folds:
            return False, "展开全部没生效"
        w._goto_line(3)
        if w.editor_in.textCursor().blockNumber() != 3:
            return False, f"跳到了 {w.editor_in.textCursor().blockNumber()}"
        return True, ""
    finally:
        w.close()


# ---------------------------------------------------------------- 命令面板
def palette():
    w = new_window()
    try:
        acts = w._actions_index()
        if len(acts) < 25:
            return False, f"动作只有 {len(acts)} 条"
        for title, _c, _s, cb in acts:
            if not callable(cb):
                return False, f"{title} 回调不可调用"
        dlg = jf.CommandPalette(acts, w)
        try:
            dlg._filter("yaml")
            if dlg.list.count() < 1:
                return False, "搜 yaml 没结果"
            dlg._filter("不可能存在的动作名")
            if dlg.list.count() != 0:
                return False, "搜不到还有残留项"
        finally:
            dlg.deleteLater()
        return True, ""
    finally:
        w.close()


# ---------------------------------------------------------------- 生成模型 / Schema
def codegen():
    w = new_window()
    try:
        dlg = jf.CodeGenDialog({"code": 0, "data": RECORDS}, w)
        try:
            if "interface" not in dlg.code and "type" not in dlg.code:
                return False, "TypeScript 没生成"
            dlg.cmb_lang.setCurrentIndex(3)
            if "class Root" not in dlg.code:
                return False, "Python 没生成"
        finally:
            dlg.deleteLater()
        return True, ""
    finally:
        w.close()


def schema_gen():
    w = new_window()
    try:
        sample = {"id": 1, "mail": "a@b.com", "kind": "a"}
        dlg = jf.SchemaGenDialog(sample, w)
        try:
            schema = dict(dlg.schema)
            if not str(schema.get("$schema", "")).endswith("2020-12/schema"):
                return False, f"$schema={schema.get('$schema')}"
            props = schema.get("properties") or {}
            if "id" not in props or "mail" not in props:
                return False, f"缺字段：{list(props)}"
            if props["mail"].get("format") != "email":
                return False, "email 格式没识别"
        finally:
            dlg.deleteLater()

        sd = jf.SchemaDialog(sample, "", w)
        try:
            if not hasattr(sd, "btn_infer"):
                return False, "校验对话框缺「从数据推断」"
            sd._check_with(schema, "内存")
            if "通过" not in sd.lbl_summary.text():
                return False, sd.lbl_summary.text()
        finally:
            sd.deleteLater()
        return True, ""
    finally:
        w.close()


# ---------------------------------------------------------------- 批量
def batch_dialog():
    src = os.path.join(TMP, "batch_in")
    out = os.path.join(TMP, "batch_out")
    for d in (src, out):
        os.makedirs(d, exist_ok=True)
    good = os.path.join(src, "good.json")
    bad = os.path.join(src, "bad.json")
    with open(good, "w", encoding="utf-8") as f:
        f.write('{"a":1}')
    with open(bad, "w", encoding="utf-8") as f:
        f.write('{"a":1,}')                     # 尾逗号，靠修复救回来

    w = new_window()
    try:
        dlg = jf.BatchDialog(src, w)
        try:
            dlg._add([good, bad])
            dlg.edit_out.setText(out)
            dlg.chk_repair.setChecked(True)
            dlg.start()
            deadline = time.time() + 60
            while dlg._worker is not None and time.time() < deadline:
                app.processEvents()
                time.sleep(0.01)
            app.processEvents()
        finally:
            dlg.reject()
            dlg.deleteLater()
        made = [n for n in os.listdir(out) if n.endswith(".json")]
        return len(made) == 2, f"输出 {made}"
    finally:
        w.close()


# ---------------------------------------------------------------- 取消
def cancel_task():
    w = new_window()
    try:
        marker = {"done": False}

        def slow(progress=None, cancel=None):
            for _i in range(400):
                if cancel and cancel():
                    raise jf.TaskCancelled()
                time.sleep(0.002)
            marker["done"] = True
            return 1

        w._run(slow, lambda _r: None, message="取消测试")
        w._cancel_task()
        deadline = time.time() + 30
        while w._thread is not None and time.time() < deadline:
            app.processEvents()
            time.sleep(0.004)
        if marker["done"]:
            return False, "取消后还是跑完了"
        if w._busy:
            return False, "取消后仍是忙碌态"
        return True, ""
    finally:
        w.close()


def cancel_pipeline():
    stop = jf.threading.Event()
    stop.set()
    try:
        jf.run_pipeline('{"a":1}', cancel=stop.is_set)
    except jf.TaskCancelled:
        return True, ""
    return False, "pipeline 没在检查点停下"


# ---------------------------------------------------------------- 对比
def diff_view():
    w = new_window()
    try:
        d = jf.DiffDialog('{"a":1,"b":2,"c":3}', w)
        try:
            d.editor_right.setPlainText('{"a":1,"b":9,"c":3,"d":4}')
            d.compare()
            total = len(d._changes)
            if total < 2:
                return False, f"差异只有 {total} 条"
            d.cmb_kind.setCurrentText(jf.ADDED)
            added = len(d._filtered_changes())
            if not 0 < added < total:
                return False, f"新增筛选 {added}/{total}"
            if d.result.topLevelItemCount() != added:
                return False, "表格没跟着筛"
            d.cmb_kind.setCurrentText("全部变更")
            d.chk_unified.setChecked(True)
            if d.stack.currentIndex() != 1:
                return False, "只看差异没切到统一视图"
            if "变更" not in d.unified.toPlainText():
                return False, "统一视图是空的"
            d.chk_unified.setChecked(False)
            html = d._report_html()
            if "<table>" not in html or "JSON 对比报告" not in html:
                return False, "HTML 报告不完整"
            return True, ""
        finally:
            d.deleteLater()
    finally:
        w.close()


def diff_sync_scroll():
    w = new_window()
    try:
        d = jf.DiffDialog("", w)
        try:
            d.editor_left.setPlainText("\n".join(str(i) for i in range(400)))
            d.editor_right.setPlainText("\n".join(str(i) for i in range(200)))
            d.chk_sync.setChecked(True)
            d.editor_left.verticalScrollBar().setValue(100)
            if d.editor_right.verticalScrollBar().value() <= 0:
                return False, "同步滚动没生效"
            d.chk_sync.setChecked(False)
            d.editor_right.verticalScrollBar().setValue(0)
            d.editor_left.verticalScrollBar().setValue(200)
            if d.editor_right.verticalScrollBar().value() != 0:
                return False, "关掉同步还在跟"
            return True, ""
        finally:
            d.deleteLater()
    finally:
        w.close()


# ---------------------------------------------------------------- 复制为
def copy_as_formats():
    w = new_window()
    try:
        w._set_input_text('{"a":1,"b":"x"}')
        w.editor_in.copy_as_format("sql")
        clip = QApplication.clipboard().text()
        if "INSERT INTO" not in clip:
            return False, clip[:60]
        w.editor_in.copy_as_format("escaped")
        clip = QApplication.clipboard().text()
        if not clip.startswith('"'):
            return False, clip[:60]
        w._set_input_text("不是 JSON")
        marked = QApplication.clipboard().text()
        w.editor_in.copy_as_format("sql")
        if QApplication.clipboard().text() != marked:
            return False, "非 JSON 也写进剪贴板了"
        return True, ""
    finally:
        w.close()


# ---------------------------------------------------------------- 视图记忆
def view_memory():
    w = new_window()
    try:
        feed(w, RECORDS)
        w.set_out_view("table")
        base = w._active_doc
        other = w.new_tab(quiet=True)
        if other <= base:
            return False, f"没新建标签 {other}/{base}"
        w.set_out_view("text")
        w.tab_bar.setCurrentIndex(base)
        app.processEvents()
        if w.out_stack.currentIndex() != 2:
            return False, f"切回来是 index {w.out_stack.currentIndex()}"
        return True, ""
    finally:
        w.close()


# ---------------------------------------------------------------- 密度自适应
def density():
    w = new_window()
    try:
        w.resize(1000, 500)
        app.processEvents()
        if w.query_hint.isVisible():
            return False, "窄窗口下提示还没收"
        w.resize(1400, 900)
        app.processEvents()
        if not w.query_hint.isVisibleTo(w):
            return False, "宽窗口下提示没回来"
        return True, ""
    finally:
        w.close()


def version_in_ui():
    w = new_window()
    try:
        if jf.APP_VERSION not in w.windowTitle():
            return False, f"标题没有版本号：{w.windowTitle()}"
        if w.ver_label.text() != f"v{jf.APP_VERSION}":
            return False, f"状态栏：{w.ver_label.text()}"
        if jf.APP_VERSION not in w.empty_state.ver_label.text():
            return False, "空状态页没有版本号"
        if jf.APP_TITLE != f"{jf.APP_NAME} v{jf.APP_VERSION}":
            return False, jf.APP_TITLE

        dlg = jf.AboutDialog(w)
        try:
            report = dlg.report_text()
            if f"版本：{jf.APP_VERSION}" not in report:
                return False, report
            if "Python" not in report or "PySide6" not in report:
                return False, report
            dlg.copy_report()
            if jf.APP_VERSION not in QApplication.clipboard().text():
                return False, "复制版本信息没进剪贴板"
            if dlg.yesButton.text() != "已复制":
                return False, dlg.yesButton.text()
        finally:
            dlg.deleteLater()

        if not callable(getattr(w, "show_about", None)):
            return False, "缺少 show_about"
        if not any("关于" in a[0] for a in w._actions_index()):
            return False, "命令面板没有「关于」"
        return True, ""
    finally:
        w.close()


def main():
    case("J1 表格视图就地编辑", table_view)
    case("J2 表格滚动状态", table_scroll_restore)
    case("J3 查找大小写/整词/正则", find_options)
    case("J4 查找上下跳转", find_navigation)
    case("J5 折叠与跳行", folds_and_goto)
    case("J6 命令面板", palette)
    case("J7 生成模型代码", codegen)
    case("J8 生成 Schema", schema_gen)
    case("J9 批量处理", batch_dialog)
    case("J10 取消后台任务", cancel_task)
    case("J11 pipeline 检查点取消", cancel_pipeline)
    case("J12 对比过滤与统一视图", diff_view)
    case("J13 对比同步滚动", diff_sync_scroll)
    case("J14 复制为", copy_as_formats)
    case("J15 视图状态记忆", view_memory)
    case("J16 密度自适应", density)
    case("J17 版本号显示", version_in_ui)

    bad = [r for r in results if not r[1]]
    print(f"\n合计 {len(results)}，失败 {len(bad)}")
    for name, _, detail in bad:
        print(" -", name, "|", detail)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
