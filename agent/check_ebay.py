#!/usr/bin/env python3
"""
check_ebay.py - verify eBay credentials and do ONE live search.

Run this before any live test. It:
  1. loads agent/.env (or the real environment),
  2. shows the keys MASKED (never prints them),
  3. requests an OAuth token, and
  4. runs one real Browse search and prints how many listings came back.

Exit codes: 0 = ok, 2 = missing keys, 3 = sandbox keys (need production), 4 = auth failed.
"""

import os
import sys

import envfile
import watch

QUERY = "Apple Pencil 2nd Generation"


def kind(value: str) -> str:
    up = value.upper()
    if "SBX" in up:
        return "SANDBOX"
    if "PRD" in up:
        return "PRODUCTION"
    return "unknown"


def mask(v: str) -> str:
    return f"{v[:4]}…{v[-4:]} ({len(v)} chars)" if v else "(empty)"


def main() -> int:
    envfile.load_dotenv()
    cid = os.environ.get("EBAY_CLIENT_ID", "")
    sec = os.environ.get("EBAY_CLIENT_SECRET", "")

    print("eBay credential check")
    print("─" * 56)
    if not cid or not sec:
        print("✗ EBAY_CLIENT_ID / EBAY_CLIENT_SECRET not set.")
        print("  Put them in agent/.env (see .env.example).")
        return 2

    print(f"  endpoint  : https://{watch.EBAY_HOST}  (production)")
    print(f"  client id : {mask(cid)}   [{kind(cid)}]")
    print(f"  secret    : {mask(sec)}   [{kind(sec)}]")

    if kind(cid) == "SANDBOX" or kind(sec) == "SANDBOX":
        print()
        print("✗ These look like SANDBOX keys. This agent uses eBay PRODUCTION")
        print("  (https://api.ebay.com), so sandbox keys return 401.")
        print("  Use the Production keyset (App ID contains '-PRD-', Cert ID starts 'PRD-').")
        return 3

    print()
    try:
        token = watch.ebay_token(cid, sec)
        print(f"✓ OAuth token OK ({len(token)} chars)")
    except Exception as exc:  # noqa: BLE001
        print(f"✗ Token request failed: {exc}")
        print("  → wrong keyset, or the Browse API is not enabled on the keyset.")
        return 4

    print(f"\nFetching up to 10 listings for '{QUERY}' …")
    try:
        records = watch.ebay_search(token, QUERY, limit=10)
    except Exception as exc:  # noqa: BLE001
        print(f"✗ Search failed: {exc}")
        return 4

    print(f"✓ got {len(records)} listing(s)")
    for r in records[:5]:
        cond = r.get("condition")
        print(f"    [{cond:<9}] ${r.get('landed'):>8.2f}  {(r.get('title') or '')[:50]}")
    if not records:
        print("  (0 results — try another query; key itself is valid)")
    print("\nAll good — you can run the live tests.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
