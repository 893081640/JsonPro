# -*- coding: utf-8 -*-
"""release.py 单元测试：不联网、不写仓库文件，全部在临时目录里模拟。"""
import contextlib
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error

ROOT = str(__import__("pathlib").Path(__file__).resolve().parents[1])
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "packaging"))
import make_manifests  # noqa: E402
import release  # noqa: E402

results = []


def case(name, fn):
    try:
        ok, detail = fn()
    except SystemExit as exc:
        ok, detail = False, f"意外退出 {exc}"
    except Exception as exc:  # noqa: BLE001
        ok, detail = False, f"{type(exc).__name__}: {exc}"
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  <-- " + detail))


@contextlib.contextmanager
def patched(**attrs):
    old = {k: getattr(release, k) for k in attrs}
    for k, v in attrs.items():
        setattr(release, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(release, k, v)


@contextlib.contextmanager
def temp_release(files: dict[str, str]):
    """把 release.py 的 ROOT/ENTRY/CHANGELOG/DIST 指到临时目录。"""
    from pathlib import Path
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for rel, text in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        dist = root / "dist"
        dist.mkdir(exist_ok=True)
        with patched(ROOT=root, ENTRY=root / "json_beautifier_fluent.py",
                     CHANGELOG=root / "CHANGELOG.md", DIST=dist):
            yield root


def r_vt():
    ok = release.vt("5.1") == (5, 1) and release.vt("5.2.1") == (5, 2, 1)
    ok2 = release.vt("5.1") < release.vt("5.2") and release.vt("5.10") > release.vt("5.9")
    return ok and ok2, ""


def r_clean_body():
    text = "  <!-- 模板注释 -->\n- 真内容\n<!-- 另一段\n多行注释 -->  \n"
    return release.clean_body(text) == "- 真内容", repr(release.clean_body(text))


def r_changelog_body():
    text = "# 更新日志\n\n## 未发布\n\n- wip\n\n## 5.2 — 2026-01-01\n\n- 新功能\n- 修 bug\n\n## 5.1 — 2025-12-01\n\n- 旧\n"
    with temp_release({"CHANGELOG.md": text}):
        body = release.changelog_body("5.2")
        ok = body == "- 新功能\n- 修 bug"
        # 版本号参数不带 v 前缀，函数内部的正则同时兼容「## 5.1」与「## v5.1」标题
        ok2 = release.changelog_body("5.1") == "- 旧"
        ok3 = release.changelog_body("9.9") is None
        # 只有注释的段落视为空串（而不是 None）
        with temp_release({"CHANGELOG.md": "## 5.2\n\n<!-- todo -->\n"}):
            ok4 = release.changelog_body("5.2") == ""
    return ok and ok2 and ok3 and ok4, f"{body!r}"


def r_changelog_missing():
    with temp_release({}):
        return release.changelog_body("1.0") is None, ""


def r_insert_changelog():
    text = "# 更新日志\n\n## 5.1 — 2025-12-01\n\n- 旧\n"
    with temp_release({"CHANGELOG.md": text}) as root:
        release.insert_changelog("5.2", "一句话摘要")
        got = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    ok = got.startswith("# 更新日志\n\n## 5.2 — ")
    ok2 = "- 一句话摘要" in got and got.index("## 5.2") < got.index("## 5.1")
    return ok and ok2, got[:120]


def r_promote():
    text = "# 更新日志\n\n## 未发布\n\n- 条目一\n- 条目二\n\n## 5.1 — 2025-12-01\n\n- 旧\n"
    with temp_release({"CHANGELOG.md": text}) as root:
        body = release.promote_unreleased("5.2", None)
        got = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    ok = body == "- 条目一\n- 条目二"
    ok2 = "## 未发布" not in got and "## 5.2 — " in got and "- 条目一" in got
    ok3 = got.index("## 5.2") < got.index("## 5.1")
    return ok and ok2 and ok3, f"body={body!r}"


def r_promote_none():
    with temp_release({"CHANGELOG.md": "# 更新日志\n\n## 5.1\n\n- 旧\n"}):
        return release.promote_unreleased("5.2", None) is None, ""


def r_promote_empty():
    with temp_release({"CHANGELOG.md": "# 更新日志\n\n## 未发布\n\n<!-- 先占位 -->\n\n## 5.1\n\n- 旧\n"}) as root:
        empty = release.promote_unreleased("5.2", None)
        got = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    with temp_release({"CHANGELOG.md": "## 未发布\n\n## 5.1\n"}) as root:
        noted = release.promote_unreleased("5.2", "补一句摘要")
        got2 = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    ok = empty == "" and "## 未发布" in got      # 空且没给摘要：不动文件
    ok2 = noted == "- 补一句摘要" and "- 补一句摘要" in got2
    return ok and ok2, f"empty={empty!r} noted={noted!r}"


def r_edits():
    items = release.edits("9.8.7")
    ok = len(items) == 8
    ok2 = all(isinstance(p, type(release.ROOT)) for p, _pat, _rep in items)
    ok3 = all(re.compile(pat) for _p, pat, _rep in items)
    zipnames = [rep for _p, _pat, rep in items if "win64.zip" in rep]
    ok4 = zipnames and all("JsonPro-v9.8.7-win64.zip" == z for z in zipnames)
    ok5 = any("badge/version-9.8.7-" == rep for _p, _pat, rep in items)
    return ok and ok2 and ok3 and ok4 and ok5, f"{len(items)} 项"


def r_edits_match_real():
    """edits() 里的每条正则都必须在仓库现有文件上匹配到，避免改文件后正则悄悄失效。"""
    missed = []
    for path, pattern, _rep in release.edits("9.8.7"):
        if not path.exists():
            missed.append(f"缺少 {path.name}")
            continue
        if not re.search(pattern, path.read_text(encoding="utf-8")):
            missed.append(f"{path.name} 不匹配 {pattern}")
    return not missed, "；".join(missed)


def r_current_version():
    ver = release.current_version()
    ok = bool(re.fullmatch(r"\d+(\.\d+){1,2}", ver))
    with temp_release({"json_beautifier_fluent.py": "APP_VERSION = \"1.2.3\"\n"}):
        ok2 = release.current_version() == "1.2.3"
    with temp_release({"json_beautifier_fluent.py": "# no version here\n"}):
        failed = False
        try:
            release.current_version()
        except SystemExit as exc:
            failed = exc.code == 1
        ok3 = failed
    return ok and ok2 and ok3, ver


def r_die():
    buf = io.StringIO()
    old = sys.stderr
    sys.stderr = buf
    try:
        try:
            release.die("出错了", "提示一下")
        except SystemExit as exc:
            code = exc.code
    finally:
        sys.stderr = old
    text = buf.getvalue()
    return code == 1 and "[失败] 出错了" in text and "提示一下" in text, text


def r_sha256():
    data = b"hello release\n" * 1000
    path = os.path.join(tempfile.gettempdir(), "jp_release_sha_test.bin")
    try:
        with open(path, "wb") as f:
            f.write(data)
        from pathlib import Path
        got = release.sha256(Path(path))
        return got == hashlib.sha256(data).hexdigest(), got
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def r_release_notes():
    from pathlib import Path
    path = os.path.join(tempfile.gettempdir(), "jp_release_notes_test.zip")
    try:
        with open(path, "wb") as f:
            f.write(b"x" * (2 * 1048576))
        text = release.release_notes("5.2", "- 新增扁平化", Path(path), "ab" * 32)
        ok = "### 本次更新" in text and "- 新增扁平化" in text
        ok2 = "jp_release_notes_test.zip" in text and "2.0 MB" in text
        ok3 = "SHA256  " + "ab" * 32 in text and "5.2" not in text or "SHA256  " + "ab" * 32 in text
        return ok and ok2 and ok3, text[:120].replace("\n", " ")
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def r_notes_mode(tmp_parent=None):
    """--notes 模式：只读 zip、写说明文件，不改仓库。"""
    ver = release.current_version()
    zip_path = os.path.join(tempfile.gettempdir(), f"JsonPro-v{ver}-win64.zip")
    out_path = os.path.join(tempfile.gettempdir(), "jp_release_notes_out.md")
    with open(zip_path, "wb") as f:
        f.write(b"PK fake zip data")
    try:
        proc = subprocess.run([sys.executable, os.path.join(ROOT, "release.py"), ver,
                               "--notes", zip_path, "--notes-out", out_path],
                              cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60)
        ok = proc.returncode == 0
        text = open(out_path, encoding="utf-8").read() if os.path.exists(out_path) else ""
        ok2 = "### 校验" in text and hashlib.sha256(b"PK fake zip data").hexdigest() in text
        return ok and ok2, (proc.stdout + proc.stderr)[-200:]
    finally:
        for p in (zip_path, out_path):
            try:
                os.remove(p)
            except OSError:
                pass


def r_notes_missing_zip():
    proc = subprocess.run([sys.executable, os.path.join(ROOT, "release.py"), "9.9.9",
                           "--notes", os.path.join(tempfile.gettempdir(), "definitely_missing_zip.zip")],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60)
    return proc.returncode != 0 and "找不到" in (proc.stdout + proc.stderr), (proc.stdout + proc.stderr)[-120:]


def r_bad_version_cli():
    proc = subprocess.run([sys.executable, os.path.join(ROOT, "release.py"), "v1.x"],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60)
    out = proc.stdout + proc.stderr
    return proc.returncode != 0 and "版本号格式不对" in out, out[-120:]


def r_dry_run_cli():
    """dry-run 不改任何文件（版本号取一个远大于当前值的）。"""
    proc = subprocess.run([sys.executable, os.path.join(ROOT, "release.py"), "99.9", "摘要",
                           "--dry-run", "--force"],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60)
    out = proc.stdout + proc.stderr
    ok = proc.returncode == 0 and "没有修改任何文件" in out
    ok2 = "检查工作区（dry-run 跳过）" in out and "打包（dry-run 跳过）" in out
    return ok and ok2, out[-200:]


def r_not_increasing():
    """版本不比当前大且没 --force 时必须拒绝。"""
    ver = release.current_version()
    proc = subprocess.run([sys.executable, os.path.join(ROOT, "release.py"), ver, "--dry-run"],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60)
    out = proc.stdout + proc.stderr
    return proc.returncode != 0 and "不大于当前" in out and "--force" in out, out[-160:]


class FakeResponse:
    def __init__(self, payload):
        self._data = json.dumps(payload).encode() if payload is not None else b""
        self.status = 200

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def r_api_request():
    """api() 必须把 payload / method / 头都带上（POST 漏 method 是踩过的坑）。"""
    captured = {}

    def fake_urlopen(req, timeout=0):
        captured["method"] = req.get_method()
        captured["url"] = req.full_url
        captured["data"] = req.data
        captured["headers"] = dict(req.header_items())
        captured["timeout"] = timeout
        return FakeResponse({"id": 7})

    old = release.urllib.request.urlopen
    release.urllib.request.urlopen = fake_urlopen
    try:
        code, data = release.api("https://api.github.com/x", "tok123", {"tag_name": "v1"}, method="POST")
    finally:
        release.urllib.request.urlopen = old
    ok = code == 200 and data == {"id": 7}
    ok2 = captured["method"] == "POST" and json.loads(captured["data"]) == {"tag_name": "v1"}
    headers = {k.lower(): v for k, v in captured["headers"].items()}
    ok3 = headers.get("authorization") == "Bearer tok123" and headers.get("content-type") == "application/json"
    ok4 = captured["timeout"] == 600
    return ok and ok2 and ok3 and ok4, f"{captured['method']} {captured['url']}"


def r_api_raw_and_get():
    calls = []

    def fake_urlopen(req, timeout=0):
        calls.append({"method": req.get_method(), "data": req.data,
                      "ctype": req.get_header("Content-type")})
        return FakeResponse({})

    old = release.urllib.request.urlopen
    release.urllib.request.urlopen = fake_urlopen
    try:
        code, data = release.api("https://uploads.example/x", "tok", method="POST",
                                 ctype="application/zip", raw=b"ZIPDATA")
        code2, data2 = release.api("https://api.example/x", "tok")
    finally:
        release.urllib.request.urlopen = old
    ok = code == 200 and code2 == 200 and data == {} and data2 == {}
    ok2 = calls[0]["ctype"] == "application/zip" and calls[0]["data"] == b"ZIPDATA"
    ok3 = calls[0]["method"] == "POST" and calls[1]["method"] == "GET" and calls[1]["data"] is None
    return ok and ok2 and ok3, f"{calls}"


def r_api_http_error():
    def fake_urlopen(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 422, "Unprocessable", {}, io.BytesIO(b'{"message":"bad"}'))

    old = release.urllib.request.urlopen
    release.urllib.request.urlopen = fake_urlopen
    try:
        code, data = release.api("https://api.github.com/x", "tok", {"a": 1}, method="POST")
    finally:
        release.urllib.request.urlopen = old
    ok = code == 422 and data == {"message": "bad"}
    return ok, f"{code} {data}"


def r_api_http_error_empty():
    def fake_urlopen(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 500, "err", {}, io.BytesIO(b""))

    old = release.urllib.request.urlopen
    release.urllib.request.urlopen = fake_urlopen
    try:
        code, data = release.api("https://api.github.com/x", "tok")
    finally:
        release.urllib.request.urlopen = old
    return code == 500 and data == {}, f"{code} {data}"


def _fake_zip():
    fd, path = tempfile.mkstemp(suffix=".zip", prefix="jp_release_pub_")
    os.close(fd)
    with open(path, "wb") as f:
        f.write(b"PK\x03\x04fakezipbytes")
    return path


def r_publish_create():
    from pathlib import Path
    calls = []

    def fake_api(url, tok, payload=None, method="GET", ctype="application/json", raw=None):
        calls.append((method, url, payload, ctype, raw))
        if "/releases/tags/" in url and method == "GET":
            return 404, {"message": "Not Found"}
        if url.endswith("/releases") and method == "POST":
            return 201, {"id": 42}
        if url.startswith("https://uploads.github.com/") and method == "POST":
            return 201, {"browser_download_url": "https://example.com/dl.zip"}
        return 500, {}

    path = _fake_zip()
    try:
        with patched(slug=lambda: ("owner", "repo"), token=lambda: "tok", api=fake_api):
            release.publish("5.2", "说明", Path(path))
    finally:
        os.remove(path)
    ok = [c[0] for c in calls] == ["GET", "POST", "POST"]
    ok2 = calls[1][1].endswith("/repos/owner/repo/releases") and calls[1][2]["tag_name"] == "v5.2"
    ok3 = calls[1][2]["body"] == "说明" and calls[1][2]["target_commitish"] == "main"
    ok4 = "/releases/42/assets?name=" in calls[2][1] and calls[2][3] == "application/zip"
    ok5 = calls[2][4].startswith(b"PK")
    return ok and ok2 and ok3 and ok4 and ok5, f"{[c[0] for c in calls]}"


def r_publish_existing():
    from pathlib import Path
    calls = []

    def fake_api(url, tok, payload=None, method="GET", ctype="application/json", raw=None):
        calls.append((method, url, payload))
        if method == "GET" and "/releases/tags/" in url:
            return 200, {"id": 9, "assets": [{"id": 100}, {"id": 101}]}
        if method == "PATCH":
            return 200, {}
        if method == "DELETE":
            return 204, {}
        if method == "POST" and "uploads.github.com" in url:
            return 201, {"browser_download_url": "https://example.com/x.zip"}
        return 500, {}

    path = _fake_zip()
    try:
        with patched(slug=lambda: ("o", "r"), token=lambda: "t", api=fake_api):
            release.publish("5.2.1", "新说明", Path(path))
    finally:
        os.remove(path)
    methods = [c[0] for c in calls]
    ok = methods == ["GET", "PATCH", "DELETE", "DELETE", "POST"]
    ok2 = calls[1][1].endswith("/releases/9") and calls[1][2] == {"body": "新说明"}
    ok3 = calls[2][1].endswith("/releases/assets/100") and calls[3][1].endswith("/releases/assets/101")
    return ok and ok2 and ok3, f"{methods}"


def r_publish_failure():
    from pathlib import Path

    def fake_api(url, tok, payload=None, method="GET", ctype="application/json", raw=None):
        if method == "GET":
            return 404, {}
        if method == "POST" and url.endswith("/releases"):
            return 200, [{"id": 1}]        # 回到列表而不是 Release 对象
        return 500, {}

    path = _fake_zip()
    buf = io.StringIO()
    old = sys.stderr
    code = None
    try:
        with patched(slug=lambda: ("o", "r"), token=lambda: "t", api=fake_api):
            sys.stderr = buf
            try:
                release.publish("5.3", "x", Path(path))
            except SystemExit as exc:
                code = exc.code
    finally:
        sys.stderr = old
        os.remove(path)
    text = buf.getvalue()
    return code == 1 and "创建 Release 失败" in text and "list" in text, text[-160:]


def r_upload_failure():
    from pathlib import Path

    def fake_api(url, tok, payload=None, method="GET", ctype="application/json", raw=None):
        if method == "GET":
            return 404, {}
        if url.endswith("/releases") and method == "POST":
            return 201, {"id": 5}
        if "uploads.github.com" in url:
            return 422, {"message": "already_exists"}
        return 500, {}

    path = _fake_zip()
    buf = io.StringIO()
    old = sys.stderr
    code = None
    try:
        with patched(slug=lambda: ("o", "r"), token=lambda: "t", api=fake_api):
            sys.stderr = buf
            try:
                release.publish("5.4", "x", Path(path))
            except SystemExit as exc:
                code = exc.code
    finally:
        sys.stderr = old
        os.remove(path)
    return code == 1 and "上传附件失败" in buf.getvalue(), buf.getvalue()[-120:]


def r_slug_parse():
    """slug() 从 git remote 里解析 owner/repo。"""
    samples = [
        ("https://github.com/893081640/JsonPro.git", ("893081640", "JsonPro")),
        ("git@github.com:foo/bar.git", ("foo", "bar")),
        ("https://github.com/a/b", ("a", "b")),
    ]
    old_run = release.run
    ok = True
    detail = ""
    try:
        for url, expect in samples:
            class R:
                stdout = url + "\n"
            release.run = lambda cmd, _url=url, _r=R(): _r
            got = release.slug()
            if got != expect:
                ok = False
                detail = f"{url} → {got}"
            R.stdout = url + "\n"
        class Bad:
            stdout = "git@gitlab.com:x/y.git\n"
        release.run = lambda cmd: Bad()
        failed = False
        try:
            release.slug()
        except SystemExit as exc:
            failed = exc.code == 1
        ok = ok and failed
    finally:
        release.run = old_run
    return ok, detail


def r_main_notes_in_process():
    """进程内跑 main()：--notes 走通（用系统参数替换）。"""
    path = _fake_zip()
    out = os.path.join(tempfile.gettempdir(), "jp_notes_inproc.md")
    old_argv = sys.argv
    try:
        sys.argv = ["release.py", "9.9.9", "--notes", path, "--notes-out", out]
        code = release.main()
        text = open(out, encoding="utf-8").read() if os.path.exists(out) else ""
    finally:
        sys.argv = old_argv
        for p in (path, out):
            try:
                os.remove(p)
            except OSError:
                pass
    return code == 0 and "### 校验" in text, f"code={code}"


def r_notes_to_stdout():
    path = _fake_zip()
    old_argv = sys.argv
    old_stdout = sys.stdout
    buf = io.StringIO()
    try:
        sys.argv = ["release.py", "9.9.9", "--notes", path]
        sys.stdout = buf
        code = release.main()
    finally:
        sys.argv = old_argv
        sys.stdout = old_stdout
        os.remove(path)
    text = buf.getvalue()
    return code == 0 and "### 下载" in text, text[:80].replace("\n", " ")


def r_manifest_winget():
    import yaml
    files = make_manifests.render_winget("v5.2", "ab" * 32, "2026-12-14")
    ok = set(files) == {
        "JsonPro.JsonPro.yaml", "JsonPro.JsonPro.installer.yaml",
        "JsonPro.JsonPro.locale.en-US.yaml", "JsonPro.JsonPro.locale.zh-CN.yaml",
    }
    docs = {name: yaml.safe_load(text) for name, text in files.items()}
    ver_doc = docs["JsonPro.JsonPro.yaml"]
    inst = docs["JsonPro.JsonPro.installer.yaml"]
    loc_en = docs["JsonPro.JsonPro.locale.en-US.yaml"]
    loc_zh = docs["JsonPro.JsonPro.locale.zh-CN.yaml"]
    ok2 = ver_doc["PackageVersion"] == "5.2" and ver_doc["ManifestType"] == "version"
    ok3 = ver_doc["PackageIdentifier"] == "JsonPro.JsonPro" and ver_doc["DefaultLocale"] == "en-US"
    ok4 = inst["InstallerType"] == "zip" and inst["NestedInstallerType"] == "portable"
    ok5 = inst["Installers"][0]["Architecture"] == "x64"
    ok6 = inst["Installers"][0]["InstallerUrl"] == (
        "https://github.com/893081640/JsonPro/releases/download/v5.2/JsonPro-v5.2-win64.zip")
    ok7 = inst["Installers"][0]["InstallerSha256"] == "AB" * 32 and inst["ReleaseDate"] == "2026-12-14"
    ok8 = inst["NestedInstallerFiles"][0]["RelativeFilePath"] == "JsonPro\\JsonPro.exe"
    ok9 = inst["NestedInstallerFiles"][1]["PortableCommandAlias"] == "jbcli"
    ok10 = (loc_en["PackageLocale"] == "en-US" and loc_zh["PackageLocale"] == "zh-CN"
            and loc_zh["License"] == "GPL-3.0" and loc_en["ManifestType"] == "locale")
    ok11 = all(d["PackageVersion"] == "5.2" or d.get("PackageVersion") for d in docs.values())
    return all([ok, ok2, ok3, ok4, ok5, ok6, ok7, ok8, ok9, ok10, ok11]), f"{sorted(docs)}"


def r_manifest_scoop():
    data = json.loads(make_manifests.render_scoop("v5.2", "CD" * 32))
    arch = data["architecture"]["64bit"]
    ok = data["version"] == "5.2" and data["license"] == "GPL-3.0-only"
    ok2 = arch["url"] == "https://github.com/893081640/JsonPro/releases/download/v5.2/JsonPro-v5.2-win64.zip"
    ok3 = arch["hash"] == "cd" * 32 and arch["extract_dir"] == "JsonPro"
    ok4 = data["bin"] == [["JsonPro.exe", "JsonPro"], ["jbcli.exe", "jbcli"]]
    ok5 = data["shortcuts"] == [["JsonPro.exe", "JsonPro"]]
    ok6 = data["checkver"]["regex"] == "v([\\d.]+)"
    ok7 = data["autoupdate"]["architecture"]["64bit"]["url"].endswith(
        "/download/v$version/JsonPro-v$version-win64.zip")
    return all([ok, ok2, ok3, ok4, ok5, ok6, ok7]), f"{arch}"


def r_manifest_cli():
    from pathlib import Path
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        zpath = root / "JsonPro-v5.2-win64.zip"
        zpath.write_bytes(b"PK\x03\x04manifest-test")
        outdir = root / "out"
        digest = hashlib.sha256(b"PK\x03\x04manifest-test").hexdigest()
        script = os.path.join(ROOT, "packaging", "make_manifests.py")
        proc = subprocess.run([sys.executable, script, "--version", "v5.2", "--zip", str(zpath),
                               "--out", str(outdir), "--date", "2026-12-14"],
                              capture_output=True, text=True, encoding="utf-8", timeout=60)
        inst = (outdir / "winget" / "JsonPro.JsonPro.installer.yaml").read_text(encoding="utf-8")
        scoop = json.loads((outdir / "scoop" / "jsonpro.json").read_text(encoding="utf-8"))
        ok = proc.returncode == 0 and digest.upper() in inst
        ok2 = scoop["architecture"]["64bit"]["hash"] == digest
        ok3 = (outdir / "winget" / "JsonPro.JsonPro.locale.zh-CN.yaml").exists()

        proc2 = subprocess.run([sys.executable, script, "--version", "5.2", "--sha256", "xyz"],
                               capture_output=True, text=True, encoding="utf-8", timeout=60)
        ok4 = proc2.returncode != 0 and "SHA256" in proc2.stderr

        badzip = root / "JsonPro-v9.9-win64.zip"
        badzip.write_bytes(b"x")
        proc3 = subprocess.run([sys.executable, script, "--version", "5.2", "--zip", str(badzip),
                                "--out", str(outdir)], capture_output=True, text=True, encoding="utf-8", timeout=60)
        ok5 = proc3.returncode != 0 and "不像" in proc3.stderr

        proc4 = subprocess.run([sys.executable, script, "--version", "5.x", "--sha256", "ab" * 32],
                               capture_output=True, text=True, encoding="utf-8", timeout=60)
        ok6 = proc4.returncode != 0 and "版本号格式不对" in proc4.stderr

        written = make_manifests.write_manifests("5.2", "EF" * 32, root / "w2")
        ok7 = len(written) == 5 and (root / "w2" / "scoop" / "jsonpro.json").exists()
    return all([ok, ok2, ok3, ok4, ok5, ok6, ok7]), (proc.stdout + proc.stderr)[-160:]


def r_manifest_repo_in_sync():
    """仓库里已提交的清单必须彼此一致（版本、哈希对得上，格式能解析）。"""
    import yaml
    from pathlib import Path
    wdir = Path(ROOT) / "packaging" / "winget"
    files = sorted(wdir.glob("*.yaml"))
    docs = [yaml.safe_load(path.read_text(encoding="utf-8")) for path in files]
    versions = {doc["PackageVersion"] for doc in docs}
    ids = {doc["PackageIdentifier"] for doc in docs}
    inst = next(doc for doc in docs if doc["ManifestType"] == "installer")
    digest = inst["Installers"][0]["InstallerSha256"]
    scoop = json.loads((Path(ROOT) / "packaging" / "scoop" / "jsonpro.json").read_text(encoding="utf-8"))
    ok = len(files) == 4 and len(versions) == 1 and len(ids) == 1
    ok2 = scoop["version"] in versions and scoop["architecture"]["64bit"]["hash"].upper() == digest.upper()
    version = next(iter(versions))
    ok3 = f"/download/v{version}/JsonPro-v{version}-win64.zip" in inst["Installers"][0]["InstallerUrl"]
    ok4 = bool(re.fullmatch(r"[0-9A-F]{64}", digest))
    return all([ok, ok2, ok3, ok4]), f"{versions} {digest[:12]}"


def main():
    case("R1 版本元组", r_vt)
    case("R2 清理注释", r_clean_body)
    case("R3 读取 CHANGELOG 段落", r_changelog_body)
    case("R4 CHANGELOG 不存在", r_changelog_missing)
    case("R5 插入 CHANGELOG", r_insert_changelog)
    case("R6 未发布改名", r_promote)
    case("R7 没有未发布", r_promote_none)
    case("R8 未发布为空", r_promote_empty)
    case("R9 版本号改动表", r_edits)
    case("R10 改动正则匹配现有文件", r_edits_match_real)
    case("R11 当前版本号", r_current_version)
    case("R12 die 输出", r_die)
    case("R13 sha256", r_sha256)
    case("R14 Release 说明", r_release_notes)
    case("R15 --notes 模式", r_notes_mode)
    case("R16 --notes 缺 zip", r_notes_missing_zip)
    case("R17 非法版本号", r_bad_version_cli)
    case("R18 --dry-run 不动文件", r_dry_run_cli)
    case("R19 版本不递增拒绝", r_not_increasing)
    case("R20 api 请求构造", r_api_request)
    case("R21 api 原始字节", r_api_raw_and_get)
    case("R22 api HTTP 错误", r_api_http_error)
    case("R23 api 空错误体", r_api_http_error_empty)
    case("R24 发布：新建 Release", r_publish_create)
    case("R25 发布：覆盖已有 Release", r_publish_existing)
    case("R26 发布：创建失败提示", r_publish_failure)
    case("R27 发布：上传失败提示", r_upload_failure)
    case("R28 slug 解析", r_slug_parse)
    case("R29 main() --notes 写文件", r_main_notes_in_process)
    case("R30 main() --notes 到 stdout", r_notes_to_stdout)
    case("K1 winget 清单生成", r_manifest_winget)
    case("K2 Scoop 清单生成", r_manifest_scoop)
    case("K3 清单脚本与 CLI", r_manifest_cli)
    case("K4 仓库内清单同步", r_manifest_repo_in_sync)

    bad = [r for r in results if not r[1]]
    print(f"\n合计 {len(results)}，失败 {len(bad)}")
    for name, _, detail in bad:
        print(" -", name, "|", detail)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
