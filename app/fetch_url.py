"""读取在线索引 / 下载文件:支持 http(s)、file:// 和本地路径(相对引用按索引所在位置解析)。"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

USER_AGENT = "Lovingcool_Controler/0.1"
DEFAULT_MAX_BYTES = 16 * 1024 * 1024


class FetchError(Exception):
    """给用户看的读取 / 下载错误。"""


def _is_http(src: str) -> bool:
    return src.lower().startswith(("http://", "https://"))


def _path_from_src(src: str) -> Path:
    if src.lower().startswith("file://"):
        parsed = urllib.parse.urlparse(src)
        return Path(urllib.request.url2pathname(parsed.path))
    return Path(src)


def resolve_url(ref: str, base: str | None) -> str:
    """把索引里的相对引用(ref)解析成相对索引地址(base)的绝对地址。"""
    ref = str(ref or "").strip()
    if not ref or not base:
        return ref
    if _is_http(ref) or ref.lower().startswith("file://"):
        return ref
    base = str(base).strip()
    if _is_http(base):
        return urllib.parse.urljoin(base, ref)
    p = Path(ref)
    if p.is_absolute():
        return str(p)
    return str((_path_from_src(base).parent / p).resolve())


def fetch_bytes(src: str, *, timeout: float = 10.0, max_bytes: int = DEFAULT_MAX_BYTES) -> bytes:
    src = str(src or "").strip()
    if not src:
        raise FetchError("地址为空")
    if _is_http(src):
        req = urllib.request.Request(src, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:      # noqa: S310 (地址由用户提供)
                data = resp.read(max_bytes + 1)
        except urllib.error.HTTPError as e:
            raise FetchError(f"下载失败:HTTP {e.code} {e.reason}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            reason = getattr(e, "reason", e)
            raise FetchError(f"无法访问 {src}:{reason}") from None
    else:
        path = _path_from_src(src)
        try:
            size = path.stat().st_size
            if size > max_bytes:
                raise FetchError(f"{path.name} 太大({size // 1024 // 1024} MB),上限 {max_bytes // 1024 // 1024} MB")
            data = path.read_bytes()
        except FetchError:
            raise
        except OSError as e:
            raise FetchError(f"读取 {path} 失败:{e.strerror or e}") from None
    if len(data) > max_bytes:
        raise FetchError(f"内容太大,超过 {max_bytes // 1024 // 1024} MB 上限")
    return data


def fetch_json(src: str, *, timeout: float = 10.0, max_bytes: int = DEFAULT_MAX_BYTES):
    data = fetch_bytes(src, timeout=timeout, max_bytes=max_bytes)
    try:
        return json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as e:
        raise FetchError(f"不是有效的 JSON:{e}") from None
