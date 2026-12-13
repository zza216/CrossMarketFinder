#!/usr/bin/env python3
"""
ui.py - Cross Market Finder local web UI (stdlib only, no dependencies).

A thin presentation shell over the real agent:

    browser  ->  POST /api/run  ->  python3 agent/find.py "<req>" --json
             ->  one JSON object  ->  rendered (pick / timing / options / trace)

The UI makes NO decisions. It runs the same agent, which means the model still
picks every step and the delete-the-model test still holds.

Safety: binds to 127.0.0.1 only, runs the agent from an argument list (no shell),
never logs or returns API keys.

Usage:
    python3 ui.py                 # serve on http://127.0.0.1:8765
    python3 ui.py --port 9000 --open
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FIND_PY = ROOT.parent / "agent" / "find.py"
GROUP_PY = ROOT.parent / "agent" / "group_history.py"
INDEX = ROOT / "index.html"
MEDIA_DIR = ROOT / "Media"
LIMITS_FILE = ROOT.parent / "agent" / "limits.json"
ENV_FILE = ROOT.parent / "agent" / ".env"
HOST = "127.0.0.1"
DEFAULT_PORT = 8765
AGENT_TIMEOUT = 180

# The watchdog scheduler lives in the server process (not the browser), so it
# keeps running when the web UI is closed - it stops only when the server stops.
sys.path.insert(0, str(ROOT.parent / "agent"))
import watchdog  # noqa: E402
import envfile  # noqa: E402

# Keys the Settings panel manages. eBay is the live source now; the rest are
# wired-or-planned. Values are read from .env (real env wins) and NEVER returned.
KEY_DEFS = [
    {"name": "OPENROUTER_API_KEY", "field": "openrouter_api_key", "secret": True,
     "label": "OpenRouter API key", "role": "model",
     "hint": "the model that drives the agent (required to run)", "placeholder": "sk-or-..."},
    {"name": "EBAY_CLIENT_ID", "field": "ebay_client_id", "secret": False,
     "label": "eBay App ID (Client ID)", "role": "source",
     "hint": "eBay Browse API - the live source", "placeholder": "Zakaria-...-PRD-..."},
    {"name": "EBAY_CLIENT_SECRET", "field": "ebay_client_secret", "secret": True,
     "label": "eBay Cert ID (Client Secret)", "role": "source",
     "hint": "", "placeholder": "PRD-..."},
    {"name": "BESTBUY_API_KEY", "field": "bestbuy_api_key", "secret": True,
     "label": "Best Buy API key", "role": "future",
     "hint": "post-v1 - adapter written, not wired yet", "placeholder": "optional"},
]


def _env_values():
    if not ENV_FILE.exists():
        return {}
    try:
        return envfile.parse(ENV_FILE.read_text())
    except OSError:
        return {}


def _ebay_kind(v):
    up = (v or "").upper()
    if "SBX" in up:
        return "sandbox"
    if "PRD" in up:
        return "production"
    return "unknown"


def keys_status():
    """Which known keys are present (never returns the values themselves)."""
    env = _env_values()

    def present(name):
        return bool(os.environ.get(name) or env.get(name))

    out = []
    for d in KEY_DEFS:
        ok = present(d["name"])
        item = {k: d[k] for k in ("name", "field", "label", "secret", "role", "hint", "placeholder")}
        item["status"] = "set" if ok else "missing"
        if d["name"].startswith("EBAY") and ok:
            item["kind"] = _ebay_kind(os.environ.get(d["name"]) or env.get(d["name"], ""))
        out.append(item)
    return {"keys": out}


def run_agent(request: str, mode: str = "demo", limits: dict = None) -> dict:
    """Invoke the real agent and return its JSON (or an honest error).

    mode: 'demo' (offline sample data) or 'live' (real eBay).
    limits: optional hard-limits override applied to this run.
    """
    if not FIND_PY.exists():
        return {"error": f"agent not found at {FIND_PY}"}
    cmd = [sys.executable, str(FIND_PY), request, "--json"]
    env = os.environ.copy()
    if mode == "demo":
        cmd.append("--demo")
    else:
        cmd.append("--live")
    tmp_limits = None
    if limits:
        fd, tmp_limits = tempfile.mkstemp(prefix="cmf_limits_", suffix=".json")
        with os.fdopen(fd, "w") as fh:
            json.dump(limits, fh)
        cmd += ["--limits", tmp_limits]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=AGENT_TIMEOUT,
            cwd=str(FIND_PY.parent), env=env)
    except subprocess.TimeoutExpired:
        return {"error": f"agent timed out after {AGENT_TIMEOUT}s"}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"could not launch agent: {exc}"}
    finally:
        if tmp_limits:
            try:
                os.unlink(tmp_limits)
            except OSError:
                pass

    for line in reversed((proc.stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    detail = (proc.stderr or proc.stdout or "agent produced no output").strip()
    return {"error": detail[-1500:]}


def run_group(requests: list) -> dict:
    """Ask the model to group request strings (see agent/group_history.py).

    Returns {"groups": [{label, members}]} or {"fallback": True, "reason": ...}
    so the UI can fall back to its deterministic grouping.
    """
    if not GROUP_PY.exists():
        return {"fallback": True, "reason": "group_history.py missing"}
    try:
        proc = subprocess.run(
            [sys.executable, str(GROUP_PY)],
            input=json.dumps({"requests": requests}),
            capture_output=True, text=True, timeout=60, cwd=str(GROUP_PY.parent))
    except subprocess.TimeoutExpired:
        return {"fallback": True, "reason": "grouping timed out"}
    except Exception as exc:  # noqa: BLE001
        return {"fallback": True, "reason": str(exc)}
    for line in reversed((proc.stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    return {"fallback": True, "reason": (proc.stderr or "no output").strip()[-300:]}


_META_CACHE = {"t": 0.0, "data": None}


def upsert_env(pairs: dict) -> None:
    """Add/update KEY=VALUE lines in agent/.env, preserving the rest."""
    lines = ENV_FILE.read_text().splitlines() if ENV_FILE.exists() else []
    remaining = set(pairs)
    out = []
    for ln in lines:
        key = (ln.split("=", 1)[0].strip()
               if "=" in ln and not ln.strip().startswith("#") else None)
        if key in remaining:
            out.append(f"{key}={pairs[key]}")
            remaining.discard(key)
        else:
            out.append(ln)
    for k in remaining:
        out.append(f"{k}={pairs[k]}")
    ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    ENV_FILE.write_text("\n".join(out).rstrip() + "\n")


def run_meta() -> dict:
    """Source registry + upcoming deal calendar (shells `find.py --meta`)."""
    now = time.time()
    if _META_CACHE["data"] and now - _META_CACHE["t"] < 300:
        return _META_CACHE["data"]
    try:
        proc = subprocess.run([sys.executable, str(FIND_PY), "--meta"],
                              capture_output=True, text=True, timeout=30,
                              cwd=str(FIND_PY.parent))
        data = json.loads(proc.stdout)
        _META_CACHE.update(t=now, data=data)
        return data
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc), "sources": [],
                "calendar": {"category": "default", "events": []}}


class Handler(BaseHTTPRequestHandler):
    server_version = "CrossMarketFinderUI/0.1"

    def log_message(self, *args):  # keep the terminal clean
        pass

    def _send(self, status, body: bytes, ctype: str):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status=200):
        self._send(status, json.dumps(obj).encode("utf-8"), "application/json")

    def _serve_media(self, path):
        """Serve files from dashboard/Media/ (e.g. the loading gif)."""
        name = urllib.parse.unquote(path[len("/Media/"):])
        target = (MEDIA_DIR / name).resolve()
        if MEDIA_DIR.resolve() not in target.parents or not target.is_file():
            return self._send(404, b"not found", "text/plain")
        ctype = {".gif": "image/gif", ".png": "image/png", ".jpg": "image/jpeg",
                 ".jpeg": "image/jpeg", ".webp": "image/webp", ".mp4": "video/mp4",
                 ".webm": "video/webm",
                 ".svg": "image/svg+xml"}.get(target.suffix.lower(),
                                               "application/octet-stream")
        self._send(200, target.read_bytes(), ctype)

    def _save_limits(self):
        """Persist edited hard limits to limits.json."""
        try:
            length = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(data, dict) or not data:
                raise ValueError("expected a limits object")
            LIMITS_FILE.write_text(json.dumps(data, indent=2) + "\n")
            print(f"  saved limits -> {LIMITS_FILE}", flush=True)
            return self._json({"ok": True, "path": str(LIMITS_FILE)})
        except Exception as exc:  # noqa: BLE001
            return self._json({"error": str(exc)}, status=500)

    def _save_keys(self):
        """Store API keys typed in the Sources panel into .env (gitignored).
        Values are never logged or returned."""
        try:
            length = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(length) or b"{}")
            pairs = {}
            if (data.get("ebay_client_id") or "").strip():
                pairs["EBAY_CLIENT_ID"] = data["ebay_client_id"].strip()
            if (data.get("ebay_client_secret") or "").strip():
                pairs["EBAY_CLIENT_SECRET"] = data["ebay_client_secret"].strip()
            if (data.get("bestbuy_api_key") or "").strip():
                pairs["BESTBUY_API_KEY"] = data["bestbuy_api_key"].strip()
            if (data.get("openrouter_api_key") or "").strip():
                pairs["OPENROUTER_API_KEY"] = data["openrouter_api_key"].strip()
            if not pairs:
                raise ValueError("no keys provided")
            upsert_env(pairs)
            os.environ.update(pairs)          # so the source list refreshes live
            _META_CACHE.update(t=0.0, data=None)
            print(f"  saved {len(pairs)} key(s) -> {ENV_FILE}", flush=True)
            return self._json({"ok": True, "saved": sorted(pairs)})
        except Exception as exc:  # noqa: BLE001
            return self._json({"error": str(exc)}, status=500)

    def _group(self):
        """POST /api/group - the model proposes a grouping of the given requests."""
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            body = {}
        reqs = body.get("requests")
        if not isinstance(reqs, list) or not all(isinstance(r, str) for r in reqs):
            return self._json({"fallback": True, "reason": "requests must be a list of strings"})
        if len(reqs) < 2:
            return self._json({"fallback": True, "reason": "need at least 2 requests"})
        res = run_group(reqs)
        print("  group: %d requests -> %s" % (
            len(reqs), ("%d groups" % len(res["groups"])) if "groups" in res
            else "fallback"), flush=True)
        return self._json(res)

    def _test_keys(self):
        """POST /api/keys/test - run check_ebay.py and return a masked verdict."""
        check = ROOT.parent / "agent" / "check_ebay.py"
        try:
            proc = subprocess.run([sys.executable, str(check)], capture_output=True,
                                  text=True, timeout=60, cwd=str(check.parent))
        except Exception as exc:  # noqa: BLE001
            return self._json({"ok": False, "message": f"could not run check: {exc}"})
        code = proc.returncode
        msg = {0: "eBay production keys OK",
               2: "eBay keys missing - add Client ID and Cert ID",
               3: "sandbox keys - use the Production keyset (-PRD-)",
               4: "eBay auth failed - check the keys"}.get(code, "check failed")
        print(f"  keys test: exit {code} - {msg}", flush=True)
        return self._json({"ok": code == 0, "code": code, "message": msg,
                           "output": (proc.stdout or "")[-1200:]})

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path   # ignore ?query (deep links)
        if path in ("/", "/index.html"):
            if not INDEX.exists():
                return self._send(500, b"index.html missing", "text/plain")
            return self._send(200, INDEX.read_bytes(), "text/html; charset=utf-8")
        if path.startswith("/Media/"):
            return self._serve_media(path)
        if path == "/api/health":
            return self._json({"ok": True, "agent": str(FIND_PY),
                               "agent_exists": FIND_PY.exists()})
        if path == "/api/limits":
            try:
                return self._json(json.loads(LIMITS_FILE.read_text()))
            except OSError:
                return self._json({"error": "limits.json missing"})
        if path == "/api/keys":
            return self._json(keys_status())
        if path == "/api/meta":
            return self._json(run_meta())
        if path == "/api/watchdog":
            return self._json(watchdog.get_status())
        if path == "/api/activity":
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            raw = (q.get("days", ["14"]) or ["14"])[0]
            days = int(raw) if str(raw).isdigit() else 14
            return self._json(watchdog.daily_activity(days))
        self._send(404, b"not found", "text/plain")

    def _body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            return json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return {}

    def _write_guard(self):
        """CSRF guard for write (POST) endpoints.

        A cross-origin page can reach this local server while the dashboard is
        open. Require a JSON content type (which forces a CORS preflight the
        server refuses to answer) and, when an Origin is present, require it to
        be same-origin. Non-browser clients (curl, scripts) send no Origin.
        """
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._json({"error": "Content-Type must be application/json"}, status=415)
            return False
        origin = self.headers.get("Origin")
        if origin:
            port = self.server.server_port
            allowed = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
            if origin not in allowed:
                self._json({"error": "cross-origin write rejected"}, status=403)
                return False
        return True

    def _watchdog_upsert(self):
        res = watchdog.upsert_job(self._body())
        print(f"  watchdog: upsert -> {res.get('error') or res['job']['id']}", flush=True)
        return self._json(res, status=400 if "error" in res else 200)

    def _watchdog_toggle(self):
        b = self._body()
        res = watchdog.set_enabled(b.get("id"), bool(b.get("enabled")))
        print(f"  watchdog: toggle {b.get('id')} -> {b.get('enabled')}", flush=True)
        return self._json(res, status=400 if "error" in res else 200)

    def _watchdog_run(self):
        b = self._body()
        print(f"  watchdog: run-now {b.get('id')}", flush=True)
        res = watchdog.run_now(b.get("id"))
        return self._json(res, status=400 if "error" in res else 200)

    def _watchdog_delete(self):
        b = self._body()
        res = watchdog.delete_job(b.get("id"))
        print(f"  watchdog: delete {b.get('id')}", flush=True)
        return self._json(res, status=400 if "error" in res else 200)

    def do_POST(self):
        if not self._write_guard():
            return
        if self.path == "/api/limits":
            return self._save_limits()
        if self.path == "/api/keys":
            return self._save_keys()
        if self.path == "/api/keys/test":
            return self._test_keys()
        if self.path == "/api/group":
            return self._group()
        if self.path == "/api/watchdog":
            return self._watchdog_upsert()
        if self.path == "/api/watchdog/toggle":
            return self._watchdog_toggle()
        if self.path == "/api/watchdog/run":
            return self._watchdog_run()
        if self.path == "/api/watchdog/delete":
            return self._watchdog_delete()
        if self.path != "/api/run":
            return self._send(404, b"not found", "text/plain")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            body = {}
        request = (body.get("request") or "").strip() or "I want to find an Apple Pencil 2nd Generation"
        mode = body.get("mode")
        if mode not in ("demo", "live"):
            mode = "live"      # default to live
        limits = body.get("limits") if isinstance(body.get("limits"), dict) else None
        print(f"  run: {request!r}  mode={mode}  limits="
              f"{'custom' if limits else 'default'}", flush=True)
        try:
            result = run_agent(request, mode, limits)
            if "error" in result:
                print(f"  -> error: {result['error'][:120]}", flush=True)
            else:
                d = result.get("decision") or {}
                pick = (d.get("pick") or {}).get("title")
                print(f"  -> {pick}  timing={d.get('timing_call')}  "
                      f"cost=${result.get('telemetry', {}).get('usd')}", flush=True)
            self._json(result)
        except Exception as exc:  # noqa: BLE001 - never drop the connection
            import traceback
            traceback.print_exc()
            self._json({"error": f"server error: {exc}"}, status=500)


def main():
    ap = argparse.ArgumentParser(description="Cross Market Finder web UI")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--open", action="store_true", help="open the browser")
    args = ap.parse_args()

    url = f"http://{HOST}:{args.port}"
    print("=" * 66)
    print("  CROSS MARKET FINDER — local web UI")
    print(f"  {url}")
    print(f"  agent: {FIND_PY}  ({'found' if FIND_PY.exists() else 'MISSING'})")
    print("  the model still picks every step; this UI only renders the result.")
    print("  Ctrl-C to stop.")
    print("=" * 66)

    # Bind FIRST; only open a browser once we actually own the port.
    try:
        server = ThreadingHTTPServer((HOST, args.port), Handler)
    except OSError as exc:
        print(f"\n  ERROR: could not bind {HOST}:{args.port} — {exc}")
        print("  Another instance is probably already running on that port.")
        print(f"    check: lsof -nP -iTCP:{args.port} -sTCP:LISTEN")
        print(f"    stop : kill $(lsof -ti tcp:{args.port})")
        print(f"  ...or use another port:  python3 ui.py --port {args.port + 1} --open")
        sys.exit(1)

    if args.open:
        webbrowser.open(url)
    watchdog.SCHEDULER.start()
    print("  watchdog: scheduler running server-side (keeps going if the UI closes)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  stopped.")
        server.shutdown()


if __name__ == "__main__":
    main()
