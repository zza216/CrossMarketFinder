"""
sources.base - the one contract every marketplace/retailer adapter implements.

Adding a new source is: create `sources/<name>.py`, subclass `Source`, export a
module-level `SOURCE = YourSource()`, and register it in `sources/__init__.py`.
Nothing else changes - `find.py` and the UI read the registry.

Every adapter is READ-ONLY. There is no buy/pay/send tool anywhere.
"""

from __future__ import annotations


class Source:
    """A read-only price source. Subclasses set the class attrs and implement
    `available`/`reason`/`search`."""

    name: str = "unnamed"
    label: str = "Unnamed"
    kind: str = "retailer"          # "marketplace" | "retailer"
    homepage: str = ""

    # --- availability (keys/env, not prompts) -------------------------------
    def available(self) -> bool:
        """True only if this adapter can actually be called right now."""
        return False

    def reason(self) -> str:
        """Human reason when `available()` is False ("" when available)."""
        return "not implemented"

    # --- the contract -------------------------------------------------------
    def search(self, query: str, limit: int = 20) -> list[dict]:
        """Return canonical listing records. MUST NOT fabricate data."""
        return []

    # --- reporting ----------------------------------------------------------
    def status(self) -> dict:
        ok = self.available()
        return {"name": self.name, "label": self.label, "kind": self.kind,
                "homepage": self.homepage, "available": ok,
                "reason": "" if ok else self.reason()}
