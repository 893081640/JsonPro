# -*- coding: utf-8 -*-
"""
检查更新
================================================
点一下「检查更新」才发请求：GET GitHub Releases 的 latest，比对版本号。
平时启动、编辑、保存都不会联网——和「离线 JSON 工具」的定位保持一致。

不依赖第三方库；网络失败、限流、返回不是 JSON 都转成一句能看懂的中文。
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

REPO = "893081640/JsonPro"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
USER_AGENT = "JsonPro-update-checker"


def parse_version(text: object) -> tuple[int, ...]:
    """'v5.2.1' / '5.2' / '5.2.0-beta' → (5, 2, 1) / (5, 2) / (5, 2, 0)。"""
    nums = re.findall(r"\d+", str(text or ""))
    return tuple(int(x) for x in nums[:4]) if nums else (0,)


def _padded(version: tuple[int, ...]) -> tuple[int, ...]:
    return version + (0,) * (4 - len(version)) if len(version) < 4 else version[:4]


def is_newer(latest: object, current: object) -> bool:
    return _padded(parse_version(latest)) > _padded(parse_version(current))


def check_latest(current: str, timeout: float = 8.0) -> dict:
    """
    查询最新 Release。返回：
    {"latest": "5.2", "tag": "v5.2", "url": ..., "notes": "…", "newer": True, "current": current}
    失败抛 RuntimeError（消息给用户看）。
    """
    request = urllib.request.Request(API_LATEST, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(2_000_000)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise RuntimeError("仓库里还没有发布过 Release") from None
        if exc.code in (403, 429):
            raise RuntimeError("GitHub 接口限流，稍后再试") from None
        raise RuntimeError(f"GitHub 返回异常（HTTP {exc.code}）") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise RuntimeError(f"网络不可用或超时：{str(reason)[:80]}") from None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError("返回内容不是合法 JSON（可能被代理拦截）") from None
    if not isinstance(data, dict):
        raise RuntimeError("返回格式不认识")
    tag = str(data.get("tag_name") or data.get("name") or "")
    latest = ".".join(str(x) for x in parse_version(tag)[:3]) or tag
    notes = str(data.get("body") or "").strip()
    return {
        "latest": latest,
        "tag": tag,
        "url": str(data.get("html_url") or RELEASES_PAGE),
        "notes": notes[:600],
        "newer": is_newer(tag, current),
        "current": current,
    }
