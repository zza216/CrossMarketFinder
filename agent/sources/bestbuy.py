"""
Best Buy adapter - Best Buy Developer API (free key at developer.bestbuy.com).

Best Buy sells NEW only, so this widens the "new retail" side of the
comparison. Reads `BESTBUY_API_KEY` from the environment. If the key is missing
it is simply unavailable (no fabrication).

NOTE: endpoint shape is written from the public docs but is NOT yet verified
against a live key - it will be confirmed in the source spike.
"""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request

from .base import Source

ENDPOINT = "https://api.bestbuy.com/v1/products"


class BestBuySource(Source):
    name = "bestbuy"
    label = "Best Buy"
    kind = "retailer"
    homepage = "https://www.bestbuy.com"

    def available(self) -> bool:
        return bool(os.environ.get("BESTBUY_API_KEY"))

    def reason(self) -> str:
        return "" if self.available() else "missing BESTBUY_API_KEY (free at developer.bestbuy.com)"

    def search(self, query: str, limit: int = 20) -> list[dict]:
        # Best Buy query syntax: products((search="term"))
        q = f'products((search="{query}"))'
        params = urllib.parse.urlencode({
            "apiKey": os.environ["BESTBUY_API_KEY"],
            "format": "json",
            "pageSize": min(limit, 100),
            "show": "sku,name,salePrice,regularPrice,url,condition,shippingCost",
        })
        url = f"{ENDPOINT}({urllib.parse.quote(q)})?{params}"
        req = urllib.request.Request(url, headers={"User-Agent": "CrossMarketFinder/0.1"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        out = []
        for it in data.get("products", []) or []:
            price = it.get("salePrice") or it.get("regularPrice")
            if price in (None, ""):
                continue
            price = float(price)
            shipping = float(it.get("shippingCost") or 0 or 0)
            out.append({
                "id": f"bestbuy:{it.get('sku')}",
                "title": it.get("name"),
                "price": round(price, 2),
                "shipping": round(shipping, 2),
                "landed": round(price + shipping, 2),
                "condition": "new",
                "seller_rating": 4.5,     # first-party retailer baseline
                "reviews": 0,
                "warranty_months": 12,    # manufacturer warranty assumed on new
                "delivery_days": None,
                "url": it.get("url"),
                "source": self.name,
                "currency": "USD",
            })
        return out


SOURCE = BestBuySource()
