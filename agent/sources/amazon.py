"""Amazon adapter (stub).

The Product Advertising API requires an Amazon Associates account with
qualifying sales; scraping is against ToS and heavily bot-blocked. So Amazon is
reported unavailable rather than faked.
"""

from __future__ import annotations

from .base import Source


class AmazonSource(Source):
    name = "amazon"
    label = "Amazon"
    kind = "retailer"
    homepage = "https://www.amazon.com"

    def available(self) -> bool:
        return False

    def reason(self) -> str:
        return "no open API (PA-API needs Associates w/ sales); scraping is ToS-blocked"


SOURCE = AmazonSource()
