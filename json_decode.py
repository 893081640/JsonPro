# -*- coding: utf-8 -*-
"""
编码串解析：JWT / Base64 / URL
================================================
日志里、数据库里常嵌着这么几种「看不出来是什么」的字符串：
`eyJhbGciOi...`（JWT）、`eyJ1c2VyIjoi...`（Base64 的 JSON）、
`https://x.com/p?a=1&b=%E4%B8%AD`（URL 编码）。

这个模块只做识别与解码，不联网、不验签：
· JWT：拆出 header / payload / signature，header 和 payload 尽量解析成 JSON；
· Base64：标准与 URL 安全字母表都认，自动补 `=`；能解成文本就给出文本，
  否则给出大小与十六进制开头；
· URL：拆 scheme / host / path / 查询参数（解码后的键值对）。

`decode_encoded(text)` 依次尝试，返回一个可直接 json.dumps 的字典；
都不像时抛 ValueError。
"""
from __future__ import annotations

import base64
import binascii
import json
import re
from urllib.parse import parse_qsl, unquote, urlsplit

_B64_RE = re.compile(r"^[A-Za-z0-9+/_\-]+={0,2}$")


def _b64_bytes(text: str) -> bytes:
    """宽容的 Base64 解码：兼容 URL 安全字母表与缺失的填充。"""
    cleaned = re.sub(r"\s+", "", text)
    if not cleaned or not _B64_RE.match(cleaned):
        raise ValueError("不是 Base64 字符集")
    if len(cleaned) % 4 == 1:
        raise ValueError("长度不合法")
    padded = cleaned + "=" * (-len(cleaned) % 4)
    if "-" in padded or "_" in padded:
        return base64.urlsafe_b64decode(padded)
    try:
        return base64.b64decode(padded, validate=True)
    except binascii.Error:
        return base64.urlsafe_b64decode(padded)


def _b64_json(text: str) -> object:
    raw = _b64_bytes(text)
    return json.loads(raw.decode("utf-8"))


def _printable_ratio(text: str) -> float:
    if not text:
        return 1.0
    good = sum(1 for ch in text if ch.isprintable() or ch in "\r\n\t")
    return good / len(text)


def try_jwt(text: str) -> dict | None:
    parts = text.strip().split(".")
    if len(parts) not in (3, 5) or any(not p for p in parts[:2]):
        return None
    try:
        header = _b64_json(parts[0])
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(header, dict):
        return None
    if not any(k in header for k in ("alg", "typ", "kid", "cty")):
        return None
    if len(parts) == 5:                     # JWE：header.encrypted_key.iv.ciphertext.tag
        return {
            "kind": "jwt",
            "jwe": True,
            "header": header,
            "encrypted_key": parts[1],
            "iv": parts[2],
            "ciphertext": parts[3],
            "tag": parts[4],
            "note": "JWE（加密 token），payload 需要密钥才能解密；这里只解出 header",
        }
    try:
        payload = _b64_json(parts[1])
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        payload = None                       # payload 不是 JSON 也照样把 header 解出来
    return {
        "kind": "jwt",
        "header": header,
        "payload": payload if payload is not None else "(payload 不是 JSON)",
        "signature": parts[2],
        "note": "仅解码，未校验签名；内容可能被伪造",
    }


def try_base64(text: str) -> dict | None:
    stripped = text.strip()
    if len(stripped) < 8:
        return None
    try:
        raw = _b64_bytes(stripped)
    except (ValueError, binascii.Error):
        return None
    if not raw:
        return None
    try:
        decoded = raw.decode("utf-8")
    except UnicodeDecodeError:
        return {
            "kind": "base64",
            "binary": True,
            "size": len(raw),
            "hex": raw[:64].hex(" "),
            "note": f"二进制数据（{len(raw)} 字节），仅显示开头",
        }
    if _printable_ratio(decoded) < 0.9:
        return {
            "kind": "base64",
            "binary": True,
            "size": len(raw),
            "hex": raw[:64].hex(" "),
            "note": "内容大部分不是可读文本",
        }
    result: dict = {"kind": "base64", "text": decoded, "size": len(raw)}
    try:
        result["json"] = json.loads(decoded)
    except (ValueError, json.JSONDecodeError):
        pass
    return result


def try_url(text: str) -> dict | None:
    stripped = text.strip()
    if len(stripped) < 6 or any(ch.isspace() for ch in stripped):
        return None
    parts = urlsplit(stripped)
    if not parts.scheme and "?" not in stripped:
        return None
    if parts.scheme and parts.scheme not in ("http", "https", "ftp", "file", "ws", "wss", "udp", "tcp"):
        return None
    result: dict = {
        "kind": "url",
        "scheme": parts.scheme,
        "host": parts.netloc,
        "path": unquote(parts.path),
    }
    if parts.query:
        pairs = parse_qsl(parts.query, keep_blank_values=True)
        result["query"] = dict(pairs)
        if len(pairs) != len(dict(pairs)):
            result["query_pairs"] = pairs       # 同名参数：保留完整顺序
    if parts.fragment:
        result["fragment"] = unquote(parts.fragment)
    return result


def decode_encoded(text: str) -> dict:
    """自动识别并解码。识别不了抛 ValueError。"""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("内容为空")
    stripped = text.strip()
    # 整段是个带引号的 JSON 字符串时先剥掉引号，再试一次
    if len(stripped) >= 2 and stripped[0] == '"' and stripped[-1] == '"':
        try:
            inner = json.loads(stripped)
            if isinstance(inner, str) and inner.strip():
                stripped = inner.strip()
        except (ValueError, json.JSONDecodeError):
            pass
    for probe in (try_jwt, try_base64, try_url):
        result = probe(stripped)
        if result is not None:
            return result
    raise ValueError("看起来不是 JWT / Base64 / URL 编码的内容")


def describe(result: dict) -> str:
    """给状态栏/提示用的一句话。"""
    kind = result.get("kind")
    if kind == "jwt":
        alg = (result.get("header") or {}).get("alg", "?")
        return f"JWT · 算法 {alg} · 未校验签名"
    if kind == "base64":
        if result.get("binary"):
            return f"Base64 · 二进制 {result.get('size', 0)} 字节"
        return f"Base64 · {len(result.get('text', ''))} 字符"
    if kind == "url":
        n = len(result.get("query") or {})
        return f"URL · {result.get('host') or '相对地址'} · {n} 个参数"
    return str(kind)
