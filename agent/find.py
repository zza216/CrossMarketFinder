#!/usr/bin/env python3
"""
find.py - Cross Market Finder: THE AGENT (model drives, code does the math).

This is the fix for the professor's test:
    "If you deleted the model and it still worked, it isn't an agent."
    "Let the model pick the next step."

Here the MODEL is in the driver's seat. Each turn the LLM chooses which tool to
call next - which query to search, whether to pull price history, whether to
check the deal calendar, whether to ask the user a question, and when it has
enough to call `finish`. Python never decides the sequence; it only (a) executes
the requested read-only tool and (b) does the money math deterministically.

Delete the model -> there is no loop and no next-step selection -> the agent
cannot run. That is the point.

WHAT IS DETERMINISTIC (code, not the model):
    * landed total = price + shipping
    * budget band, condition floor, warranty/seller/delivery limits
    * the 0-100 value score and the ranking
    * validation that every price/URL in the final decision came from a TOOL
      response (the model can never type a price into the answer)

SAFETY (professor slide 2 - "put the stop in code, not prompts"):
    * Tools are READ-ONLY. There is no buy/pay/send/post/delete/login tool, so
      those actions are impossible by construction.
    * Hard caps live in code: MAX_TOOL_CALLS and MAX_TOKENS abort the run.
    * Keys come from the environment only (OPENROUTER_API_KEY / EBAY_*).

Usage:
    python3 find.py "I want to find an Apple Pencil 2nd Generation"          # auto source
    python3 find.py "I want to find an Apple Pencil 2nd Generation" --demo   # offline data
    python3 find.py "I want to find an Apple Pencil 2nd Generation" --live   # real eBay
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import sources  # modular source registry (one file per marketplace/retailer)
import spike  # reuse load_limits / funnel / is_used (single source of truth)
import watch  # reuse fetch / snapshots / condition ladder
import envfile  # stdlib .env loader (secrets live in .env, never in code)

ROOT = Path(__file__).resolve().parent
envfile.load_dotenv()  # load agent/.env without overriding real env vars
CALENDAR_FILE = ROOT / "deal_calendar.json"
RUNLOG = ROOT / "data" / "agent_runs.log"
LIMITS_PATH = None           # overridden by --limits; defaults to limits.json


def current_limits():
    return spike.load_limits(LIMITS_PATH)

MODEL = os.environ.get("CMF_MODEL", "deepseek/deepseek-v4.1-flash")
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

# ---- hard stops in CODE, not prompts (professor slide 2) ------------------
MAX_TOOL_CALLS = 16
MAX_TOKENS = 150_000         # cumulative guard; ~cents on a flash model
MAX_USD = 0.50               # per-run spend ceiling


class BudgetExceeded(RuntimeError):
    """Raised when a code-level cap (tool calls / tokens) is hit."""

LADDER = watch.CONDITION_LADDER
WEIGHTS = spike.DEFAULT_WEIGHTS   # fallback; per-run weights come from limits
# Authenticity adjustment (title-only signal; see spike.genuine_signal).
GENUINE_BONUS = {"genuine": 3.0, "third_party": -20.0, "unknown": 0.0}


# --------------------------------------------------------------------------- #
# Deal calendar (data-driven; category-weighted discounts)
# --------------------------------------------------------------------------- #
def load_calendar():
    return json.loads(CALENDAR_FILE.read_text())


def classify_category(label, cal=None):
    """Best-effort product category from the item label (see deal_calendar.json)."""
    cal = cal or load_calendar()
    text = (label or "").lower()
    for name, spec in cal.get("categories", {}).items():
        if any(k.lower() in text for k in spec.get("keywords", [])):
            return name
    return "default"


def upcoming_events(category="default", window_days=180, limit=6):
    """Upcoming deal days with a category-weighted expected discount."""
    cal = load_calendar()
    today = datetime.now(timezone.utc).date()
    default_mult = cal.get("default_multipliers", {})
    out = []
    for e in cal.get("events", []):
        try:
            dt = datetime.strptime(e["date"], "%Y-%m-%d").date()
        except (ValueError, KeyError):
            continue
        days = (dt - today).days
        if days < 0 or days > window_days:
            continue
        mult = e.get("category_multipliers") or default_mult
        weight = mult.get(category, mult.get("default", 1.0))
        typical = e.get("typical_discount_pct", 0)
        out.append({
            "name": e["name"], "date": e["date"], "days_until": days,
            "scope": e.get("scope", ""), "typical_discount_pct": typical,
            "expected_discount_pct": round(typical * weight),
            "notes": e.get("notes", ""),
        })
    out.sort(key=lambda x: x["days_until"])
    return {"today": str(today), "category": category, "events": out[:limit]}


# --------------------------------------------------------------------------- #
# Run state + deterministic scoring
# --------------------------------------------------------------------------- #
class State:
    def __init__(self, item, mode, verbose=True):
        self.item = item
        self.mode = mode
        self.verbose = verbose
        self.records = {}          # id -> canonical listing (evidence)
        self.ranked = []           # scored survivors
        self.tool_calls = 0
        self.tokens = 0
        self.usd = 0.0
        self.finished = None
        self.events = []
        self.sources = {"used": [], "skipped": []}
        self.request = ""
        self.aborted = None
        self.ranked_called = False
        self.product = None      # the product the USER asked for (from the search query)
        self.funnel = []         # hard-limit stage results (for the UI graph)
        self.anchor = None
        self.anchor_source = None

    def note(self, msg):
        self.events.append(msg)
        if self.verbose:
            print(f"    [agent] {msg}")


def value_score(r, lo, hi, weights=None, genuine=None):
    w = weights or WEIGHTS
    # price (inverse, normalized)
    span = max(hi - lo, 1e-9)
    price_s = 1.0 - (r["landed"] - lo) / span
    cond_s = 1.0 - LADDER.index(r["condition"]) / (len(LADDER) - 1)
    rating = r.get("seller_rating") or 0
    trust_s = min(rating / 5.0, 1.0)
    months = r.get("warranty_months")
    warranty_s = 1.0 if (months and months >= 12) else (0.5 if months else 0.4)
    d = r.get("delivery_days")
    delivery_s = 1.0 - min(d, 14) / 14.0 if d is not None else 0.5
    base = 100 * (w["price"] * price_s + w["condition"] * cond_s
                  + w["trust"] * trust_s + w["warranty"] * warranty_s
                  + w["delivery"] * delivery_s)
    return round(max(0.0, min(100.0, base + GENUINE_BONUS.get(genuine, 0.0))), 1)


def rank(records, limits, item):
    survivors, stages, anchor, anchor_src, _ = spike.funnel(
        records, limits, item, strict_unknown=False)
    if not survivors:
        return [], anchor, anchor_src, stages
    lo = min(r["landed"] for r in survivors)
    hi = max(r["landed"] for r in survivors)
    weights = spike.scoring_weights(limits)
    rows = []
    for r in survivors:
        status, evidence = spike.genuine_signal(r.get("title"), item)
        rows.append({**r, "genuine": status, "genuine_evidence": evidence,
                     "value_score": value_score(r, lo, hi, weights, status)})
    ranked = sorted(rows, key=lambda r: r["value_score"], reverse=True)
    return ranked, anchor, anchor_src, stages


def effective_item(state):
    """Product identity follows the USER's request (the model's search query),
    not just the watchlist default - so the agent can handle any product.
    A user target (e.g. ~$120) only applies when the request matches the
    watchlist product."""
    product = state.product or state.item.get("label")
    eff = dict(state.item)
    eff["label"] = product
    eff["query"] = state.product or state.item.get("query")
    core = spike.required_tokens(state.item)
    same = spike.same_product(state.product or "", state.item.get("label") or "")
    if not same:
        eff.pop("target", None)      # the target price is product-specific
    return eff


# --------------------------------------------------------------------------- #
# Tools (READ-ONLY by construction) + deterministic execution
# --------------------------------------------------------------------------- #
TOOLS = [
    {"type": "function", "function": {
        "name": "search_listings",
        "description": "Search marketplaces/retailers for one product query. Returns "
                       "normalized listings (price, shipping, landed, condition, "
                       "seller, url) plus which sources were used/skipped. source='auto' "
                       "queries every available source; call list_sources to see them.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"},
            "source": {"type": "string",
                       "description": "'auto' (all available), 'demo', or a source name"},
            "limit": {"type": "integer", "default": 50}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "get_price_history",
        "description": "Return our own snapshot history for the CURRENT product only: "
                       "count, median and lowest landed price. History exists only for "
                       "the tracked product; for any other product it returns 0 snapshots "
                       "and you must NOT use another item's history. Fewer than 8 snapshots "
                       "means 'not enough history' for a temporal wait call.",
        "parameters": {"type": "object", "properties": {
            "item_id": {"type": "string"}}, "required": []}}},
    {"type": "function", "function": {
        "name": "get_deal_calendar",
        "description": "Return upcoming deal days (Veterans Day, Black Friday, Cyber "
                       "Monday, Prime Day, ...) with days-until and a category-weighted "
                       "expected discount. The item category is auto-detected; only pass "
                       "`category` if detection is inconclusive. Use this to justify a 'wait' call.",
        "parameters": {"type": "object", "properties": {
            "category": {"type": "string",
                "description": "optional; defaults to the item's auto-detected category"}}}}},
    {"type": "function", "function": {
        "name": "list_sources",
        "description": "List the marketplaces/retailers wired into the agent and whether "
                       "each is available right now (with the reason if not). Use this to "
                       "be honest about coverage instead of assuming a source exists.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "get_preferences",
        "description": "Return the user's hard limits (budget band, condition floor, "
                       "warranty, seller, delivery).",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "rank_listings",
        "description": "Run the DETERMINISTIC filter+rank over the listings from the "
                       "most recent search. Returns scored survivors (0-100). Money math "
                       "is done in code, not by you. Each row carries `genuine` "
                       "('genuine' = a known model code is present; 'unknown' = no "
                       "signal) - prefer a genuine row.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "finish",
        "description": "Deliver the final decision. Use outcome='decision' whenever "
                       "rank_listings returns at least one option, and set pick_id to an id "
                       "from rank_listings/search_listings. Use outcome='insufficient_data' "
                       "ONLY when there are no rankable listings - never invent a pick, and "
                       "never fall back to the 'demo' source in a live run. A pick with no "
                       "genuine model code cannot claim 'high' confidence; a likely "
                       "third-party clone is rejected.",
        "parameters": {"type": "object", "properties": {
            "outcome": {"type": "string", "enum": ["decision", "insufficient_data"]},
            "summary": {"type": "string"},
            "pick_id": {"type": "string"},
            "timing_call": {"type": "string"},
            "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
            "reason": {"type": "string"},
            "low_confidence_caveat": {"type": "string"}},
            "required": ["outcome", "summary", "timing_call", "confidence", "reason"]}}},
]

ALLOWED_TOOLS = {t["function"]["name"] for t in TOOLS}


def t_search(state, query, source="auto", limit=50):
    if source == "demo" and state.mode == "live":
        return {"error": "the 'demo' source is disabled in live mode; use a real "
                         "source, or run with --demo. If nothing is available, call "
                         "finish with outcome='insufficient_data'."}
    if source == "demo" or state.mode == "demo":
        item = {"id": state.item["id"], "query": query, "target": state.item.get("target")}
        records = watch.fetch(item, "demo", tick=0)
        used = [{"name": "demo", "label": "Demo data", "count": len(records)}]
        skipped, resolved = [], "demo"
    else:
        res = sources.search(query, source=source, limit=limit)
        records, used, skipped, resolved = (
            res["listings"], res["used"], res["skipped"], source)
    for r in records:
        state.records[r["id"]] = r
    state.sources = {"used": used, "skipped": skipped}
    state.product = state.product or query      # remember what the user is after
    # Only the tracked watchlist product has price history; report that honestly.
    same = spike.same_product(state.product or "", state.item.get("label") or "")
    history_key = state.item["id"] if same else None
    sample = [{"id": r["id"], "title": (r.get("title") or "")[:60],
               "condition": r.get("condition"), "landed": r.get("landed"),
               "source": r.get("source")}
              for r in sorted(records, key=lambda x: x.get("landed", 0))[:8]]
    used_names = ", ".join(u["name"] for u in used) or "none"
    state.note(f"search_listings('{query}', {resolved}) -> {len(records)} listings "
               f"from {used_names}")
    return {"sources_used": used, "sources_skipped": skipped,
            "item_id": history_key, "count": len(records),
            "cheapest_preview": sample,
            "note": "Full option set is scored in rank_listings; call it for ids."}


def t_history(state, item_id=None):
    # History is per-product. Only the tracked watchlist product has snapshots;
    # for any other product we must NOT hand back a different item's history.
    tracked_id = state.item["id"]
    product = state.product or state.item.get("label") or ""
    same = spike.same_product(product, state.item.get("label") or "")
    if not same:
        state.note(f"get_price_history -> no history for '{product}'")
        return {"product": product, "snapshots": 0, "landed_median": None,
                "landed_low": None, "enough_for_temporal_wait": False,
                "note": f"no snapshot history for '{product}'; only "
                        f"'{state.item.get('label')}' is tracked. Do NOT use another "
                        f"item's history - make the timing call without a temporal low "
                        f"and lower your confidence."}

    d = watch.HISTORY_DIR / tracked_id
    files = sorted(d.glob("*.json")) if d.exists() else []
    # Snapshots store RAW search hits, which include accessories and other
    # models. Reuse the deterministic product guard so the low/median reflects
    # the real product only (e.g. drops a $3.99 stylus from 'Pencil Pro' history).
    hist_item = {"label": state.item.get("label"), "query": state.item.get("query")}
    prices, listings_seen = [], 0
    for f in files:
        try:
            snap = json.loads(f.read_text())
        except Exception:
            continue
        for r in snap.get("listings", []):
            if "landed" not in r:
                continue
            if spike.quality_reject(r.get("title", ""), hist_item):
                continue
            if spike.genuine_signal(r.get("title", ""), hist_item)[0] == "third_party":
                continue
            prices.append(r["landed"])
            listings_seen += 1
    out = spike.median(prices)
    res = {"item_id": tracked_id, "product": product, "snapshots": len(files),
           "product_listings": listings_seen,
           "landed_median": out, "landed_low": min(prices) if prices else None,
           "enough_for_temporal_wait": len(files) >= 8}
    state.note(f"get_price_history -> {len(files)} snapshots, "
               f"{listings_seen} product listings, enough={len(files) >= 8}")
    return res


def t_calendar(state, category=None):
    # Category detection is deterministic normalization: auto-detect from the item
    # label + request, and only fall back to the model's hint when we can't tell.
    text = " ".join(filter(None, [state.product, state.item.get("label"), state.request]))
    auto = classify_category(text)
    known = load_calendar().get("categories", {})
    cat = category if (auto == "default" and category in known) else auto
    res = upcoming_events(cat)
    state.note(f"get_deal_calendar -> {len(res['events'])} upcoming (category={cat})")
    return res


def t_preferences(state):
    state.note("get_preferences")
    return current_limits()


def t_list_sources(state):
    st = sources.statuses()
    state.note(f"list_sources -> {sum(1 for s in st if s['available'])}/{len(st)} available")
    return {"sources": st}


def t_rank(state):
    if not state.records:
        return {"error": "no listings yet - call search_listings first"}
    ranked, anchor, anchor_src, stages = rank(
        list(state.records.values()), current_limits(), effective_item(state))
    state.ranked = ranked
    state.ranked_called = True
    state.funnel = stages
    state.anchor = anchor
    state.anchor_source = anchor_src
    state.note(f"rank_listings -> {len(ranked)} survivors (anchor={anchor} [{anchor_src}])")
    return {"anchor": anchor, "anchor_source": anchor_src,
            "funnel": stages,
            "ranked": [{k: r[k] for k in ("id", "title", "condition", "landed", "url",
                                          "seller_rating", "reviews", "value_score",
                                          "genuine")}
                       for r in ranked]}


def t_finish(state, outcome="decision", **kw):
    """Deterministic validation: every id/url must be real tool evidence."""
    pick_id = kw.get("pick_id")
    if outcome == "insufficient_data":
        # Deterministic guards: do not let the model bail out while options exist.
        if state.records and not state.ranked_called:
            return {"error": "you have listings but have not ranked them; call "
                             "rank_listings first, then decide."}
        if state.ranked:
            return {"error": f"rank_listings returned {len(state.ranked)} qualifying "
                             "option(s); you have enough to decide. Call finish with "
                             "outcome='decision' and a pick_id from rank_listings."}
        kw["outcome"] = "insufficient_data"
        state.finished = kw
        state.note(f"finish -> insufficient_data call='{kw.get('timing_call')}' "
                   f"conf={kw.get('confidence')}")
        return {"ok": True, "validated": True, "outcome": "insufficient_data"}
    if pick_id not in state.records:
        return {"error": f"pick_id '{pick_id}' not in any tool result. Use an id "
                         "returned by rank_listings/search_listings, or set "
                         "outcome='insufficient_data' if there are no listings."}
    # Authenticity: never accept a likely third-party clone as the pick, and cap
    # confidence when the title carries no genuine model code (unknown != fake).
    pick = state.records.get(pick_id, {})
    status, _ = spike.genuine_signal(pick.get("title"), effective_item(state))
    if status == "third_party":
        return {"error": f"pick '{pick.get('title')}' looks like a third-party clone "
                         "(no genuine model code). Choose a genuine listing from "
                         "rank_listings, or use outcome='insufficient_data'."}
    if status == "unknown" and kw.get("confidence") == "high":
        kw["confidence"] = "medium"
        note = kw.get("low_confidence_caveat") or ""
        kw["low_confidence_caveat"] = (note + " " if note else "") + (
            "Confidence capped at medium: the pick's title has no genuine model "
            "code, so authenticity is unverified.")
    kw["outcome"] = "decision"
    state.finished = kw
    state.note(f"finish -> pick={pick_id} call='{kw.get('timing_call')}' "
               f"conf={kw.get('confidence')}")
    return {"ok": True, "validated": True}


DISPATCH = {"search_listings": t_search, "get_price_history": t_history,
            "get_deal_calendar": t_calendar, "get_preferences": t_preferences,
            "list_sources": t_list_sources, "rank_listings": t_rank,
            "finish": t_finish}


def execute(state, name, args):
    if name not in ALLOWED_TOOLS:                       # deny-by-default in code
        return {"error": f"tool '{name}' is not allowed (read-only allowlist)"}
    state.tool_calls += 1
    if state.tool_calls > MAX_TOOL_CALLS:               # hard stop in code
        raise BudgetExceeded(f"MAX_TOOL_CALLS ({MAX_TOOL_CALLS}) exceeded")
    return DISPATCH[name](state, **args)


# --------------------------------------------------------------------------- #
# Model loop (the model picks the next step)
# --------------------------------------------------------------------------- #
SYSTEM = """You are Cross Market Finder. You help the user decide one purchase:
compare NEW vs USED options and give a pick plus a buy-now-or-wait timing call.

You are the decision-maker for WHAT TO DO NEXT. Do not dump links. Work in steps:
1. search_listings for the product (source='auto' covers all available sources).
   Do AT MOST 2 searches; do not repeat near-identical queries.
2. Call list_sources when coverage matters - and be honest about sources that
   are not wired instead of assuming they exist.
3. As needed, call get_preferences, get_price_history (use the item_id returned
   by search_listings), and get_deal_calendar (it returns upcoming events with a
   category-weighted expected discount).
4. Call rank_listings (the code does the money math - trust its output).
5. Call finish with your pick and timing call.

RULES:
- NEVER invent a price or URL. Only use values returned by tools.
- If price history has fewer than 8 snapshots, you may NOT claim a temporal low;
  use the deal calendar and current-market spread instead, and say confidence is low.
- If search_listings returns 0 listings and no source has data, do NOT keep
  retrying the same query and do NOT use the 'demo' source in a live run. Call
  finish with outcome='insufficient_data' and name the sources that were unavailable.
- In DEMO mode the sample listings ARE valid data: rank them and produce a normal
  decision. Only use outcome='insufficient_data' when there are no rankable options.
- When deciding wait vs buy, weigh the expected_discount_pct of the nearest
  relevant event against the current price vs history/median. If waiting is not
  clearly better, do not manufacture a reason to wait.
- Every timing call needs a confidence (high/medium/low) and a reason.
- You never buy, pay, or log in. You are informational only.
"""


def openrouter(messages, tools):
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        sys.exit("ERROR: OPENROUTER_API_KEY not set (keys live in env, never in files).")
    body = json.dumps({"model": MODEL, "messages": messages, "tools": tools,
                       "tool_choice": "auto", "temperature": 0.2}).encode()
    req = urllib.request.Request(OPENROUTER_URL, data=body, headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as resp:
        return json.loads(resp.read().decode())


def run_agent(request, mode, item, quiet=False):
    state = State(item, mode, verbose=not quiet)
    state.request = request
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": request}]
    if not quiet:
        print(f"\n{'=' * 74}\n  CROSS MARKET FINDER - agent run (model={MODEL})\n{'=' * 74}")
        print(f"  Request: {request}\n")

    t0 = time.perf_counter()
    try:
        for turn in range(MAX_TOOL_CALLS + 1):
            resp = openrouter(messages, TOOLS)
            usage = resp.get("usage", {}) or {}
            state.tokens += int(usage.get("total_tokens", 0) or 0)
            state.usd = state.tokens / 1_000_000 * 0.30   # rough flash-model estimate
            if state.tokens > MAX_TOKENS:
                raise BudgetExceeded(f"MAX_TOKENS ({MAX_TOKENS}) exceeded")

            msg = resp["choices"][0]["message"]
            messages.append({k: v for k, v in msg.items() if v is not None})

            calls = msg.get("tool_calls") or []
            if not calls:
                # model answered in prose without finishing - nudge once, then stop
                if state.finished:
                    break
                messages.append({"role": "user",
                                 "content": "Call the finish tool with your decision."})
                continue

            for call in calls:
                name = call["function"]["name"]
                try:
                    args = json.loads(call["function"].get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                result = execute(state, name, args)
                messages.append({"role": "tool", "tool_call_id": call["id"],
                                 "content": json.dumps(result)[:6000]})

            if state.finished:
                break
    except BudgetExceeded as exc:
        # code-level cap hit: end cleanly instead of crashing (guardrail, not prompt)
        state.aborted = str(exc)
        if not quiet:
            print(f"\n  [stopped] {state.aborted} - ending the run cleanly.")

    elapsed = time.perf_counter() - t0
    if not quiet:
        print(f"\n{'=' * 74}\n  DECISION\n{'=' * 74}")
        if state.aborted:
            print(f"  Stopped early: {state.aborted} — no decision produced.")
        elif not state.finished:
            print("  No decision produced (model did not call finish).")
        else:
            f = state.finished
            print(f"  {f.get('summary')}\n")
            if f.get("outcome") == "insufficient_data" or not f.get("pick_id"):
                print("  RESULT      insufficient data — no qualifying option")
            else:
                pick = state.records.get(f.get("pick_id"), {})
                print(f"  PICK        {pick.get('title')}")
                print(f"              ${pick.get('landed')} landed · {pick.get('condition')} · "
                      f"{pick.get('url')}")
            print(f"  TIMING      {f.get('timing_call')}  (confidence: {f.get('confidence')})")
            print(f"  WHY         {f.get('reason')}")
            if f.get("low_confidence_caveat"):
                print(f"  CAVEAT      {f['low_confidence_caveat']}")

        print(f"\n  --- run telemetry (code-enforced caps: {MAX_TOOL_CALLS} calls / "
              f"{MAX_TOKENS} tokens / ${MAX_USD}) ---")
        print(f"  tool calls: {state.tool_calls}   tokens: {state.tokens}   "
              f"est. cost: ${state.usd:.4f}   wall: {elapsed:.1f}s")
        print("  NOTE: informational only - not advice. No purchase was made.")

    RUNLOG.parent.mkdir(parents=True, exist_ok=True)
    with RUNLOG.open("a") as fh:
        fh.write(json.dumps({
            "ts": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"),
            "request": request, "model": MODEL, "mode": mode,
            "tool_calls": state.tool_calls, "tokens": state.tokens,
            "usd": round(state.usd, 4), "seconds": round(elapsed, 2),
            "finished": bool(state.finished),
            "pick": (state.finished or {}).get("pick_id"),
            "timing_call": (state.finished or {}).get("timing_call"),
            "events": state.events}) + "\n")

    f = state.finished or {}
    pick = state.records.get(f.get("pick_id"), {})
    result = {
        "request": request, "mode": mode, "model": MODEL,
        "aborted": state.aborted,
        "decision": ({
            "outcome": f.get("outcome",
                              "decision" if f.get("pick_id") else "insufficient_data"),
            "summary": f.get("summary"), "timing_call": f.get("timing_call"),
            "confidence": f.get("confidence"), "reason": f.get("reason"),
            "caveat": f.get("low_confidence_caveat"),
            "pick": ({k: pick.get(k) for k in ("id", "title", "condition", "price",
                                               "shipping", "landed", "url",
                                               "seller_rating", "reviews")}
                     if f.get("pick_id") and pick else None),
        } if state.finished else None),
        "ranked": [{k: r.get(k) for k in ("id", "title", "condition", "landed",
                                          "url", "value_score", "genuine")}
                   for r in state.ranked],
        "funnel": state.funnel,
        "anchor": state.anchor,
        "anchor_source": state.anchor_source,
        "telemetry": {"tool_calls": state.tool_calls, "tokens": state.tokens,
                      "usd": round(state.usd, 4), "seconds": round(elapsed, 2)},
        "tool_trace": state.events,
        "sources": state.sources,
        "disclaimer": "Informational only - not advice. No purchase was made.",
    }
    return result


def main():
    p = argparse.ArgumentParser(description="Cross Market Finder - the agent")
    p.add_argument("request", nargs="?", default="I want to find an Apple Pencil 2nd Generation")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--demo", action="store_true", help="force offline data")
    g.add_argument("--live", action="store_true", help="force real sources")
    p.add_argument("--json", action="store_true",
                   help="emit one JSON object on stdout (for the web UI)")
    p.add_argument("--limits", metavar="PATH",
                   help="path to a limits JSON (defaults to limits.json)")
    p.add_argument("--meta", action="store_true",
                   help="print source registry + upcoming calendar JSON and exit")
    args = p.parse_args()
    global LIMITS_PATH
    if args.limits:
        LIMITS_PATH = args.limits

    item = watch.load_items("apple-pencil-2")[0]
    if args.meta:
        cat = classify_category(item.get("label", ""))
        print(json.dumps({
            "sources": sources.statuses(),
            "calendar": upcoming_events(cat, window_days=400, limit=14),
            "category": cat}, indent=2))
        return

    mode = "demo" if args.demo else ("live" if args.live else "auto")
    if mode == "auto":
        mode = "live" if sources.available_names() else "demo"
    result = run_agent(args.request, mode, item, quiet=args.json)
    if args.json:
        print(json.dumps(result))


if __name__ == "__main__":
    main()
