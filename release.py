# -*- coding: utf-8 -*-
"""一条命令发一个新版本。

    python release.py 5.1 "修复：超长单行导致的高亮卡顿"
    python release.py 5.1                  # 把 CHANGELOG「## 未发布」整段升格成 ## 5.1
    python release.py 5.1 --dry-run        # 只打印会改哪些文件，不动手
    python release.py 5.1 --skip-build     # 复用 dist 里已打好的包（补发/重传用）
    python release.py 5.1 --no-push        # 改文件 + 打包 + 提交，不推送、不发 Release
    python release.py 5.1 --ci             # 本地不打包：推 tag 后由 GitHub Actions 出包发版

它会依次做这些事：
    1. 校验版本号、确认工作区干净
    2. 把版本号同步到 py 常量、两个 README、说明书
    3. 在 CHANGELOG.md 里落一段更新说明
    4. 调 build.py 打包（含自检与便携 zip）
    5. 提交、打 tag、推送
    6. 调 GitHub API 发 Release 并上传 zip，打印 SHA256

CI 用的两个旁路开关：
    --notes <zip>   只把 Release 说明打印到 stdout（不打包、不改文件），供 workflow 生成说明
    --ci            跳过第 4、6 步，推完 tag 就交给 .github/workflows/release.yml
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENTRY = ROOT / "json_beautifier_fluent.py"
CHANGELOG = ROOT / "CHANGELOG.md"
DIST = ROOT / "dist"

# 版本号出现的位置：(文件, 正则, 替换模板)
def edits(ver: str):
    zipname = f"JsonPro-v{ver}-win64.zip"
    return [
        (ROOT / "json_beautifier.py", r'(?m)^APP_VERSION = "[^"]+"$', f'APP_VERSION = "{ver}"'),
        (ENTRY, r'(?m)^APP_VERSION = "[^"]+"$', f'APP_VERSION = "{ver}"'),
        (ROOT / "README.md", r"badge/version-[\d.]+-", f"badge/version-{ver}-"),
        (ROOT / "README.md", r"JsonPro-v[\d.]+-win64\.zip", zipname),
        (ROOT / "README.en.md", r"badge/version-[\d.]+-", f"badge/version-{ver}-"),
        (ROOT / "README.en.md", r"JsonPro-v[\d.]+-win64\.zip", zipname),
        (ROOT / "使用说明.txt", r"(?m)^JsonPro v[\d.]+（Fluent 离线版）$", f"JsonPro v{ver}（Fluent 离线版）"),
        (ROOT / "使用说明.txt", r"JsonPro-v[\d.]+-win64\.zip", zipname),
    ]


def step(n: int, total: int, text: str) -> None:
    print(f"\n[{n}/{total}] {text}")


def die(msg: str, hint: str = "") -> "NoReturn":  # type: ignore[valid-type]
    print(f"\n[失败] {msg}", file=sys.stderr)
    if hint:
        print(f"       {hint}", file=sys.stderr)
    raise SystemExit(1)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(ROOT), text=True, capture_output=True, **kw)


def current_version() -> str:
    m = re.search(r'(?m)^APP_VERSION = "([^"]+)"', ENTRY.read_text(encoding="utf-8"))
    if not m:
        die("读不到当前版本号", "检查 json_beautifier_fluent.py 顶部的 APP_VERSION")
    return m.group(1)


def vt(ver: str) -> tuple[int, ...]:
    return tuple(int(x) for x in ver.split("."))


def clean_body(text: str) -> str:
    """去掉模板注释与首尾空白，判断段落是不是真的写了内容。"""
    return re.sub(r"<!--.*?-->", "", text, flags=re.S).strip()


def changelog_body(ver: str) -> str | None:
    """取出 CHANGELOG 里 ## ver 这一节的正文。"""
    if not CHANGELOG.exists():
        return None
    text = CHANGELOG.read_text(encoding="utf-8")
    m = re.search(rf"(?m)^##\s+v?{re.escape(ver)}\b.*$", text)
    if not m:
        return None
    rest = text[m.end():]
    nxt = re.search(r"(?m)^##\s", rest)
    return clean_body(rest[: nxt.start()] if nxt else rest)


def insert_changelog(ver: str, note: str) -> None:
    text = CHANGELOG.read_text(encoding="utf-8") if CHANGELOG.exists() else "# 更新日志\n"
    block = f"## {ver} — {date.today().isoformat()}\n\n- {note}\n\n"
    m = re.search(r"(?m)^##\s", text)
    if m:
        text = text[: m.start()] + block + text[m.start():]
    else:
        text = text.rstrip() + "\n\n" + block
    CHANGELOG.write_text(text, encoding="utf-8")


def promote_unreleased(ver: str, note: str | None) -> str | None:
    """把「## 未发布」这一段改名成目标版本号，正文原样保留。

    返回 None 表示没有「未发布」段落；返回空串表示段落存在但没内容。
    """
    if not CHANGELOG.exists():
        return None
    text = CHANGELOG.read_text(encoding="utf-8")
    m = re.search(r"(?m)^##\s+(?:未发布|Unreleased)\b.*$", text)
    if not m:
        return None
    rest = text[m.end():]
    nxt = re.search(r"(?m)^##\s", rest)
    end = m.end() + (nxt.start() if nxt else len(rest))
    body = clean_body(text[m.end():end])
    if not body:
        if not note:
            return ""
        body = f"- {note}"
    head = f"## {ver} — {date.today().isoformat()}"
    CHANGELOG.write_text(text[: m.start()] + f"{head}\n\n{body}\n\n" + text[end:], encoding="utf-8")
    return body


def apply_edits(ver: str, dry: bool) -> None:
    changed = 0
    for path, pattern, repl in edits(ver):
        text = path.read_text(encoding="utf-8")
        new, n = re.subn(pattern, repl, text)
        rel = path.relative_to(ROOT)
        if n == 0:
            print(f"  [警告] {rel} 没匹配到 {pattern}")
            continue
        if new != text:
            changed += n
            print(f"  {rel}: {n} 处")
            if not dry:
                path.write_text(new, encoding="utf-8")
    if not changed:
        print("  版本号本来就是目标值，无需改动")


def build(ver: str) -> Path:
    print("  正在打包，约 2 分钟（含自检）……")
    r = run([sys.executable, "build.py"])
    if r.returncode != 0:
        print(r.stdout[-3000:])
        print(r.stderr[-2000:], file=sys.stderr)
        die("打包失败")
    zips = sorted(DIST.glob(f"*-v{ver}-win64.zip"), key=lambda p: p.stat().st_mtime)
    if not zips:
        die("没找到 zip 产物", f"预期 {DIST / ('JsonPro-v' + ver + '-win64.zip')}")
    return zips[-1]


def verify(ver: str) -> None:
    exe = DIST / "JsonPro" / "jbcli.exe"
    if not exe.exists():
        die("dist 里没有 jbcli.exe，打包不完整")
    r = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=60)
    out = (r.stdout or "") + (r.stderr or "")
    if ver not in out:
        die(f"打包出来的版本号不对：{out.strip()!r}", f"期望包含 {ver}")
    print(f"  {out.strip()}  ✓")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def slug() -> tuple[str, str]:
    r = run(["git", "remote", "get-url", "origin"])
    url = r.stdout.strip()
    m = re.search(r"github\.com[:/]([^/]+)/([^/.]+)", url)
    if not m:
        die("origin 不是 GitHub 仓库", url)
    return m.group(1), m.group(2)


def token() -> str:
    r = subprocess.run(["git", "credential", "fill"],
                       input="protocol=https\nhost=github.com\n\n",
                       capture_output=True, text=True, timeout=120)
    d = dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)
    tok = d.get("password", "")
    if not tok:
        die("拿不到 GitHub 凭据", "先执行一次 git push，按提示登录")
    return tok


def api(url: str, tok: str, payload=None, method="GET", ctype="application/json", raw: bytes | None = None):
    body = raw if raw is not None else (json.dumps(payload).encode() if payload is not None else None)
    req = urllib.request.Request(url, data=body, method=method,
                                 headers={"Authorization": "Bearer " + tok,
                                          "Accept": "application/vnd.github+json",
                                          "Content-Type": ctype,
                                          "User-Agent": "JsonPro-release"})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            data = r.read()
            return r.status, (json.loads(data) if data else {})
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def publish(ver: str, body: str, zip_path: Path) -> None:
    owner, repo = slug()
    tok = token()
    tag = f"v{ver}"
    code, rel = api(f"https://api.github.com/repos/{owner}/{repo}/releases/tags/{tag}", tok)
    if code == 200:
        rid = rel["id"]
        print(f"  Release {tag} 已存在，更新说明与附件")
        api(f"https://api.github.com/repos/{owner}/{repo}/releases/{rid}", tok, {"body": body}, "PATCH")
        for a in rel.get("assets", []):
            api(f"https://api.github.com/repos/{owner}/{repo}/releases/assets/{a['id']}", tok, method="DELETE")
    else:
        code, rel = api(f"https://api.github.com/repos/{owner}/{repo}/releases", tok, {
            "tag_name": tag, "target_commitish": "main",
            "name": f"JsonPro {tag}", "body": body,
            "draft": False, "prerelease": False,
        }, method="POST")
        if code not in (200, 201) or not isinstance(rel, dict):
            # 漏了 method="POST" 时这个端点会当成 GET，回的是版本列表而不是单个 Release，
            # 以前会以 TypeError: list indices must be integers 收场，看不出真正原因。
            die(f"创建 Release 失败（{code}，返回 {type(rel).__name__}）",
                json.dumps(rel, ensure_ascii=False)[:300])
        rid = rel["id"]
        print(f"  Release {tag} 已创建")

    data = zip_path.read_bytes()
    code, asset = api(
        f"https://uploads.github.com/repos/{owner}/{repo}/releases/{rid}/assets"
        f"?name={urllib.parse.quote(zip_path.name)}",
        tok, method="POST", ctype="application/zip", raw=data)
    if code not in (200, 201):
        die(f"上传附件失败（{code}）", json.dumps(asset, ensure_ascii=False)[:300])
    print(f"  附件已上传：{asset.get('browser_download_url')}")


def release_notes(ver: str, section: str, zip_path: Path, digest: str) -> str:
    size = zip_path.stat().st_size / 1048576
    return f"""### 本次更新

{section}

### 下载
解压 `{zip_path.name}`（{size:.1f} MB）即用，无需安装 Python。`JsonPro.exe`、`jbcli.exe` 与 `_internal\\` 必须放在同一目录。

### 环境
- Windows 10 / 11 x64，解压后约 77 MB
- 完整说明见包内 `使用说明.txt`

### 校验
```
SHA256  {digest}
```
"""


def main() -> int:
    ap = argparse.ArgumentParser(description="发版：改版本号 → 打包 → 提交 → 打 tag → 发 Release")
    ap.add_argument("version", help="新版本号，如 5.1 或 5.1.0")
    ap.add_argument("note", nargs="?", help="一句话摘要，写进 CHANGELOG（CHANGELOG 已有该版本段落时可省略）")
    ap.add_argument("--dry-run", action="store_true", help="只打印会改什么")
    ap.add_argument("--skip-build", action="store_true", help="复用 dist 里已有的 zip")
    ap.add_argument("--no-push", action="store_true", help="不推送、不发 Release")
    ap.add_argument("--force", action="store_true", help="允许版本号不递增")
    ap.add_argument("--ci", action="store_true", help="不本地打包，推 tag 后交给 GitHub Actions 出包")
    ap.add_argument("--notes", metavar="ZIP", help="只打印 Release 说明（CI 用），不打包不发版")
    ap.add_argument("--notes-out", metavar="PATH", help="把说明写进文件而不是 stdout（避免 Windows 管道的编码问题）")
    args = ap.parse_args()

    ver = args.version.lstrip("v")
    if not re.fullmatch(r"\d+(\.\d+){1,2}", ver):
        die(f"版本号格式不对：{ver}", "用 5.1 或 5.1.0 这种形式")

    if args.notes:
        # 只出说明：workflow 拿到它直接当 gh release --notes-file
        zip_path = Path(args.notes)
        if not zip_path.is_absolute():
            zip_path = ROOT / zip_path
        if not zip_path.exists():
            die(f"找不到 {zip_path}")
        section = changelog_body(ver) or "- 详见仓库的 CHANGELOG.md"
        text = release_notes(ver, section, zip_path, sha256(zip_path))
        if args.notes_out:
            out = Path(args.notes_out)
            if not out.is_absolute():
                out = ROOT / out
            out.write_text(text, encoding="utf-8")
            print(f"说明已写入 {out.name}（{len(text)} 字符）")
        else:
            print(text)
        return 0

    old = current_version()
    if vt(ver) <= vt(old) and not args.force:
        die(f"新版本 {ver} 不大于当前 {old}", "确实要重发就加 --force")

    total = 6 if not args.no_push else 5
    print(f"JsonPro {old} → {ver}")

    if not args.dry_run:
        step(1, total, "检查工作区")
        dirty = run(["git", "status", "--porcelain"]).stdout.strip()
        if dirty:
            print(dirty[:1500])
            die("工作区有未提交的改动", "先 commit 或 stash，避免把半成品打成发布包")
        print("  干净")
    else:
        step(1, total, "检查工作区（dry-run 跳过）")

    step(2, total, "同步版本号")
    apply_edits(ver, args.dry_run)

    step(3, total, "更新 CHANGELOG.md")
    if args.dry_run:
        if changelog_body(ver) is not None:
            print(f"  沿用已有的 ## {ver} 段落")
        else:
            print(f"  会写入 ## {ver} — {date.today().isoformat()}")
        section = args.note or "（dry-run 占位）"
    else:
        section = changelog_body(ver)
        if section is None:
            promoted = promote_unreleased(ver, args.note)
            if promoted is None:
                if not args.note:
                    die(f"CHANGELOG.md 里没有 ## {ver} 段落",
                        "先在「## 未发布」下记几条，或者在命令后面加一句话摘要")
                insert_changelog(ver, args.note)
                section = changelog_body(ver) or ""
                print(f"  已插入 ## {ver}")
            elif not promoted:
                die("「## 未发布」段落还是空的", "先写几条，或者在命令后面加一句话摘要")
            else:
                section = promoted
                print(f"  已把「未发布」改成 ## {ver}（{len(section)} 字符）")
        else:
            print(f"  沿用已有的 ## {ver} 段落（{len(section)} 字符）")

    if args.dry_run:
        step(4, total, "打包（dry-run 跳过）")
        step(5, total, "提交 / 打 tag（dry-run 跳过）")
        print("\n[dry-run] 没有修改任何文件。")
        return 0

    step(4, total, "打包")
    if args.ci:
        print("  跳过本地打包，交给 GitHub Actions（workflow: release.yml）")
        zip_path = None
        digest = None
    elif args.skip_build:
        zips = sorted(DIST.glob(f"*-v{ver}-win64.zip"), key=lambda p: p.stat().st_mtime)
        if not zips:
            die(f"dist 里没有 v{ver} 的 zip，去掉 --skip-build 重新打包")
        zip_path = zips[-1]
        print(f"  复用 {zip_path.name}")
    else:
        zip_path = build(ver)
    if not args.ci:
        verify(ver)
        digest = sha256(zip_path)
        print(f"  {zip_path.name}  {zip_path.stat().st_size / 1048576:.1f} MB")
        print(f"  SHA256 {digest}")

    step(5, total, "提交并打 tag")
    run(["git", "add", "-A"])
    r = run(["git", "commit", "-m", f"发布 v{ver}"])
    if r.returncode != 0:
        # 补发场景（--skip-build 重跑同一次发布）没有新改动可提交，不算失败
        if "nothing to commit" in (r.stdout + r.stderr):
            print("  没有新改动，跳过提交")
        else:
            print(r.stdout[-2000:])
            die("提交失败")
    exists = run(["git", "rev-parse", "--verify", f"refs/tags/v{ver}"]).returncode == 0
    if exists:
        print(f"  tag v{ver} 已存在，跳过创建")
    else:
        run(["git", "tag", "-a", f"v{ver}", "-m", f"JsonPro v{ver}"])
        print(f"  已打 tag v{ver}")

    if args.no_push:
        print("\n完成（--no-push：未推送、未发 Release）")
        return 0

    r = run(["git", "push", "origin", "HEAD"])
    if r.returncode != 0:
        print(r.stderr[-2000:], file=sys.stderr)
        die("推送分支失败（提交和 tag 都在本地，修好后 git push）")
    if not exists:
        r = run(["git", "push", "origin", f"v{ver}"])
        if r.returncode != 0:
            print(r.stderr[-2000:], file=sys.stderr)
            die("推送 tag 失败", f"git push origin v{ver}")
    print("  已推送")

    if args.ci:
        owner, repo = slug()
        step(5, total, "等待 GitHub Actions")
        print("  已推送 tag，云端开始打包")
        print(f"  进度：https://github.com/{owner}/{repo}/actions/workflows/release.yml")
        print(f"  产物：https://github.com/{owner}/{repo}/releases/tag/v{ver}")
        return 0

    step(6, total, "发布 Release")
    publish(ver, release_notes(ver, section, zip_path, digest), zip_path)
    owner, repo = slug()
    print(f"\n完成：https://github.com/{owner}/{repo}/releases/tag/v{ver}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
