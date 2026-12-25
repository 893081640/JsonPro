#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 winget 与 Scoop 清单（版本号 / 下载地址 / SHA256 自动填好）。

用法：
    python packaging/make_manifests.py --version 5.2 --zip dist/JsonPro-v5.2-win64.zip
    python packaging/make_manifests.py --version 5.2 --sha256 <64 位十六进制>
    python packaging/make_manifests.py --version 5.2 --zip <zip> --out D:/tmp/manifests

默认写到仓库的 packaging/winget/ 与 packaging/scoop/；--out 可改到别的目录（CI/测试用）。
也可以直接给 --zip，脚本会自己算 SHA256 并检查文件名里的版本号。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "893081640/JsonPro"
PKG_ID = "JsonPro.JsonPro"
MANIFEST_VERSION = "1.6.0"
SCHEMA_BASE = "https://aka.ms/winget-manifest"

DESCRIPTION_EN = (
    "Offline JSON toolbox for Windows: format, repair, JSONPath query, structural diff, "
    "schema validation, format conversion (YAML/XML/CSV/XLSX), masking, mock data and a CLI. "
    "All processing stays on your machine."
)
DESCRIPTION_ZH = (
    "Windows 上的离线 JSON 工具箱：格式化、修复、JSONPath 查询、结构对比、JSON Schema 校验、"
    "格式互转（YAML/XML/CSV/XLSX）、数据脱敏、Mock 数据生成与命令行工具。全部处理都在本机完成，"
    "不联网、不上传任何数据。"
)
SHORT_EN = "Offline JSON formatter, repair, query and conversion toolbox"
SHORT_ZH = "离线 JSON 格式化 / 修复 / 查询 / 转换工具箱"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def zip_url(version: str) -> str:
    return f"https://github.com/{REPO}/releases/download/v{version}/JsonPro-v{version}-win64.zip"


def _yaml_header(kind: str) -> str:
    return (f"# yaml-language-server: $schema={SCHEMA_BASE}.{kind}.{MANIFEST_VERSION}.schema.json\n"
            f"# 由 packaging/make_manifests.py 生成，改版本请重跑脚本，不要手改\n")


def render_winget(version: str, digest: str, release_date: str | None = None) -> dict[str, str]:
    """返回 {文件名: 内容}：4 个 winget 清单（version / installer / 两个 locale）。"""
    version = version.lstrip("v")
    digest = digest.upper()
    stamp = release_date or date.today().isoformat()
    # 版本号与日期都加引号：YAML 会把 5.1 当浮点、把 2026-12-14 当日期类型，winget 校验要字符串
    common = (f"PackageIdentifier: {PKG_ID}\n"
              f'PackageVersion: "{version}"\n')

    version_yaml = (
        _yaml_header("version")
        + common
        + "DefaultLocale: en-US\n"
        + "ManifestType: version\n"
        + f"ManifestVersion: {MANIFEST_VERSION}\n"
    )

    installer_yaml = (
        _yaml_header("installer")
        + common
        + "InstallerType: zip\n"
        + "NestedInstallerType: portable\n"
        + "NestedInstallerFiles:\n"
        + "  - RelativeFilePath: JsonPro\\JsonPro.exe\n"
        + "    PortableCommandAlias: JsonPro\n"
        + "  - RelativeFilePath: JsonPro\\jbcli.exe\n"
        + "    PortableCommandAlias: jbcli\n"
        + "Installers:\n"
        + "  - Architecture: x64\n"
        + f"    InstallerUrl: {zip_url(version)}\n"
        + f"    InstallerSha256: {digest}\n"
        + f'ReleaseDate: "{stamp}"\n'
        + "ManifestType: installer\n"
        + f"ManifestVersion: {MANIFEST_VERSION}\n"
    )

    def locale(locale_code: str, short_desc: str, description: str) -> str:
        return (
            _yaml_header("locale")
            + common
            + f"PackageLocale: {locale_code}\n"
            + "Publisher: JsonPro\n"
            + f"PublisherUrl: https://github.com/{REPO}\n"
            + "Author: 893081640\n"
            + "PackageName: JsonPro\n"
            + f"PackageUrl: https://github.com/{REPO}\n"
            + "License: GPL-3.0\n"
            + f"LicenseUrl: https://github.com/{REPO}/blob/main/LICENSE\n"
            + f"ShortDescription: {short_desc}\n"
            + "Description: >-\n"
            + f"  {description}\n"
            + "Tags:\n"
            + "  - json\n"
            + "  - formatter\n"
            + "  - viewer\n"
            + "  - diff\n"
            + "  - developer-tools\n"
            + "  - windows\n"
            + f"ReleaseNotesUrl: https://github.com/{REPO}/releases/tag/v{version}\n"
            + "ManifestType: locale\n"
            + f"ManifestVersion: {MANIFEST_VERSION}\n"
        )

    return {
        f"{PKG_ID}.yaml": version_yaml,
        f"{PKG_ID}.installer.yaml": installer_yaml,
        f"{PKG_ID}.locale.en-US.yaml": locale("en-US", SHORT_EN, DESCRIPTION_EN),
        f"{PKG_ID}.locale.zh-CN.yaml": locale("zh-CN", SHORT_ZH, DESCRIPTION_ZH),
    }


def render_scoop(version: str, digest: str) -> str:
    """返回 Scoop 清单 jsonpro.json 的内容（带缩进，方便 diff）。"""
    version = version.lstrip("v")
    manifest = {
        "##": "由 packaging/make_manifests.py 生成，改版本请重跑脚本，不要手改",
        "version": version,
        "description": DESCRIPTION_ZH,
        "homepage": f"https://github.com/{REPO}",
        "license": "GPL-3.0-only",
        "architecture": {
            "64bit": {
                "url": zip_url(version),
                "hash": digest.lower(),
                "extract_dir": "JsonPro",
            }
        },
        "bin": [["JsonPro.exe", "JsonPro"], ["jbcli.exe", "jbcli"]],
        "shortcuts": [["JsonPro.exe", "JsonPro"]],
        "checkver": {
            "github": f"https://github.com/{REPO}",
            "regex": "v([\\d.]+)",
        },
        "autoupdate": {
            "architecture": {
                "64bit": {
                    "url": zip_url("$version"),
                }
            }
        },
    }
    return json.dumps(manifest, ensure_ascii=False, indent=4) + "\n"


def write_manifests(version: str, digest: str, out_dir: Path | str,
                    release_date: str | None = None) -> list[Path]:
    """把 winget(4 个文件) 与 Scoop(1 个文件) 写到 out_dir 下，返回写出的路径列表。"""
    out = Path(out_dir)
    winget_dir = out / "winget"
    scoop_dir = out / "scoop"
    winget_dir.mkdir(parents=True, exist_ok=True)
    scoop_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, text in render_winget(version, digest, release_date).items():
        path = winget_dir / name
        path.write_text(text, encoding="utf-8", newline="\n")
        written.append(path)
    scoop_path = scoop_dir / "jsonpro.json"
    scoop_path.write_text(render_scoop(version, digest), encoding="utf-8", newline="\n")
    written.append(scoop_path)
    return written


def _check_digest(value: str) -> str:
    if not re.fullmatch(r"[0-9a-fA-F]{64}", value or ""):
        raise ValueError("SHA256 必须是 64 位十六进制")
    return value.lower()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 winget / Scoop 清单")
    parser.add_argument("--version", required=True, help="版本号，如 5.2（带不带 v 都行）")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--zip", help="发布包 JsonPro-v<版本>-win64.zip，自动算 SHA256")
    source.add_argument("--sha256", help="直接给 zip 的 SHA256（64 位十六进制）")
    parser.add_argument("--date", help="ReleaseDate，默认今天（YYYY-MM-DD）")
    parser.add_argument("--out", default=str(ROOT / "packaging"),
                        help="输出目录，默认仓库的 packaging/")
    args = parser.parse_args(argv)

    version = args.version.strip().lstrip("v")
    if not re.fullmatch(r"\d+(\.\d+){1,2}", version):
        print(f"[失败] 版本号格式不对：{args.version}（用 5.2 或 5.2.0 这种形式）", file=sys.stderr)
        return 1
    if args.date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date):
        print(f"[失败] 日期格式不对：{args.date}（用 YYYY-MM-DD）", file=sys.stderr)
        return 1

    if args.zip:
        zip_path = Path(args.zip)
        if not zip_path.is_absolute():
            zip_path = ROOT / zip_path
        if not zip_path.exists():
            print(f"[失败] 找不到 zip：{zip_path}", file=sys.stderr)
            return 1
        expected = f"-v{version}-win64.zip"
        if expected not in zip_path.name:
            print(f"[失败] zip 文件名不像 v{version} 的发布包：{zip_path.name}（期望包含 {expected}）",
                  file=sys.stderr)
            return 1
        digest = sha256_file(zip_path)
    else:
        try:
            digest = _check_digest(args.sha256)
        except ValueError as exc:
            print(f"[失败] {exc}", file=sys.stderr)
            return 1

    written = write_manifests(version, digest, args.out, args.date)
    print(f"已生成 JsonPro v{version} 的清单（SHA256 {digest[:12]}…）")
    for path in written:
        print(f"  {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
