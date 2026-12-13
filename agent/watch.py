#!/usr/bin/env python3
"""
watch.py - Cross Market Finder - M-1 data-sourcing spike + watchdog v0

PURPOSE (M-1 spike):
    Prove we can pull REAL prices with stable item IDs from a public source,
    snapshot them over time, and diff each run to detect price movement and
    new listings.

MODES:
    --demo    Offline sample data. No network, no credentials. Use this to
              verify the snapshot + diff mechanic end to end right now.
    --live    Query the eBay Browse API. Needs EBAY_CLIENT_ID and
              EBAY_CLIENT_SECRET in the environment (see .env.example).

DESIGN RULES (guardrails from FEASIBILITY.md):
    * Prices and links come ONLY from the source response - never invented.
    * If a fetch fails, we say so and skip - we do NOT fabricate data.
    * Every run is appended to data/alerts.log (evidence from run #1).
    * stdlib only (per AGENT.md): urllib, json, os, sys, argparse, datetime.

USAGE:
    python3 watch.py --demo                  # first run => sets baseline
    python3 watch.py --demo --tick 1         # simulate a price move / new listing
    python3 watch.py --live                  # real eBay data (needs creds)
    python3 watch.py --demo --loop 3600      # run every hour
"""

import argparse
import base64
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import envfile  # stdlib .env loader (secrets live in .env, never in code)

ROOT = Path(__file__).resolve().parent
envfile.load_dotenv()  # load agent/.env without overriding real env vars
DATA_DIR = ROOT / "data"
HISTORY_DIR = DATA_DIR / "history"
ALERTS_LOG = DATA_DIR / "alerts.log"
WATCHLIST = ROOT / "watchlist.json"

# eBay Browse API - production endpoints (real data). No sandbox: this agent is
# meant to run against live prices only.
EBAY_HOST = "api.ebay.com"
EBAY_TOKEN_URL = f"https://{EBAY_HOST}/identity/v1/oauth2/token"
EBAY_SEARCH_URL = f"https://{EBAY_HOST}/buy/browse/v1/item_summary/search"

# eBay conditionId -> our condition ladder (PLAN.md section 5)
EBAY_CONDITION = {
    "1000": "new", "1500": "new", "1750": "new",
    "2000": "refurb", "2010": "refurb", "2020": "refurb",
    "2030": "refurb", "2500": "refurb",
    "2750": "like-new",
    "3000": "good", "4000": "acceptable",
    "5000": "good", "6000": "acceptable",
    "7000": "for-parts",
}

# Condition floor: anything below this is dropped (PLAN.md section 5).
CONDITION_LADDER = ["new", "like-new", "refurb", "good", "acceptable"]
CONDITION_FLOOR = "acceptable"


# --------------------------------------------------------------------------- #
# Source adapters
# --------------------------------------------------------------------------- #
def demo_listings(tick=0):
    """Deterministic sample data so the mechanic can be tested offline.

    `tick` simulates time passing: prices drift down 2% per tick, and a new
    listing appears from tick 1 onward. This lets you see diffs without
    randomness.
    """
    factor = round(1.0 - 0.02 * tick, 4)
    base = [
        dict(id="demo-1", title="Apple Pencil (2nd Generation) - Sealed", price=119.00,
             shipping=0.0, condition="new", seller_rating=4.8, reviews=1200,
             url="https://example.com/demo-1"),
        dict(id="demo-2", title="Apple Pencil (2nd Generation) - Open box", price=99.00,
             shipping=4.99, condition="like-new", seller_rating=4.7, reviews=430,
             url="https://example.com/demo-2"),
        dict(id="demo-3", title="Apple Pencil (2nd Generation) - Refurbished", price=79.00,
             shipping=0.0, condition="refurb", seller_rating=4.6, reviews=210,
             url="https://example.com/demo-3"),
    ]
    out = []
    for r in base:
        r = dict(r)
        r["price"] = round(r["price"] * factor, 2)
        r["landed"] = round(r["price"] + r["shipping"], 2)
        r["source"] = "demo"
        r["currency"] = "USD"
        out.append(r)
    if tick >= 1:
        out.append(dict(id="demo-4", title="Apple Pencil (2nd Generation) - Like new (new seller)",
                        price=round(75.00 * factor, 2), shipping=0.0,
                        landed=round(75.00 * factor, 2), condition="like-new",
                        seller_rating=4.9, reviews=75,
                        url="https://example.com/demo-4", source="demo",
                        currency="USD"))
    return out


def http_json(url, headers=None, data=None, method="GET", timeout=20):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def ebay_token(client_id, client_secret):
    auth = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    body = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "scope": "https://api.ebay.com/oauth/api_scope",
    }).encode()
    headers = {
        "Authorization": f"Basic {auth}",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    return http_json(EBAY_TOKEN_URL, headers=headers, data=body, method="POST")["access_token"]


def normalize_ebay(it):
    """Map one eBay itemSummary to our canonical record."""
    price_obj = it.get("price", {}) or {}
    price = float(price_obj.get("value", "0") or 0)
    shipping = 0.0
    opts = it.get("shippingOptions") or []
    if opts:
        shipping = float(opts[0].get("shippingCost", {}).get("value", "0") or 0)
    seller = it.get("seller", {}) or {}
    try:
        rating = round(float(seller.get("feedbackPercentage", "0")) / 20.0, 2)  # 0-100 -> 0-5
    except (ValueError, TypeError):
        rating = 0.0
    return {
        "id": it.get("itemId"),
        "title": it.get("title"),
        "price": round(price, 2),
        "shipping": round(shipping, 2),
        "landed": round(price + shipping, 2),
        "condition": EBAY_CONDITION.get(str(it.get("conditionId")),
                                        (it.get("condition") or "unknown").lower()),
        "seller_rating": rating,
        "reviews": int(seller.get("feedbackScore", 0) or 0),
        "url": it.get("itemWebUrl"),
        "source": "ebay",
        "currency": price_obj.get("currency", "USD"),
    }


def ebay_search(token, query, limit=50):
    # No explicit 'sort' -> eBay 'Best Match' relevance. (Sorting by price
    # returned the cheapest 20 results, which are dominated by accessories and
    # empty boxes, not the product.)
    params = urllib.parse.urlencode({"q": query, "limit": str(limit)})
    headers = {
        "Authorization": f"Bearer {token}",
        "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
    }
    data = http_json(f"{EBAY_SEARCH_URL}?{params}", headers=headers)
    return [normalize_ebay(it) for it in data.get("itemSummaries", [])]


# --------------------------------------------------------------------------- #
# Storage + diff
# --------------------------------------------------------------------------- #
def item_dir(item_id):
    d = HISTORY_DIR / item_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_snapshot(item_id, records, ts):
    path = item_dir(item_id) / f"{ts}.json"
    path.write_text(json.dumps(
        {"item_id": item_id, "fetched_at": ts, "count": len(records),
         "listings": records}, indent=2))
    return path


def load_latest_snapshot(item_id):
    files = sorted(item_dir(item_id).glob("*.json"))
    return json.loads(files[-1].read_text()) if files else None


def apply_condition_floor(records):
    """Drop anything below the accepted condition floor."""
    return [r for r in records
            if r.get("condition") in CONDITION_LADDER
            and CONDITION_LADDER.index(r["condition"]) <= CONDITION_LADDER.index(CONDITION_FLOOR)]


def fmt_table(records, limit=5):
    rows = sorted(records, key=lambda r: r["landed"])[:limit]
    lines = [f"{'ID':<10} {'COND':<10} {'LANDED':>9}  TITLE", "-" * 72]
    for r in rows:
        lines.append(f"{(r['id'] or '?')[:8]:<10} {r['condition']:<10} "
                     f"${r['landed']:>8.2f}  {(r['title'] or '')[:42]}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# One item: fetch -> diff -> report -> store
# --------------------------------------------------------------------------- #
def process(item, records, ts, mode):
    iid = item["id"]
    records = apply_condition_floor(records)

    prev = load_latest_snapshot(iid)
    prev_listings = prev["listings"] if prev else []
    prev_by_id = {r["id"]: r for r in prev_listings}
    curr_by_id = {r["id"]: r for r in records}

    new = [r for r in records if r["id"] not in prev_by_id]
    gone = [r for r in prev_listings if r["id"] not in curr_by_id]
    changes = [(prev_by_id[rid]["price"], r) for rid, r in curr_by_id.items()
               if rid in prev_by_id and r["price"] != prev_by_id[rid]["price"]]

    best = min(records, key=lambda r: r["landed"]) if records else None
    prev_best = min(prev_listings, key=lambda r: r["landed"]) if prev_listings else None

    # ---- report ----
    print(f"\n{'=' * 72}")
    print(f"  {item.get('label', iid)}  [{iid}]   mode={mode}  @ {ts}")
    print(f"{'=' * 72}")
    if not records:
        print("  NO DATA - source returned nothing. Nothing recorded (no fabrication).")
        _log(ts, iid, mode, 0, None, 0)
        return

    print(fmt_table(records))
    print(f"\n  Listings (after condition floor '{CONDITION_FLOOR}'): {len(records)}")

    alerts = []
    if prev is None:
        alerts.append(f"BASELINE SET: {len(records)} listings, best landed "
                      f"${best['landed']:.2f}")
    else:
        if best and prev_best and best["landed"] < prev_best["landed"]:
            alerts.append(f"NEW LOW: best landed ${best['landed']:.2f} "
                          f"(was ${prev_best['landed']:.2f})")
    if item.get("target") and best and best["landed"] <= item["target"]:
        alerts.append(f"TARGET HIT: best landed ${best['landed']:.2f} "
                      f"<= target ${item['target']:.2f}")
    for r in new:
        if prev is not None:
            alerts.append(f"NEW LISTING: {(r['title'] or '')[:44]} (${r['landed']:.2f})")
    for old_p, r in changes:
        arrow = "DROP" if r["price"] < old_p else "RISE"
        alerts.append(f"PRICE {arrow}: {(r['title'] or '')[:36]} "
                      f"${old_p:.2f} -> ${r['price']:.2f}")
    for r in gone:
        alerts.append(f"SOLD/GONE: {(r['title'] or '')[:44]}")

    if alerts:
        print("\n  ALERTS")
        for a in alerts:
            print(f"    * {a}")

    save_snapshot(iid, records, ts)
    _log(ts, iid, mode, len(records), best["landed"], len(alerts))


def _log(ts, iid, mode, count, best_landed, n_alerts):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    best = f"{best_landed:.2f}" if best_landed is not None else "NA"
    with ALERTS_LOG.open("a") as fh:
        fh.write(f"{ts}\t{iid}\tmode={mode}\tcount={count}\t"
                 f"best_landed={best}\talerts={n_alerts}\n")


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def fetch(item, mode, tick):
    if mode == "demo":
        return demo_listings(tick)
    if mode == "live":
        cid = os.environ.get("EBAY_CLIENT_ID")
        secret = os.environ.get("EBAY_CLIENT_SECRET")
        if not cid or not secret:
            print("ERROR: --live needs EBAY_CLIENT_ID and EBAY_CLIENT_SECRET.")
            sys.exit(2)
        try:
            token = ebay_token(cid, secret)
            return ebay_search(token, item["query"])
        except Exception as exc:  # guardrail: fail loudly, never fabricate
            print(f"ERROR: eBay fetch failed for '{item['query']}': {exc}")
            return []
    raise SystemExit("unknown mode")


def load_items(only_id=None):
    cfg = json.loads(WATCHLIST.read_text())
    items = cfg.get("items", [])
    if only_id:
        items = [i for i in items if i["id"] == only_id]
    return items


def now_ts():
    # Microsecond precision avoids collisions when runs happen fast (tests).
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def run_once(args, mode):
    ts = now_ts()
    for item in load_items(args.item):
        records = fetch(item, mode, args.tick)
        process(item, records, ts, mode)
    print(f"\n  Log: {ALERTS_LOG}")


def main():
    p = argparse.ArgumentParser(description="Cross Market Finder - M-1 spike / watchdog v0")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--demo", action="store_true", help="offline sample data")
    g.add_argument("--live", action="store_true", help="query eBay Browse API")
    p.add_argument("--tick", type=int, default=0, help="demo only: simulate time passing")
    p.add_argument("--item", help="watchlist item id to run (default: all)")
    p.add_argument("--loop", type=int, metavar="SECONDS",
                   help="repeat every N seconds (omit to run once)")
    args = p.parse_args()

    print("Cross Market Finder - M-1 SPIKE (watchdog v0)")
    print("Goal: prove real prices + stable IDs, snapshot, and diff.")

    if args.demo:
        mode = "demo"
    elif args.live:
        mode = "live"
    elif os.environ.get("EBAY_CLIENT_ID") and os.environ.get("EBAY_CLIENT_SECRET"):
        mode = "live"
    else:
        print("\nNo mode chosen and no eBay credentials found.")
        print("Run:  python3 watch.py --demo        (offline, works now)")
        print("  or  set EBAY_CLIENT_ID / EBAY_CLIENT_SECRET and run:  python3 watch.py --live")
        sys.exit(2)

    if args.loop:
        print(f"Looping every {args.loop}s. Ctrl-C to stop.")
        while True:
            run_once(args, mode)
            time.sleep(args.loop)
    else:
        run_once(args, mode)


if __name__ == "__main__":
    main()
