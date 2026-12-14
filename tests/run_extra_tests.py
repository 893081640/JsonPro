"""补测：对比报告导出 / CSV 导入异常 / CLI 混合输入与 --csv --query。"""
import json
import os
import subprocess
import sys
import tempfile

TMP = os.path.join(tempfile.gettempdir(), "jpt", "extra")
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

ROOT = str(__import__("pathlib").Path(__file__).resolve().parents[1])
PY = sys.executable


def case(name, fn):
    try:
        ok, detail = fn()
    except Exception as exc:  # noqa: BLE001
        import traceback
        ok, detail = False, f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=2)}"
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  <-- " + detail))


def cli(args, stdin=None):
    p = subprocess.run([PY, os.path.join(ROOT, "json_beautifier.py")] + args,
                       input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       stdin=None if stdin is not None else subprocess.DEVNULL)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


# ---------------------------------------------------------------- 对比报告
def diff_export():
    dlg = jf.DiffDialog('{"a":1,"b":2}')
    try:
        dlg.editor_right.setPlainText('{"a":9}')
        dlg.compare()
        app.processEvents()
        target = os.path.join(TMP, "report.txt")
        old = QFileDialog.getSaveFileName
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (target, ""))
        try:
            dlg.export_report()
        finally:
            QFileDialog.getSaveFileName = old
        text = open(target, encoding="utf-8").read()
        return ("$.a" in text and "$.b" in text, text[:200])
    finally:
        dlg.close()


def diff_copy():
    dlg = jf.DiffDialog('{"a":1}')
    try:
        dlg.editor_right.setPlainText('{"a":2}')
        dlg.compare()
        app.processEvents()
        dlg.copy_report()
        app.processEvents()
        clip = app.clipboard().text()
        return ("$.a" in clip, clip[:160])
    finally:
        dlg.close()


def diff_export_no_changes():
    dlg = jf.DiffDialog('{"a":1}')
    try:
        dlg.editor_right.setPlainText('{"a":1}')
        dlg.compare()
        app.processEvents()
        target = os.path.join(TMP, "empty.txt")
        old = QFileDialog.getSaveFileName
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (target, ""))
        try:
            dlg.export_report()
        finally:
            QFileDialog.getSaveFileName = old
        return (True, f"exists={os.path.exists(target)}")
    finally:
        dlg.close()


# ---------------------------------------------------------------- CSV 导入异常
def csv_empty():
    path = os.path.join(TMP, "empty.csv")
    open(path, "w").write("")
    w = jf.FluentBeautifier()
    w._no_persist = True
    w.show()
    try:
        old = QFileDialog.getOpenFileName
        QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (path, ""))
        try:
            w.import_csv()
            app.processEvents()
        finally:
            QFileDialog.getOpenFileName = old
        return (w.editor_in.toPlainText() == "" and "失败" in w.status_label.text(),
                f"status={w.status_label.text()!r}")
    finally:
        w.close()


def csv_header_only():
    path = os.path.join(TMP, "head.csv")
    open(path, "w").write("a,b\n")
    w = jf.FluentBeautifier()
    w._no_persist = True
    w.show()
    try:
        old = QFileDialog.getOpenFileName
        QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (path, ""))
        try:
            w.import_csv()
            app.processEvents()
        finally:
            QFileDialog.getOpenFileName = old
        return ("失败" in w.status_label.text(), w.status_label.text())
    finally:
        w.close()


# ---------------------------------------------------------------- CLI 补充
def cli_dash_mixed():
    p = os.path.join(TMP, "m.json")
    open(p, "w", encoding="utf-8").write('{"file":1}')
    rc, out, err = cli(["-", p], '{"stdin":1}'.encode())
    return (rc == 1 and "[FAIL]" in out, f"rc={rc} {out[:200]}")


def cli_csv_query():
    p = os.path.join(TMP, "q.json")
    open(p, "w", encoding="utf-8").write('{"data":[{"id":1},{"id":2}]}')
    target = os.path.join(TMP, "q.csv")
    if os.path.exists(target):
        os.remove(target)
    rc, out, err = cli([p, "--query", "$.data[*].id", "--csv", "-o", os.path.join(TMP, "q.out.json")])
    return (rc == 0 and "CSV" not in out, f"rc={rc} 提示={out[-120:]!r} csv存在={os.path.exists(target)}")


def cli_output_is_dir_no_slash():
    p = os.path.join(TMP, "d.json")
    open(p, "w", encoding="utf-8").write('{"a":1}')
    d = os.path.join(TMP, "outdir")
    os.makedirs(d, exist_ok=True)
    rc, out, err = cli([p, "-o", d])
    files = os.listdir(d)
    return (rc == 0 and files == ["d_格式化.json"], f"{files}")


def cli_glob_no_match():
    rc, out, err = cli([os.path.join(TMP, "zzz_*.json")])
    return (rc == 1 and "[FAIL]" in out, f"rc={rc} {out[:120]}")


def cli_fields_nested():
    p = os.path.join(TMP, "n.json")
    open(p, "w", encoding="utf-8").write('{"data":[{"a":1,"b":{"c":2}}]}')
    rc, out, err = cli([p, "--fields", "b.c"])
    return (rc == 0 and out.strip().endswith("}"), f"rc={rc} {out[-160:]}")


def cli_minify_query():
    p = os.path.join(TMP, "mq.json")
    open(p, "w", encoding="utf-8").write('{"data":[{"id":1},{"id":2}]}')
    rc, out, err = cli([p, "--query", "$.data[*].id", "--minify"])
    body = out.splitlines()[-1]
    return (rc == 0 and body.startswith("[{") and "\n" not in body, body[:100])


def main():
    case("J1 对比报告导出", diff_export)
    case("J2 对比报告复制", diff_copy)
    case("J3 无差异导出", diff_export_no_changes)
    case("J4 导入空 CSV", csv_empty)
    case("J5 导入只有表头", csv_header_only)
    case("J6 CLI - 与文件混用", cli_dash_mixed)
    case("J7 CLI --csv + --query", cli_csv_query)
    case("J8 CLI -o 已存在目录（无斜杠）", cli_output_is_dir_no_slash)
    case("J9 CLI 通配符无命中", cli_glob_no_match)
    case("J10 CLI 嵌套字段筛选", cli_fields_nested)
    case("J11 CLI 查询 + 压缩", cli_minify_query)

    bad = [r for r in results if not r[1]]
    print(f"\n合计 {len(results)}，失败 {len(bad)}")
    for name, _, detail in bad:
        print(" -", name, "|", detail)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
