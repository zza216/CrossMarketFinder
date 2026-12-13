"""Facebook Marketplace adapter (stub). No public API; login-walled; ToS
forbids automated access. Reported unavailable, not faked."""

from __future__ import annotations

from .base import Source


class FacebookSource(Source):
    name = "facebook"
    label = "Facebook Marketplace"
    kind = "marketplace"
    homepage = "https://www.facebook.com/marketplace"

    def available(self) -> bool:
        return False

    def reason(self) -> str:
        return "no public API; login-walled; ToS forbids automated access"


SOURCE = FacebookSource()
