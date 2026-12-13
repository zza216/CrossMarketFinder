#!/usr/bin/env python3
"""
watchdog.py - scheduled runs of the Cross Market Finder agent.

The watchdog is a **server-side** scheduler: while the dashboard server (ui.py)
is running, it fires the real agent (find.py) for each armed job at its next due
time, records the decision, and (optionally) posts a macOS notification when a
run turns up a new recommendation.

Because it lives in the server process - not the browser - closing the web UI
does NOT stop it. It stops only when the server stops.

Guardrails (same as the rest of the project):
  * read-only agent; never buys, pays, logs in, sends or deletes anything
  * stdlib only
  * a daily USD guard pauses the schedule so a recurring job cannot run away
  * a failed run is recorded honestly; nothing is fabricated

Usage:
    python3 watchdog.py --self-test     # pure logic checks, no network, no keys
    python3 watchdog.py --status        # print the store as JSON
    python3 watchdog.py --once          # run every due job once, then exit
    python3 watchdog.py --run <id>      # run one job now
"""

import argparse
import json
import subprocess
import sys
import threading
import time
from datetime import datetime, date, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FIND_PY = ROOT / "find.py"
STORE = ROOT / "watchdog.json"
LOG = ROOT / "data" / "watchdog.log"

MAX_WATCHDOGS = 5
DEFAULT_MAX_USD_PER_DAY = 0.15
POLL_SECONDS = 20
AGENT_TIMEOUT = 180

_LOCK = threading.RLock()      # guards the store file
_RUN_LOCK = threading.Lock()   # only one agent subprocess at a time


# --------------------------------------------------------------------------- #
# store
# --------------------------------------------------------------------------- #
def _now():
    return time.time()


def _iso_now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _default_store():
    return {
        "version": 1,
        "max_watchdogs": MAX_WATCHDOGS,
        "budget": {"max_usd_per_day": DEFAULT_MAX_USD_PER_DAY,
                   "spent_usd": 0.0, "spent_date": date.today().isoformat()},
        "jobs": [],
    }


def load_store():
    if not STORE.exists():
        return _default_store()
    try:
        data = json.loads(STORE.read_text())
    except (OSError, json.JSONDecodeError):
        return _default_store()
    base = _default_store()
    base.update({k: data.get(k, base[k]) for k in ("version", "max_watchdogs", "budget", "jobs")})
    if not isinstance(base["jobs"], list):
        base["jobs"] = []
    return base


def save_store(store):
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(store, indent=2) + "\n")
    tmp.replace(STORE)


def _log(entry):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    entry = {"ts": _iso_now(), **entry}
    with LOG.open("a") as fh:
        fh.write(json.dumps(entry) + "\n")


# --------------------------------------------------------------------------- #
# scheduling math
# --------------------------------------------------------------------------- #
def _parse_hhmm(s):
    try:
        hh, mm = str(s).split(":")
        return max(0, min(23, int(hh))), max(0, min(59, int(mm)))
    except (ValueError, AttributeError):
        return 9, 0


def compute_next_run(job, now=None):
    """Next due time (epoch seconds) for a job, or None if it will not recur."""
    now = _now() if now is None else now
    kind = job.get("kind", "daily")
    if kind == "daily":
        hh, mm = _parse_hhmm(job.get("time", "09:00"))
        dt = datetime.fromtimestamp(now).replace(hour=hh, minute=mm, second=0, microsecond=0)
        ts = dt.timestamp()
        if ts <= now:
            ts += 86400
        return ts
    if kind == "every":
        hours = max(1, int(job.get("hours") or 6))
        return now + hours * 3600
    if kind == "once":
        at = job.get("at")
        return float(at) if at else None
    return None


def reset_budget_if_new_day(store):
    b = store.setdefault("budget", {})
    today = date.today().isoformat()
    if b.get("spent_date") != today:
        b["spent_date"] = today
        b["spent_usd"] = 0.0
    b.setdefault("max_usd_per_day", DEFAULT_MAX_USD_PER_DAY)
    b.setdefault("spent_usd", 0.0)
    return b


# --------------------------------------------------------------------------- #
# running the agent
# --------------------------------------------------------------------------- #
def run_agent_subprocess(request, mode):
    """Run find.py once and return its JSON object (or an honest error)."""
    if not FIND_PY.exists():
        return {"error": f"agent not found at {FIND_PY}"}
    cmd = [sys.executable, str(FIND_PY), request, "--json",
           "--demo" if mode == "demo" else "--live"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=AGENT_TIMEOUT, cwd=str(ROOT))
    except subprocess.TimeoutExpired:
        return {"error": f"agent timed out after {AGENT_TIMEOUT}s"}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"could not launch agent: {exc}"}
    for line in reversed((proc.stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    return {"error": (proc.stderr or proc.stdout or "agent produced no output").strip()[-1500:]}


def notify_macos(title, message):
    """Best-effort desktop notification (macOS only). Never raises."""
    if sys.platform != "darwin":
        return False

    def q(s):
        return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'

    script = f'display notification {q(message)} with title {q(title)} sound name "Glass"'
    try:
        subprocess.run(["osascript", "-e", script], capture_output=True, timeout=10)
        return True
    except Exception:  # noqa: BLE001
        return False


def _apply_result(job, result):
    """Fold a run result into the job's `last` summary (never fabricates)."""
    result = result or {}
    dec = result.get("decision") or {}
    pick = dec.get("pick") or {}
    landed = pick.get("landed")
    prev = (job.get("last") or {}).get("price")
    delta = None
    if landed is not None and prev is not None:
        delta = round(float(landed) - float(prev), 2)
    new_rec = bool(dec) and landed is not None and (prev is None or float(landed) < float(prev))
    job["last"] = {
        "ts": _iso_now(),
        "price": landed,
        "cond": pick.get("condition"),
        "title": pick.get("title"),
        "timing": dec.get("timing_call"),
        "confidence": dec.get("confidence"),
        "delta": delta,
        "newRec": new_rec,
        "usd": (result.get("telemetry") or {}).get("usd"),
        "error": result.get("error"),
    }
    return job["last"]


def run_job(job, store, notify=True):
    """Run one job now (budget-guarded), update the store in memory."""
    reset_budget_if_new_day(store)
    b = store["budget"]
    if b["spent_usd"] >= b["max_usd_per_day"]:
        job["last_error"] = "daily budget reached; run skipped"
        _log({"event": "budget_skip", "job": job.get("id"), "request": job.get("request")})
        return job
    with _RUN_LOCK:
        result = run_agent_subprocess(job.get("request", ""), job.get("mode", "live"))
    last = _apply_result(job, result)
    usd = float((result.get("telemetry") or {}).get("usd") or 0)
    b["spent_usd"] = round(b["spent_usd"] + usd, 4)
    job["next_run"] = compute_next_run(job)
    if job.get("kind") == "once":
        job["enabled"] = False
    _log({"event": "run", "job": job.get("id"), "request": job.get("request"),
          "mode": job.get("mode"), "price": last.get("price"), "cond": last.get("cond"),
          "timing": last.get("timing"), "confidence": last.get("confidence"),
          "delta": last.get("delta"), "newRec": last.get("newRec"),
          "usd": usd, "error": last.get("error")})
    if notify and last.get("newRec") and job.get("notify_mac"):
        price = last.get("price")
        notify_macos("Cross Market Finder",
                     f"{job.get('request')} — new recommendation at "
                     f"${price:.2f}" if price is not None else f"{job.get('request')} — new recommendation")
    return job


# --------------------------------------------------------------------------- #
# public API used by the server
# --------------------------------------------------------------------------- #
def get_status():
    """Everything the UI needs, with a computed seconds-until-next-run."""
    with _LOCK:
        store = load_store()
    now = _now()
    jobs = []
    for j in store["jobs"]:
        j = dict(j)
        nr = j.get("next_run")
        j["next_in"] = int(nr - now) if nr else None
        jobs.append(j)
    return {"max_watchdogs": store["max_watchdogs"],
            "budget": store["budget"], "jobs": jobs, "feed": _read_feed()}


def _read_feed(limit=40):
    """Most-recent-first slice of the run log, for the Activity feed."""
    if not LOG.exists():
        return []
    try:
        lines = LOG.read_text().splitlines()[-limit:]
    except OSError:
        return []
    out = []
    for ln in reversed(lines):
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:
            continue
    return out


def daily_activity(days=14):
    """Per-day agent activity (run count) and search cost, oldest first.

    Aggregates agent/data/agent_runs.log - every run, manual or scheduled -
    so the chart shows real activity and real spend. Zero-filled for quiet days.
    """
    days = max(1, min(90, int(days)))
    runlog = ROOT / "data" / "agent_runs.log"
    today = date.today()
    order = [today - timedelta(days=days - 1 - i) for i in range(days)]
    buckets = {d.isoformat(): {"date": d.isoformat(), "runs": 0, "usd": 0.0} for d in order}
    if runlog.exists():
        for ln in runlog.read_text().splitlines():
            try:
                rec = json.loads(ln)
            except json.JSONDecodeError:
                continue
            try:
                dt = datetime.strptime(rec.get("ts", ""), "%Y%m%dT%H%M%S%fZ")
                key = dt.replace(tzinfo=timezone.utc).astimezone().date().isoformat()
            except (ValueError, TypeError):
                continue
            if key in buckets:
                buckets[key]["runs"] += 1
                buckets[key]["usd"] = round(buckets[key]["usd"] + float(rec.get("usd") or 0), 4)
    series = list(buckets.values())
    return {"days": series,
            "total_runs": sum(b["runs"] for b in series),
            "total_usd": round(sum(b["usd"] for b in series), 4)}


def upsert_job(payload):
    """Create or update a job. Enforces the max-watchdogs cap."""
    payload = payload or {}
    with _LOCK:
        store = load_store()
        jid = (payload.get("id") or "").strip()
        job = next((j for j in store["jobs"] if j.get("id") == jid), None)
        if job is None:
            if len(store["jobs"]) >= store["max_watchdogs"]:
                return {"error": f"limit is {store['max_watchdogs']} watchdogs"}
            job = {"id": jid or f"wd-{int(_now() * 1000)}", "created_at": _iso_now()}
            store["jobs"].append(job)

        request = (payload.get("request") or "").strip()
        if not request:
            return {"error": "request is required"}
        job["request"] = request
        job["mode"] = payload.get("mode") if payload.get("mode") in ("live", "demo") else "live"
        job["kind"] = payload.get("kind") if payload.get("kind") in ("daily", "every", "once") else "daily"
        job["time"] = payload.get("time") or "09:00"
        try:
            job["hours"] = max(1, min(24, int(payload.get("hours") or 6)))
        except (TypeError, ValueError):
            job["hours"] = 6
        job["at"] = payload.get("at")
        target = payload.get("target")
        try:
            job["target"] = float(target) if target not in (None, "") else None
        except (TypeError, ValueError):
            job["target"] = None
        job["notify_app"] = bool(payload.get("notify_app", True))
        job["notify_mac"] = bool(payload.get("notify_mac", True))
        job["enabled"] = bool(payload.get("enabled", True))
        if payload.get("max_usd_per_day") not in (None, ""):
            try:
                store["budget"]["max_usd_per_day"] = max(0.0, float(payload["max_usd_per_day"]))
            except (TypeError, ValueError):
                pass
        job["next_run"] = compute_next_run(job)
        save_store(store)
        return {"ok": True, "job": job}


def set_enabled(jid, enabled):
    with _LOCK:
        store = load_store()
        job = next((j for j in store["jobs"] if j.get("id") == jid), None)
        if job is None:
            return {"error": "job not found"}
        job["enabled"] = bool(enabled)
        if job["enabled"]:
            job["next_run"] = compute_next_run(job)
        save_store(store)
        return {"ok": True, "job": job}


def delete_job(jid):
    with _LOCK:
        store = load_store()
        before = len(store["jobs"])
        store["jobs"] = [j for j in store["jobs"] if j.get("id") != jid]
        if len(store["jobs"]) == before:
            return {"error": "job not found"}
        save_store(store)
        return {"ok": True}


def run_now(jid):
    with _LOCK:
        store = load_store()
        job = next((j for j in store["jobs"] if j.get("id") == jid), None)
        if job is None:
            return {"error": "job not found"}
        run_job(job, store)
        save_store(store)
        return {"ok": True, "job": job}


def run_due():
    """Run every enabled job whose next_run is in the past. Returns count run."""
    now = _now()
    n = 0
    with _LOCK:
        store = load_store()
        changed = False
        for job in store["jobs"]:
            if not job.get("enabled"):
                continue
            nr = job.get("next_run")
            if nr is None:
                job["next_run"] = compute_next_run(job, now)
                changed = True
                continue
            if nr <= now:
                run_job(job, store)
                n += 1
                changed = True
        if changed:
            save_store(store)
    return n


# --------------------------------------------------------------------------- #
# background scheduler thread
# --------------------------------------------------------------------------- #
class Scheduler(threading.Thread):
    def __init__(self, poll=POLL_SECONDS):
        super().__init__(daemon=True, name="watchdog")
        self.poll = poll
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        while not self._stop.is_set():
            try:
                n = run_due()
                if n:
                    print(f"  watchdog: ran {n} due job(s)", flush=True)
            except Exception as exc:  # noqa: BLE001 - never let the thread die
                print(f"  watchdog tick error: {exc}", flush=True)
            self._stop.wait(self.poll)


SCHEDULER = Scheduler()


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _self_test():
    ok = True

    def check(label, cond):
        nonlocal ok
        print(("  PASS " if cond else "  FAIL ") + label)
        ok = ok and cond

    now = time.mktime(datetime(2026, 12, 10, 8, 0, 0).timetuple())
    n = compute_next_run({"kind": "daily", "time": "09:00"}, now)
    check("daily 09:00 from 08:00 is same day", datetime.fromtimestamp(n).hour == 9
          and datetime.fromtimestamp(n).day == 10)
    n = compute_next_run({"kind": "daily", "time": "09:00"}, now + 7200)
    check("daily 09:00 from 10:00 rolls to next day", datetime.fromtimestamp(n).day == 11)
    n = compute_next_run({"kind": "every", "hours": 6}, now)
    check("every 6h adds 21600s", int(n - now) == 21600)
    check("once with no 'at' is None", compute_next_run({"kind": "once"}, now) is None)

    # store round-trip against a temp path
    global STORE
    real = STORE
    import tempfile
    STORE = Path(tempfile.mkdtemp()) / "watchdog.json"
    try:
        s = load_store()
        check("default store has 0 jobs", s["jobs"] == [])
        r = upsert_job({"request": "Test item", "kind": "daily", "time": "09:00"})
        check("upsert creates a job", r.get("ok") and r["job"]["request"] == "Test item")
        for i in range(MAX_WATCHDOGS - 1):
            upsert_job({"request": f"item {i}"})
        r = upsert_job({"request": "one too many"})
        check("cap enforced at MAX_WATCHDOGS", "error" in r)
        check("status lists jobs", len(get_status()["jobs"]) == MAX_WATCHDOGS)
        jid = get_status()["jobs"][0]["id"]
        check("toggle off works", set_enabled(jid, False).get("ok"))
        check("delete works", delete_job(jid).get("ok"))
        # _apply_result: first run is a new recommendation, lower price too
        job = {"last": None}
        _apply_result(job, {"decision": {"pick": {"landed": 30.0}, "timing_call": "Buy now",
                                         "confidence": "medium"}, "telemetry": {"usd": 0.004}})
        check("first result is a new recommendation", job["last"]["newRec"] is True)
        _apply_result(job, {"decision": {"pick": {"landed": 40.0}, "timing_call": "Wait",
                                         "confidence": "low"}, "telemetry": {"usd": 0.004}})
        check("higher price is not a new recommendation", job["last"]["newRec"] is False)
        check("delta computed", job["last"]["delta"] == 10.0)
    finally:
        STORE = real

    print("\n  self-test:", "OK" if ok else "FAILED")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(description="Cross Market Finder watchdog (scheduler)")
    ap.add_argument("--self-test", action="store_true", help="run logic checks and exit")
    ap.add_argument("--status", action="store_true", help="print the store as JSON")
    ap.add_argument("--once", action="store_true", help="run every due job once, then exit")
    ap.add_argument("--run", metavar="ID", help="run one job now")
    args = ap.parse_args()

    if args.self_test:
        sys.exit(_self_test())
    if args.status:
        print(json.dumps(get_status(), indent=2))
        return
    if args.run:
        print(json.dumps(run_now(args.run), indent=2))
        return
    if args.once:
        n = run_due()
        print(f"ran {n} due job(s)")
        return
    ap.print_help()


if __name__ == "__main__":
    main()
