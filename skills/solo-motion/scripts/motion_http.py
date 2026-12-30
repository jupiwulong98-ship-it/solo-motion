"""直连 HTTPS。签名链接与第三方响应体只在进程内使用。"""

import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit


class ProviderError(RuntimeError):
    """仅允许返回可以在终端安全展示的错误信息。"""


def _parts(url):
    if not isinstance(url, str) or len(url) > 32768 or re.search(r"[\s\\#\x00-\x1f]", url):
        raise ProviderError("服务地址格式不符")
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        valid = (
            parts.scheme == "https"
            and parts.port in (443, None)
            and parts.username is None
            and re.fullmatch("[a-z0-9.-]+", host)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ProviderError("仅支持公网 HTTPS 默认端口")
    return parts


def _connection(host):
    # 校验后固定本次连接使用的 IP，仍用原域名做 TLS 证书验证。
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    for *_, addr in addresses:
        ip = ipaddress.ip_address(addr[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise ProviderError("拒绝非公网地址")
    if not addresses:
        raise ProviderError("域名没有可用地址")
    conn = http.client.HTTPSConnection(host, timeout=90, context=ssl.create_default_context())

    def connect(address, *args, **kwargs):
        # 仅 TCP 尚未建立时可尝试下一个已检查的地址。不得重送已发出的请求。
        for *_, addr in addresses:
            try:
                return socket.create_connection((addr[0], 443), *args, **kwargs)
            except OSError:
                continue
        raise ProviderError("无法建立到服务端的连接")

    conn._create_connection = connect
    return conn


@contextmanager
def _response(method, url, headers, body=None):
    parts = _parts(url)
    target = (parts.path or "/") + (("?" + parts.query) if parts.query else "")
    conn = None
    try:
        conn = _connection(parts.hostname)
        conn.request(method, target, body=body, headers=headers)
        with conn.getresponse() as response:
            if not 200 <= response.status < 300:
                raise ProviderError(f"服务返回 HTTP {response.status}，不自动跟随跳转或重提")
            yield response
    except (OSError, http.client.HTTPException, ValueError, UnicodeError, OverflowError):
        # 不回显底层异常，它可能包含原始 URL、密钥或响应体。
        raise ProviderError(
            "请求或文件处理失败，请核对网络与本地文件；提交结果不明时不要重投"
        ) from None
    finally:
        if conn:
            conn.close()


def _object(response):
    limit = 4 * 1024 * 1024
    data = response.read(limit + 1)
    if len(data) > limit:
        raise ProviderError("接口响应过大")
    try:
        obj = json.loads(data)
    except (ValueError, RecursionError):
        raise ProviderError("无法解析接口返回的 JSON") from None
    if not isinstance(obj, dict):
        raise ProviderError("接口响应结构异常")
    return obj


def request(method, url, key, payload=None, headers=None):
    body = None if payload is None else json.dumps(payload, allow_nan=False).encode()
    hdr = {"Authorization": "Bearer " + key, "Content-Type": "application/json", **(headers or {})}
    with _response(method, url, hdr, body) as response:
        return _object(response)


def upload(url, path, filename, *, key=None, fields=None):
    # OSS 表单参数来自上传凭证。绝不能把百炼 Authorization 传给 OSS。
    if key is None and not _parts(url).hostname.endswith(".aliyuncs.com"):
        raise ProviderError("临时上传地址不属于阿里云")
    boundary = uuid.uuid4().hex
    prefix = "".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
        for name, value in (fields or {}).items()
    )
    prefix += (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"'
        "\r\nContent-Type: application/octet-stream\r\n\r\n"
    )
    start = prefix.encode()
    end = f"\r\n--{boundary}--\r\n".encode()
    headers = {
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "Content-Length": str(len(start) + path.stat().st_size + len(end)),
    }
    if key is not None:
        headers["Authorization"] = "Bearer " + key

    def chunks():
        yield start
        with path.open("rb") as src:
            yield from iter(lambda: src.read(1024 * 1024), b"")
        yield end

    with _response("POST", url, headers, chunks()) as response:
        if key is not None:
            return _object(response)


def download(url, dest: Path):
    """结果文件只用签名 URL 下载。临时文件与目标同卷，原子登记且不覆盖。"""
    if isinstance(url, str) and url.startswith("http://"):
        # 万相示例使用 HTTP 结果地址。只允许在原域名直接改用 HTTPS。
        url = "https://" + url[7:]
    if dest.exists():
        raise ProviderError("原片已存在，请先核对任务记录")
    limit = 1024**3
    temp = None
    try:
        with _response("GET", url, {}) as response:
            expected = response.getheader("Content-Length")
            if expected is not None and not 0 < int(expected) <= limit:
                raise ProviderError("结果长度异常或超过 1 GiB")
            content_type = response.getheader("Content-Type", "").lower()
            if "html" in content_type or "json" in content_type:
                raise ProviderError("视频地址返回了网页或错误信息")
            with tempfile.NamedTemporaryFile(dir=dest.parent, suffix=".part", delete=False) as file:
                temp = Path(file.name)
                total = 0
                for block in iter(lambda: response.read(1024 * 1024), b""):
                    total += len(block)
                    if total > limit:
                        raise ProviderError("视频超过 1 GiB")
                    file.write(block)
                file.flush()
                os.fsync(file.fileno())
            if not total or (expected is not None and total != int(expected)):
                raise ProviderError("视频下载不完整，请从原任务恢复")
            # 调用方仍要做 FFprobe 与完整解码验证。
            with temp.open("rb") as src:
                if src.read(12)[4:8] != b"ftyp":
                    raise ProviderError("结果缺少 MP4 文件头")
            if os.name == "nt":
                # Windows 的 rename 不覆盖现有文件，同样可用于不支持硬链接的盘。
                os.rename(temp, dest)
            else:
                os.link(temp, dest)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
