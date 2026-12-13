"""
sources - the source registry.

Adding a marketplace/retailer:
    1. create `sources/<name>.py` with a `Source` subclass + `SOURCE = ...`
    2. add it to `MODULES` below
That is the entire change. `find.py`, the tools, and the UI read this registry.

All adapters are READ-ONLY.
"""

from __future__ import annotations

from . import amazon, bestbuy, ebay, facebook, target, walmart
from .base import Source  # re-export

MODULES = [ebay, bestbuy, walmart, amazon, target, facebook]

REGISTRY: dict[str, Source] = {m.SOURCE.name: m.SOURCE for m in MODULES}
ORDER = [m.SOURCE.name for m in MODULES]


def statuses() -> list[dict]:
    """Every known source with availability + reason (for honesty in the UI)."""
    return [REGISTRY[n].status() for n in ORDER]


def available_names() -> list[str]:
    return [n for n in ORDER if REGISTRY[n].available()]


def search(query: str, source: str = "auto", limit: int = 20) -> dict:
    """Search one source or all available ones.

    Returns {"listings": [...], "used": [...], "skipped": [...]} where
    `skipped` explains any unavailable source (never silently dropped).
    """
    names = available_names() if source in ("auto", "", None) else [source]
    listings, used, skipped = [], [], []
    for name in names:
        src = REGISTRY.get(name)
        if src is None:
            skipped.append({"name": name, "reason": "unknown source"})
            continue
        if not src.available():
            skipped.append({"name": name, "reason": src.reason()})
            continue
        try:
            rows = src.search(query, limit) or []
            for r in rows:
                r["id"] = f"{name}:{r.get('id')}"       # globally unique id
                r["source"] = name
            listings += rows
            used.append({"name": name, "label": src.label, "count": len(rows)})
        except Exception as exc:  # noqa: BLE001 - report, never fabricate
            skipped.append({"name": name, "reason": f"error: {exc}"})
    return {"listings": listings, "used": used, "skipped": skipped}
