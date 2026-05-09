"""增强 AkShare 访问东方财富等接口时的 HTTP 行为（请求头、超时、重试）。

东财部分接口对默认 Python requests 容易直接掐连接（RemoteDisconnected），
与是否使用代理无关。须在首次 `import akshare` 且会用到 `request_with_retry` 之前调用
`apply_akshare_request_patch()`。

默认 `Session.trust_env = True`，会遵循 HTTP(S)_PROXY 等环境变量，并在变量为空时尝试读取
GNOME「手动代理」（gsettings）。若需直连、或环境变量里残留失效代理，可设置
`ASTOCK_AKSHARE_HTTP_TRUST_ENV=0`。
"""
from __future__ import annotations

import logging
import os
import random
import shutil
import subprocess
import time
from typing import Dict, Tuple
from urllib.request import getproxies

import requests
from requests.adapters import HTTPAdapter

logger = logging.getLogger(__name__)

_PATCHED = False

_DEFAULT_HEADERS = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
        '(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36'
    ),
    'Referer': 'https://quote.eastmoney.com/',
    'Accept': 'application/json, text/plain, */*',
    'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
}


def _gsettings_str(schema: str, key: str) -> str | None:
    if not shutil.which('gsettings'):
        return None
    try:
        r = subprocess.run(
            ['gsettings', 'get', schema, key],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0 or not r.stdout:
        return None
    s = r.stdout.strip()
    if s.startswith("'") and s.endswith("'"):
        return s[1:-1]
    if s.startswith('"') and s.endswith('"'):
        return s[1:-1]
    return s or None


def _gnome_manual_http_proxy_urls() -> Dict[str, str] | None:
    """GNOME 桌面「手动代理」未写入环境变量时，从 gsettings 补全。"""
    mode = _gsettings_str('org.gnome.system.proxy', 'mode')
    if mode != 'manual':
        return None
    use_same = (_gsettings_str('org.gnome.system.proxy', 'use-same-proxy') or 'true').lower() == 'true'

    def http_pair(prefix: str) -> tuple[str, str] | None:
        host = _gsettings_str(f'org.gnome.system.proxy.{prefix}', 'host')
        port_s = _gsettings_str(f'org.gnome.system.proxy.{prefix}', 'port')
        if not host:
            return None
        port = int(port_s) if port_s and port_s.isdigit() else 8080
        return host, str(port)

    http = http_pair('http')
    if not http:
        return None
    http_url = f'http://{http[0]}:{http[1]}'
    if use_same:
        return {'http': http_url, 'https': http_url}
    https = http_pair('https')
    if not https:
        return {'http': http_url, 'https': http_url}
    https_url = f'http://{https[0]}:{https[1]}'
    return {'http': http_url, 'https': https_url}


def _session_proxy_dict() -> Dict[str, str] | None:
    """环境与 GNOME 手动代理合并；无则为 None。"""
    merged: Dict[str, str] = {}
    for scheme, addr in getproxies().items():
        if addr:
            merged[scheme] = addr
    gnome = _gnome_manual_http_proxy_urls()
    if gnome:
        for k, v in gnome.items():
            merged.setdefault(k, v)
    return merged or None


def apply_akshare_request_patch() -> None:
    global _PATCHED
    if _PATCHED:
        return

    import akshare.utils.func as ak_func
    import akshare.utils.request as ak_request

    def request_with_retry(
        url: str,
        params: Dict | None = None,
        timeout: int = 25,
        max_retries: int = 7,
        base_delay: float = 1.5,
        random_delay_range: Tuple[float, float] = (0.5, 2.5),
    ) -> requests.Response:
        last_exception: Exception | None = None
        for attempt in range(max_retries):
            try:
                with requests.Session() as session:
                    raw_trust = os.environ.get('ASTOCK_AKSHARE_HTTP_TRUST_ENV', '').strip().lower()
                    if raw_trust in ('0', 'false', 'no', 'off'):
                        session.trust_env = False
                    else:
                        session.trust_env = True
                    adapter = HTTPAdapter(pool_connections=1, pool_maxsize=1)
                    session.mount('http://', adapter)
                    session.mount('https://', adapter)
                    session.headers.update(_DEFAULT_HEADERS)
                    proxies = _session_proxy_dict() if session.trust_env else None
                    response = session.get(url, params=params, timeout=timeout, proxies=proxies)
                    response.raise_for_status()
                    return response
            except (requests.RequestException, ValueError) as e:
                last_exception = e
                if attempt < max_retries - 1:
                    delay = base_delay * (2**attempt) + random.uniform(*random_delay_range)
                    logger.warning(
                        'AkShare HTTP 请求失败，%.1fs 后重试 (%s/%s): %s',
                        delay,
                        attempt + 1,
                        max_retries,
                        e,
                    )
                    time.sleep(delay)
        assert last_exception is not None
        raise last_exception

    ak_request.request_with_retry = request_with_retry
    ak_func.request_with_retry = request_with_retry
    _PATCHED = True
    logger.debug('已应用 AkShare HTTP 请求补丁（东财请求头与重试）')
