"""
出站 HTTP 安全护栏
统一处理服务端发起的图片/接口抓取，避免 SSRF 与无上限下载。

防护内容：
- 仅允许 http/https
- 域名解析后拒绝内网 / 回环 / 链路本地 / 保留地址（含云元数据 169.254.169.254）
- 重定向逐跳校验，防止 302 跳到内网
- 响应体大小上限，防止磁盘/内存被撑爆

参考：backend/app.py 的 /api/image_proxy、/api/images/transfer，
     backend/services/publish_service.py 的图片转存，gallery 的 AI 生图回取。
"""
import ipaddress
import socket
import urllib.parse
import urllib.request

# 默认响应体上限：20MB（单张图片留足余量）
DEFAULT_MAX_BYTES = 20 * 1024 * 1024


class BlockedURLError(ValueError):
    """URL 或响应被安全策略拒绝（调用方应转成 400 返回）"""


def _is_blocked_ip(ip_text):
    """判断 IP 是否属于禁止访问的范围"""
    try:
        ip = ipaddress.ip_address(ip_text)
    except ValueError:
        # 解析不出 IP 一律拒绝（例如空字符串）
        return True
    return (
        ip.is_private          # 10/8、172.16/12、192.168/16、127/8、::1 等
        or ip.is_loopback
        or ip.is_link_local    # 169.254/16（云元数据服务）
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def validate_url(url, allow_private=False):
    """校验 URL 是否允许出站；不允许时抛 BlockedURLError"""
    if not isinstance(url, str) or not url.strip():
        raise BlockedURLError('URL 为空')

    url = url.strip()
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ('http', 'https'):
        raise BlockedURLError('仅支持 http/https URL')

    host = parsed.hostname
    if not host:
        raise BlockedURLError('URL 缺少主机名')

    if allow_private:
        return url

    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise BlockedURLError(f'域名解析失败: {host}') from exc

    if not infos:
        raise BlockedURLError(f'域名解析失败: {host}')

    for info in infos:
        ip_text = info[4][0]
        if _is_blocked_ip(ip_text):
            raise BlockedURLError(f'禁止访问内网或保留地址: {host}')
    return url


class _RedirectGuard(urllib.request.HTTPRedirectHandler):
    """重定向处理器：每一跳都重新校验，防止被跳到内网"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            validate_url(newurl)
        except BlockedURLError as exc:
            raise urllib.error.HTTPError(
                newurl, code, f'重定向被安全策略拒绝: {exc}', headers, fp
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_RedirectGuard)


def open_url(url, timeout=15, headers=None, max_bytes=DEFAULT_MAX_BYTES, allow_private=False):
    """带安全校验的 GET 请求

    Returns:
        tuple: (data: bytes, content_type: str)

    Raises:
        BlockedURLError: URL 不安全或响应体超限
        urllib.error.HTTPError / urllib.error.URLError: 网络层错误，交由调用方处理
    """
    validate_url(url, allow_private=allow_private)

    req = urllib.request.Request(url)
    for key, value in (headers or {}).items():
        req.add_header(key, value)

    resp = _OPENER.open(req, timeout=timeout)
    try:
        content_type = resp.headers.get('Content-Type', '')
        limit = max_bytes if max_bytes else DEFAULT_MAX_BYTES
        data = resp.read(limit + 1)
    finally:
        resp.close()

    if max_bytes and len(data) > limit:
        raise BlockedURLError(f'响应体超过 {limit // (1024 * 1024)}MB 限制')
    return data, content_type
