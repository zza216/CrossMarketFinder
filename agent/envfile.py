"""
envfile.py - minimal stdlib `.env` loader (no dependencies).

Lets `agent/.env` hold secrets for local CLI runs, e.g.:

    EBAY_CLIENT_ID=your-app-id
    EBAY_CLIENT_SECRET=your-cert-id
    OPENROUTER_API_KEY=sk-or-...
    BESTBUY_API_KEY=...

Rules (professor slide 2: "keys in env, never in a hand-in"):
    * `.env` is gitignored - it is never committed or handed in.
    * Real environment variables always WIN (we do not override by default), so
      `export FOO=...` still takes precedence and CI/prod can inject keys.
    * No shell evaluation: values are read literally, `#` starts a comment.
"""

from __future__ import annotations

import os
from pathlib import Path


def parse(text: str) -> dict:
    """Parse KEY=VALUE lines. Ignores blanks/comments; strips surrounding quotes."""
    out = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            out[key] = val
    return out


def load_dotenv(path=None, override: bool = False) -> dict:
    """Load a .env file into os.environ. Returns the vars that were applied."""
    path = Path(path) if path else Path(__file__).resolve().parent / ".env"
    if not path.exists():
        return {}
    applied = {}
    for key, val in parse(path.read_text()).items():
        if override or key not in os.environ:
            os.environ[key] = val
            applied[key] = val
    return applied


def masked() -> dict:
    """Which known keys are present (values masked) - safe for logs/UI."""
    names = ["OPENROUTER_API_KEY", "EBAY_CLIENT_ID", "EBAY_CLIENT_SECRET",
             "BESTBUY_API_KEY"]
    out = {}
    for n in names:
        v = os.environ.get(n)
        out[n] = f"set ({v[:3]}…)" if v else "missing"
    return out


if __name__ == "__main__":
    applied = load_dotenv()
    print(f"loaded {len(applied)} var(s) from "
          f"{(Path(__file__).resolve().parent / '.env')}")
    for k, v in masked().items():
        print(f"  {k}: {v}")
