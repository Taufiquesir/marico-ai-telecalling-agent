"""Tiny blocking HTTP POST helper (stdlib only) shared by provider implementations.

Providers receive it as a callable so tests can inject a fake. Errors are normalised to HttpFailure so no
provider ever leaks a URL query, header or API key in an exception message.
"""
from __future__ import annotations

import socket
import urllib.error
import urllib.request
from collections.abc import Callable


class HttpFailure(Exception):
    def __init__(self, kind: str, status: int | None = None) -> None:
        super().__init__(f"{kind}{'' if status is None else f' ({status})'}")
        self.kind, self.status = kind, status       # kind: timeout | connection | http


HttpPost = Callable[[str, dict[str, str], bytes, float], tuple[int, bytes]]


def post(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:      # noqa: S310 - https URLs only (see providers)
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()[:2000]
    except (TimeoutError, socket.timeout) as exc:
        raise HttpFailure("timeout") from exc
    except urllib.error.URLError as exc:
        raise HttpFailure("timeout" if isinstance(exc.reason, (TimeoutError, socket.timeout)) else "connection") from exc
