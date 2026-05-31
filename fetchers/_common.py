"""直连 HTTP 数据源共享工具：重试、编码、归一化。"""
from __future__ import annotations

import logging
import re
import time
from typing import Callable

import requests

logger = logging.getLogger(__name__)

_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
)


def normalize_code(raw_code: str) -> str:
    code = str(raw_code).strip().lower()
    if "." in code:
        code = code.split(".", 1)[0]
    for prefix in ("sh", "sz", "bj", "sse", "szse", "bse"):
        if code.startswith(prefix):
            code = code[len(prefix):]
    digits = "".join(ch for ch in code if ch.isdigit())
    if len(digits) >= 6:
        return digits[-6:].zfill(6)
    return code.zfill(6)


def market_prefix(code: str) -> str:
    c = normalize_code(code)
    if c.startswith(("6", "9")):
        return "sh"
    if c.startswith("8"):
        return "bj"
    return "sz"


def prefixed_code(code: str) -> str:
    return f"{market_prefix(code)}{normalize_code(code)}"


def retry_get(url: str, *, timeout: int = 15, max_retries: int = 3,
              delay: float = 2.0, headers: dict | None = None,
              params: dict | None = None) -> requests.Response:
    hdrs = {"User-Agent": _UA}
    if headers:
        hdrs.update(headers)
    last_err: Exception | None = None
    for attempt in range(max_retries):
        try:
            resp = requests.get(url, headers=hdrs, params=params, timeout=timeout)
            resp.raise_for_status()
            return resp
        except Exception as exc:
            last_err = exc
            if attempt < max_retries - 1:
                time.sleep(delay)
    raise last_err  # type: ignore[misc]


def retry_call(func: Callable, *args, max_retries: int = 3, delay: float = 2.0, **kwargs):
    last_err: BaseException | None = None
    for attempt in range(max_retries):
        try:
            return func(*args, **kwargs)
        except Exception as exc:
            last_err = exc
            if attempt < max_retries - 1:
                time.sleep(delay)
    raise last_err  # type: ignore[misc]


def fetch_gbk(url: str, *, timeout: int = 10) -> str:
    req = requests.Request("GET", url, headers={"User-Agent": _UA})
    resp = requests.Session().send(req.prepare(), timeout=timeout)
    resp.raise_for_status()
    return resp.content.decode("gbk", errors="replace")


def create_eastmoney_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({
        "User-Agent": _UA,
        "Referer": "https://data.eastmoney.com/",
    })
    return session


def safe_float(val, *, default: float | None = None) -> float | None:
    if val is None or val == "" or val == "-":
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default
