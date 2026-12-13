"""eBay adapter - OEM Browse API (new + used). Wraps the proven watch.py code."""

from __future__ import annotations

import os

import watch  # noqa: E402  (same directory; reuse the tested eBay code)

from .base import Source


class EbaySource(Source):
    name = "ebay"
    label = "eBay"
    kind = "marketplace"
    homepage = "https://www.ebay.com"

    def available(self) -> bool:
        return bool(os.environ.get("EBAY_CLIENT_ID") and
                    os.environ.get("EBAY_CLIENT_SECRET"))

    def reason(self) -> str:
        return "" if self.available() else "missing EBAY_CLIENT_ID / EBAY_CLIENT_SECRET"

    def search(self, query: str, limit: int = 20) -> list[dict]:
        token = watch.ebay_token(os.environ["EBAY_CLIENT_ID"],
                                 os.environ["EBAY_CLIENT_SECRET"])
        return watch.ebay_search(token, query, limit)


SOURCE = EbaySource()
