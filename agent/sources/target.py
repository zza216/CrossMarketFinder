"""Target adapter (stub). No public product/price API; internal endpoints are
unofficial and unreliable. Reported unavailable, not faked."""

from __future__ import annotations

from .base import Source


class TargetSource(Source):
    name = "target"
    label = "Target"
    kind = "retailer"
    homepage = "https://www.target.com"

    def available(self) -> bool:
        return False

    def reason(self) -> str:
        return "no public API; only unofficial internal endpoints"


SOURCE = TargetSource()
