# -*- coding: utf-8 -*-
"""D3 / D4 / D5 / D11 / D12 / D13 的界面级验证。"""
import os
import sys
import time

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["JB_NO_SESSION"] = "1"
os.environ["APPDATA"] = os.path.join(os.environ["TEMP"], "jpt2", "appdata")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication, QFileDialog  # noqa: E402

import json_beautifier_fluent as jf  # noqa: E402

jf.SESSION_FILE = os.path.join(os.environ["TEMP"], "jpt2", "s.json")
app = QApplication([])
win = jf.FluentBeautifier()
win._no_persist = True
win.show()
app.processEvents()

fails = []


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(label)


def settle(sec=0.6):
    t0 = time.time()
    while time.time() - t0 < sec:
        app.processEvents()
        time.sleep(0.01)


def do_repair(text, wait_before):
    win.clear_all()
    win._replace_input(text)
    if wait_before:
        settle(wait_before)
    win.repair_json()
    t0 = time.time()
    while win._busy and time.time() - t0 < 20:
        app.processEvents()
        time.sleep(0.01)
    settle(1.2)
    return win.report_card.isVisible(), win.report_meta.text()


print("== D3 粘贴后立刻修复，报告不能被防抖定时器清掉 ==")
vis_now, meta_now = do_repair('{a:1,"b":[1,2,],}', 0)
vis_late, _ = do_repair('{a:1,"b":[1,2,],}', 0.6)
check("立刻修复后报告仍在", vis_now, f"visible={vis_now} meta={meta_now!r}")
check("延后修复也正常", vis_late)
check("报告文案不是「0 处已修复」", "0 处已修复" not in meta_now, meta_now)

print("\n== D13 重复键报告文案 ==")
vis, meta = do_repair('{"a":1,"a":2}', 0)
check("重复键报告可见", vis)
check("文案说已保留最后一个", "保留最后一个" in meta, meta)
check("不再出现「需手工处理」", "需手工处理" not in meta, meta)
print("   meta =", meta)

print("\n== D4 查询后转 YAML，「仅保留命中」不能把 YAML 写回输入 ==")
win.clear_all()
win._replace_input('{"data":[{"id":1},{"id":2}]}')
win.query_edit.setText("$.data[*].id")
win.run_query()
t0 = time.time()
while win._busy and time.time() - t0 < 10:
    app.processEvents()
    time.sleep(0.01)
settle(0.2)
old_save = QFileDialog.getSaveFileName
QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: ("", ""))
try:
    win.convert_to("yaml")
finally:
    QFileDialog.getSaveFileName = old_save
settle(0.2)
before = win.editor_in.toPlainText()
win.keep_query_results()
after = win.editor_in.toPlainText()
check("转 YAML 后输入没被改写", before == after, after[:60])
check("提示先查询一次", win._query_text == "")

print("\n== D5 清空可撤销 ==")
win.clear_all()
win._replace_input('{"k":1}')
settle(0.1)
win.clear_all()
check("清空后输入为空", win.editor_in.toPlainText() == "")
win.editor_in.setFocus()
win.editor_in.undo()
check("Ctrl+Z 能撤回清空", win.editor_in.toPlainText() == '{"k":1}', win.editor_in.toPlainText()[:40])

print("\n== D5 关标签要确认 ==")
win._no_confirm = False
win._no_persist = False          # 真实用户就是这个状态，确认框才会出现
win._replace_input('{"guard":1}')
settle(0.1)
calls = {"n": 0}
old_exec = jf.DiscardDialog.exec


def fake_exec_no(self):
    calls["n"] += 1
    return 0


def fake_exec_yes(self):
    calls["n"] += 1
    return 1


jf.DiscardDialog.exec = fake_exec_no
try:
    win._close_tab(win._active_doc)
finally:
    jf.DiscardDialog.exec = old_exec
check("取消时标签还在", len(win._docs) == 1 and win.editor_in.toPlainText() == '{"guard":1}',
      f"docs={len(win._docs)} text={win.editor_in.toPlainText()[:30]}")
check("确实问过一次", calls["n"] == 1, str(calls))

print("\n== D12 关掉唯一标签后标题回到「未命名 1」 ==")
jf.DiscardDialog.exec = fake_exec_yes
try:
    win._close_tab(win._active_doc)
finally:
    jf.DiscardDialog.exec = old_exec
check("标题是未命名 1", win.tab_bar.tabText(0) == "未命名 1", win.tab_bar.tabText(0))
check("输入已清空", win.editor_in.toPlainText() == "")
# 空页关闭不该再问
calls["n"] = 0
jf.DiscardDialog.exec = fake_exec_no
try:
    win._close_tab(0)
finally:
    jf.DiscardDialog.exec = old_exec
check("空页关闭不弹确认", calls["n"] == 0, str(calls))

print("\n== D11 解析失败要写原因 ==")
win._no_confirm = True
win.clear_all()
win._replace_input("[" * 1500 + "1" + "]" * 1500)
win.format_json()
t0 = time.time()
while win._busy and time.time() - t0 < 20:
    app.processEvents()
    time.sleep(0.01)
settle(0.3)
status = win.status_label.text()
check("状态栏不是「第 ? 行」", "第 ? 行" not in status and status.strip() != "", status)
check("状态栏带原因", "解析失败" in status and len(status) > 6, status)
print("   status =", status)

# 语法错误（带行号）
win.clear_all()
win._replace_input('{"a": 1,\n "b": }')
win.format_json()
t0 = time.time()
while win._busy and time.time() - t0 < 20:
    app.processEvents()
    time.sleep(0.01)
settle(0.3)
print("   status2 =", win.status_label.text())
check("带行号时也带原因", "解析失败" in win.status_label.text() and "第" in win.status_label.text())

win._no_confirm = True
win.close()
print("\n失败项:", fails or "无")
sys.exit(1 if fails else 0)
