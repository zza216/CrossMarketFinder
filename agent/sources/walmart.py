"""Walmart adapter (stub).

Walmart has no open price API. The Affiliate/IO API is approval-gated and there
is no key yet, so this reports itself unavailable - honestly, in the UI.
"""

from __future__ import annotations

from .base import Source


class WalmartSource(Source):
    name = "walmart"
    label = "Walmart"
    kind = "retailer"
    homepage = "https://www.walmart.com"

    def available(self) -> bool:
        return False

    def reason(self) -> str:
        return "no open API; affiliate API is approval-gated (not wired)"


SOURCE = WalmartSource()
