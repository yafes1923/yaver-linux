"""Open an address and follow redirects only to addresses the caller accepts: looked at before the request goes there."""
from __future__ import annotations

from typing import Any, Callable
import urllib.request


class _Checked(urllib.request.HTTPRedirectHandler):
    def __init__(self, check: Callable[[str], Any]) -> None:
        self.check = check

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.check(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_checked(request, check: Callable[[str], Any], *, timeout: float):
    """``check`` raises for an address that must not be asked."""
    check(request if isinstance(request, str) else request.full_url)
    return urllib.request.build_opener(_Checked(check)).open(request, timeout=timeout)
