#!/usr/bin/env python3
"""
spike.py - PART 3: eBay Browse API spike with the REAL limits ON.

The grader's Part 3 ask:
    "Run the eBay Browse API spike on the Apple Pencil 2nd Generation three
     times with your real limits on, and count the used listings that survive.
     Time one search by hand for your baseline."

This tool does exactly that and nothing else:
    * runs the watchlist query N times (default 3) against eBay Browse API
    * applies the PLAN.md section 5 hard limits (limits.json) as a FUNNEL, so
      we can see how many NEW and USED listings survive EACH rule
    * times every search, so agent search time can sit next to a hand baseline
    * writes an evidence report to data/spike/<timestamp>.json + prints a table

Why a funnel: the feedback asked "how many used listings survive the 12-month
warranty rule?" - we cannot answer that from a single yes/no. We must count the
drop at each stage, and report the strict vs lenient policy for fields eBay
does not return (warranty, delivery).

Guardrails (unchanged): prices/links come only from the API; a failed fetch is
reported, never faked; every run is logged.

Usage:
    python3 spike.py --demo --runs 3                 # offline self-test (works now)
    export EBAY_CLIENT_ID=...; export EBAY_CLIENT_SECRET=...
    python3 spike.py --live --runs 3                 # the real Part 3 spike
    python3 spike.py --live --runs 3 --baseline-seconds 480   # hand baseline
    python3 spike.py --live --runs 3 --strict-unknown         # drop unknown warranty/delivery
"""

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import watch  # reuse the proven fetch/normalize code (single source of truth)

ROOT = Path(__file__).resolve().parent
LIMITS_FILE = ROOT / "limits.json"
SPIKE_DIR = ROOT / "data" / "spike"

# Score weights: how the 0-100 value score trades off. scoring_weights()
# normalizes whatever it is given, so percentages (45) or fractions (0.45)
# both work; the default split is the original 45/20/15/12/8.
DEFAULT_WEIGHTS = {
    "price": 0.45, "condition": 0.20, "trust": 0.15,
    "warranty": 0.12, "delivery": 0.08,
}

DEFAULT_LIMITS = {
    "budget": {"mode": "percent_range", "reference": "new_retail_median",
               "band_pct": 50, "allow_user_target_override": True},
    "condition": {"ladder": watch.CONDITION_LADDER, "floor": watch.CONDITION_FLOOR},
    "warranty": {"require": True, "min_months": 12},
    "seller": {"min_rating": 4.5, "min_reviews": 50},
    "delivery": {"max_days": 7},
    "scoring": {"weights": dict(DEFAULT_WEIGHTS)},
}


def load_limits(path=None):
    p = Path(path) if path else LIMITS_FILE
    if p.exists():
        return json.loads(p.read_text())
    return DEFAULT_LIMITS


def scoring_weights(limits):
    """Normalized value-score weights (fractions summing to 1).

    Reads limits['scoring']['weights'] and accepts values as percentages
    (45, 20, ...) or fractions (0.45, ...) - either way it normalizes, so the
    score always lands in 0-100. Missing/invalid values fall back to
    DEFAULT_WEIGHTS; a missing scoring block keeps the original split.
    """
    raw = ((limits or {}).get("scoring") or {}).get("weights") or {}
    vals = {}
    for key, default in DEFAULT_WEIGHTS.items():
        try:
            value = float(raw.get(key, default))
        except (TypeError, ValueError):
            value = default
        vals[key] = value if value > 0 else 0.0
    total = sum(vals.values())
    if total <= 0:
        return dict(DEFAULT_WEIGHTS)
    return {k: v / total for k, v in vals.items()}


def is_used(r):
    return r.get("condition") != "new"


def median(nums):
    nums = sorted(nums)
    if not nums:
        return None
    n = len(nums)
    m = n // 2
    return nums[m] if n % 2 else round((nums[m - 1] + nums[m]) / 2, 2)


def anchor_price(records, limits, item):
    """Budget anchor = median landed of NEW listings, unless user set a target."""
    target = item.get("target")
    if target and limits["budget"].get("allow_user_target_override"):
        return float(target), "user_target"
    new = [r["landed"] for r in records if r.get("condition") == "new"]
    return median(new), "new_retail_median"


def in_band(landed, anchor, band_pct):
    if anchor is None:
        return True, "no_anchor"
    lo, hi = anchor * (1 - band_pct / 100.0), anchor * (1 + band_pct / 100.0)
    return (lo <= landed <= hi), f"${lo:.2f}-${hi:.2f}"


# --------------------------------------------------------------------------- #
# Listing quality / product relevance - a deterministic guardrail.
#
# Why: a price filter alone will happily rank a *case*, an "EMPTY BOX", a
# damaged "...READ" unit, or the WRONG GENERATION of the product. This stage
# drops those BEFORE any money math, so the model can only ever pick the real
# product. It is code, not a prompt.
# --------------------------------------------------------------------------- #
_QUALITY_DENY = [
    "empty", "empty box", "box only", "for parts", "for-parts", "broken", "crack",
    "cracked", "damaged", "as-is", "as is", "not working", "does not work",
    "faulty", "no power", "repair", "salvage", "case",
    "cover", "tips", "adapter", "sleeve", "stand", "holder",
    "screen protector", "skin", "read",
]
# Model qualifiers that distinguish variants of the same product base.
_MODEL_WORDS = {"pro", "air", "max", "mini", "plus", "se", "ultra", "lite",
                "touch", "nano", "classic"}
_QUALITY_STOPWORDS = {
    "apple", "the", "and", "for", "with", "new", "used", "refurbished",
    "open", "box", "generation", "bundle", "oem", "genuine", "original",
}
# Form words: they describe WHAT KIND of thing (a screen, a replacement, a part)
# rather than WHICH product it is. They narrow a search but must not be required
# in every title, or a "screen replacement" request would reject the very
# listings it wants ("LCD Display Digitizer Assembly"). Tokenize these out of the
# *required* set; they still help via the generic-word fallback below.
_GENERIC_WORDS = {
    "screen", "lcd", "led", "oled", "amoled", "display", "digitizer",
    "touch", "panel", "glass", "replacement", "replace", "assembly", "part",
    "parts", "unit", "module", "kit", "compatible", "fits", "fit", "inch",
    "inches", "series",
}


def required_tokens(item):
    """Distinguishing product words a listing title must contain,
    e.g. 'Apple Pencil Pro (2024)' -> ['pencil', 'pro'].
    Form words ('screen', 'replacement', 'lcd', ...) are not required, so a
    'screen replacement' request still matches 'iPhone 6s LCD Digitizer'."""
    text = " ".join(filter(None, [item.get("label"), item.get("query")])).lower()
    toks = list(dict.fromkeys(re.findall(r"[a-z]{3,}", text)))
    keep = [t for t in toks
            if t not in _QUALITY_STOPWORDS and t not in _GENERIC_WORDS]
    # A request that is *only* form words (e.g. "screen replacement") would
    # require nothing; fall back to its non-stopword tokens.
    return keep or [t for t in toks if t not in _QUALITY_STOPWORDS]


def head_noun(text):
    """The base noun of a product string, e.g. 'Apple Pencil Pro' -> 'pencil'."""
    toks = [t for t in re.findall(r"[a-z]{3,}", (text or "").lower())
            if t not in _QUALITY_STOPWORDS]
    for t in toks:
        if t not in _MODEL_WORDS:
            return t
    return None


def model_marks(text):
    """Model qualifiers in a string: 'Apple Pencil Pro' -> {'pro'},
    'Apple Pencil 2nd gen' -> {'gen2'}. Used to tell variants apart."""
    t = (text or "").lower()
    out = set()
    for w in _MODEL_WORDS:
        if re.search(r"\b" + w + r"\b", t):
            out.add(w)
    for n in re.findall(r"\b(\d+)(?:st|nd|rd|th)\b", t):
        out.add("gen" + n)
    for n in re.findall(r"\bgen(?:eration)?\s*(\d+)\b", t):
        out.add("gen" + n)
    for n in re.findall(r"(?<![A-Za-z0-9.])([1-9])(?![A-Za-z0-9.])", t):
        out.add("gen" + n)
    return out


_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")


def version_tokens(text):
    """Model version numbers in a string: 'iPhone 6s' -> {'6s'}, 'iPhone 11'
    -> {'11'}, 'Apple Pencil 2nd gen' -> {'2'}. Years are ignored so
    'Apple Pencil Pro (2024)' is not version-locked. Used to tell 'iPhone 6s'
    apart from 'iPhone 6' / 'iPhone 7' and 'Pencil 2' from 'Pencil 1'.

    Ordinals and 'gen N' are normalized to the bare number so a request for
    'Pencil 2' matches the way marketplaces actually title it ('2nd Generation',
    '2nd Gen', 'Gen 2') instead of rejecting every real listing."""
    t = _YEAR_RE.sub(" ", (text or "").lower())
    t = re.sub(r"\b(\d+)(?:st|nd|rd|th)\b", r"\1", t)          # 2nd   -> 2
    t = re.sub(r"\bgen(?:eration)?\s*(\d+)\b", r"\1", t)      # gen 2 -> 2
    return set(re.findall(r"(?<![a-z0-9])(\d{1,2}[a-z]?)(?![a-z0-9])", t))


def _segment_after(text, noun, n=3):
    """The few words right after the base noun (skips compatibility text like
    '... for iPad Pro/Air')."""
    if not noun:
        return text or ""
    m = re.search(r"\b" + re.escape(noun) + r"\b(.*)", text or "")
    return " ".join(m.group(1).split()[:n]) if m else ""


def same_product(a, b):
    """True when two product strings name the SAME model (base noun + marks).
    'Apple Pencil Pro' != 'Apple Pencil 2'; 'Apple Pencil Pro' == 'Apple Pencil Pro (2024)'."""
    ha, hb = head_noun(a), head_noun(b)
    if not ha or ha != hb:
        return False
    return model_marks(a) == model_marks(b)


def quality_reject(title, item):
    """Return a reason if the listing is not the actual product, else None."""
    t = (title or "").lower()
    qtext = " ".join(filter(None, [item.get("label"), item.get("query")])).lower()
    # Deny words kill accessories/parts-out/damaged units -- but only when the
    # shopper did NOT ask for that word ("screen replacement" is fine; a
    # "replacement for X" accessory is caught by its own deny word).
    for bad in _QUALITY_DENY:
        if (re.search(r"\b" + re.escape(bad) + r"\b", t)
                and not re.search(r"\b" + re.escape(bad) + r"\b", qtext)):
            return f"non-product or damaged ('{bad}')"
    missing = [tok for tok in required_tokens(item)
               if not re.search(r"\b" + re.escape(tok) + r"\b", t)]
    if missing:
        return "wrong product (missing: %s)" % ", ".join(missing)
    # Version guard: the requested model number must appear ('6s' != '6').
    qver = version_tokens(qtext)
    if qver:
        miss = qver - version_tokens(t)
        if miss:
            return "different model (missing version: %s)" % ", ".join(sorted(miss))
    # Model guard: compare the qualifiers right after the base noun against the
    # target's. Catches 'Apple Pencil Pro' for a 'Pencil 2' request (and back),
    # and 'iPhone 6s Plus' parts for a plain 'iPhone 6s' request.
    product = " ".join(filter(None, [item.get("label"), item.get("query")]))
    pmarks = model_marks(product)
    tmarks = model_marks(_segment_after(t, head_noun(product)))
    extra = tmarks - pmarks
    if extra:
        return "different model (%s)" % ", ".join(sorted(extra))
    absent = pmarks - tmarks
    if absent:
        return "missing model qualifier (%s)" % ", ".join(sorted(absent))
    return None


# --------------------------------------------------------------------------- #
# Authenticity signal - a title-only heuristic (cannot *prove* authenticity).
# Classifies a listing as genuine / third_party / unknown so the agent can drop
# obvious clones, flag the rest, and never silently trust a counterfeit.
# --------------------------------------------------------------------------- #
_THIRD_PARTY_RE = re.compile(r"^\s*(for|compatible\s+with|replacement\s+for)\b")


def genuine_signal(title, item):
    """Return (status, evidence):

      "genuine"     a known genuine model/part code is present (`item['genuine_ids']`)
      "third_party" third-party phrasing and no genuine code -> almost certainly a clone
      "unknown"     no signal either way (never guessed)

    Title-only, so this is a SIGNAL, not proof: genuine listings may omit the code
    (=> "unknown", which is kept). High precision on the third-party side.
    """
    flat = re.sub(r"[^A-Z0-9]", "", (title or "").upper())
    for code in (item.get("genuine_ids") or []):
        needle = re.sub(r"[^A-Z0-9]", "", str(code).upper())
        if needle and needle in flat:
            return "genuine", f"model {code}"
    t = (title or "").lower()
    if _THIRD_PARTY_RE.match(t) or "fast charging" in t or "2x fast" in t:
        return "third_party", "third-party phrasing, no genuine model code"
    return "unknown", ""


def funnel(records, limits, item, strict_unknown):
    """Apply limits stage by stage; return survivors + a per-stage count log.

    `strict_unknown` controls fields eBay omits (warranty, delivery):
      strict  = unknown fails the rule (the literal reading of PLAN.md section 5)
      lenient = unknown passes but is flagged as a risk (recommended, see memo)
    """
    ladder = limits["condition"]["ladder"]
    floor = limits["condition"]["floor"]
    seller = limits["seller"]
    deliv = limits["delivery"]
    war = limits["warranty"]

    anchor, anchor_src = anchor_price(records, limits, item)
    band = limits["budget"]["band_pct"]

    stages = []

    def tally(name, kept, dropped):
        stages.append({
            "stage": name,
            "kept": len(kept),
            "kept_new": sum(1 for r in kept if not is_used(r)),
            "kept_used": sum(1 for r in kept if is_used(r)),
            "dropped": dropped,
        })

    # 0. product relevance / listing quality (deterministic guard)
    s = [r for r in records if not quality_reject(r.get("title"), item)]
    tally("product_relevance", s, len(records) - len(s))

    # 0b. authenticity: drop obvious third-party clones (high precision). Genuine
    #     listings that merely omit the model code stay as "unknown" - kept.
    n_before = len(s)
    s = [r for r in s if genuine_signal(r.get("title"), item)[0] != "third_party"]
    tally("genuine_model", s, n_before - len(s))

    # 1. condition floor
    def cond_ok(r):
        c = r.get("condition")
        return c in ladder and ladder.index(c) <= ladder.index(floor)

    n_before = len(s)
    s = [r for r in s if cond_ok(r)]
    tally("condition_floor", s, n_before - len(s))

    # 2. seller rating
    nxt = [r for r in s if (r.get("seller_rating") or 0) >= seller["min_rating"]]
    tally("seller_rating>=%.1f" % seller["min_rating"], nxt, len(s) - len(nxt))
    s = nxt

    # 3. review volume
    nxt = [r for r in s if (r.get("reviews") or 0) >= seller["min_reviews"]]
    tally("reviews>=%d" % seller["min_reviews"], nxt, len(s) - len(nxt))
    s = nxt

    # 4. budget band (% around anchor)
    kept, drop = [], 0
    for r in s:
        ok, _ = in_band(r["landed"], anchor, band)
        if ok:
            kept.append(r)
        else:
            drop += 1
    tally("budget_band(+-%d%%)" % band, kept, drop)
    s = kept

    # 5. delivery (eBay Browse often omits delivery_days -> unknown)
    kept, unknown = [], 0
    for r in s:
        d = r.get("delivery_days")
        if d is None:
            unknown += 1
            if not strict_unknown:
                kept.append(r)
        elif d <= deliv["max_days"]:
            kept.append(r)
    tally("delivery<=%dd(%s unknown)" % (deliv["max_days"],
          "drop" if strict_unknown else "allow"), kept, len(s) - len(kept))
    s = kept

    # 6. warranty (eBay Browse often omits warranty -> unknown)
    kept, unknown = [], 0
    for r in s:
        w = r.get("warranty_months")
        if w is None:
            unknown += 1
            if not strict_unknown:
                kept.append(r)
        elif w >= war["min_months"]:
            kept.append(r)
    tally("warranty>=%dmo(%s unknown)" % (war["min_months"],
          "drop" if strict_unknown else "allow"), kept, len(s) - len(kept))
    s = kept

    return s, stages, anchor, anchor_src, {"unknown_warranty_this_run": unknown}


def run_spike(mode, runs, tick, strict_unknown, only_item=None):
    limits = load_limits()
    items = watch.load_items(only_item)
    report = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"),
        "mode": mode,
        "runs": runs,
        "strict_unknown": strict_unknown,
        "limits": limits,
        "items": {},
    }

    for item in items:
        iid = item["id"]
        print(f"\n{'=' * 74}")
        print(f"  SPIKE: {item.get('label', iid)}  [{iid}]   mode={mode}")
        print(f"{'=' * 74}")
        item_report = {"query": item["query"], "runs": []}

        for i in range(1, runs + 1):
            t0 = time.perf_counter()
            records = watch.fetch(item, mode, tick)
            elapsed = time.perf_counter() - t0
            n_raw = len(records)
            n_used_raw = sum(1 for r in records if is_used(r))

            survivors, stages, anchor, anchor_src, extra = funnel(
                records, limits, item, strict_unknown)

            print(f"\n  RUN {i}/{runs}  ({elapsed:.2f}s)  raw={n_raw} "
                  f"(new={n_raw - n_used_raw}, used={n_used_raw})  "
                  f"anchor={anchor} [{anchor_src}]")
            print(f"  {'STAGE':<34}{'KEPT':>5}{'NEW':>5}{'USED':>6}{'DROPPED':>9}")
            print("  " + "-" * 58)
            for st in stages:
                print(f"  {st['stage']:<34}{st['kept']:>5}{st['kept_new']:>5}"
                      f"{st['kept_used']:>6}{st['dropped']:>9}")
            print(f"  {'=> SURVIVORS':<34}{len(survivors):>5}"
                  f"{sum(1 for r in survivors if not is_used(r)):>5}"
                  f"{sum(1 for r in survivors if is_used(r)):>6}")

            item_report["runs"].append({
                "run": i,
                "seconds": round(elapsed, 3),
                "raw_total": n_raw,
                "raw_new": n_raw - n_used_raw,
                "raw_used": n_used_raw,
                "anchor": anchor,
                "anchor_source": anchor_src,
                "stages": stages,
                "survivors_total": len(survivors),
                "survivors_new": sum(1 for r in survivors if not is_used(r)),
                "survivors_used": sum(1 for r in survivors if is_used(r)),
                "survivor_ids": [r.get("id") for r in survivors],
            })

        # summary across runs
        rr = item_report["runs"]
        report["items"][iid] = {
            "label": item.get("label", iid),
            "query": item["query"],
            "runs": rr,
            "summary": {
                "avg_seconds": round(sum(x["seconds"] for x in rr) / len(rr), 3),
                "avg_raw_used": round(sum(x["raw_used"] for x in rr) / len(rr), 1),
                "used_survivors_per_run": [x["survivors_used"] for x in rr],
                "new_survivors_per_run": [x["survivors_new"] for x in rr],
                "used_survival_rate": (
                    round(sum(x["survivors_used"] for x in rr)
                          / max(1, sum(x["raw_used"] for x in rr)), 3)),
            },
        }

    return report


def main():
    p = argparse.ArgumentParser(description="Part 3 - eBay spike with real limits on")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--demo", action="store_true", help="offline sample data")
    g.add_argument("--live", action="store_true", help="real eBay Browse API")
    p.add_argument("--runs", type=int, default=3, help="number of runs (default 3)")
    p.add_argument("--tick", type=int, default=0, help="demo only: simulate time")
    p.add_argument("--item", help="watchlist item id (default: all)")
    p.add_argument("--strict-unknown", action="store_true",
                   help="treat unknown warranty/delivery as failures (literal PLAN rule)")
    p.add_argument("--baseline-seconds", type=float, default=None,
                   help="your hand-timed search, in seconds, for comparison")
    args = p.parse_args()

    if args.demo:
        mode = "demo"
    elif args.live:
        mode = "live"
    else:
        import os
        mode = "live" if os.environ.get("EBAY_CLIENT_ID") else "demo"
        print(f"(no mode given; defaulting to --{mode})")

    report = run_spike(mode, args.runs, args.tick, args.strict_unknown, args.item)

    agent_avg = min(
        (x["summary"]["avg_seconds"] for x in report["items"].values()), default=0)
    print(f"\n{'=' * 74}")
    print("  BASELINE COMPARISON")
    print(f"{'=' * 74}")
    print(f"  Agent search (avg/run):   {agent_avg:.2f}s")
    if args.baseline_seconds:
        report["baseline_seconds"] = args.baseline_seconds
        print(f"  Hand search (your time):  {args.baseline_seconds:.0f}s")
        print(f"  Speed-up:                 {args.baseline_seconds / max(agent_avg, 1e-9):.0f}x")
    else:
        print("  Hand search (your time):  NOT SET — time one search and rerun with")
        print("                            --baseline-seconds <seconds>")
        print("    Stopwatch: inspect eBay for 'Apple Pencil Pro', open the best new")
        print("    and best used listings, note condition/warranty/seller, decide. Time it.")

    SPIKE_DIR.mkdir(parents=True, exist_ok=True)
    out = SPIKE_DIR / f"{report['generated_at']}.json"
    out.write_text(json.dumps(report, indent=2))
    print(f"\n  Evidence report: {out}")


if __name__ == "__main__":
    main()
