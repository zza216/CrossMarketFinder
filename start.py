#!/usr/bin/env python3
"""
start.py - the ONE place to start Cross Market Finder.

    python3 start.py                 # start the dashboard + open the browser
    python3 start.py --port 9000     # start on a different port
    python3 start.py --no-open       # start without opening a browser

This launches the local web dashboard (dashboard/ui.py), which runs the REAL agent
(agent/find.py) on demand - so this is the only process you need. Run it,
open http://127.0.0.1:8765, and monitor/control the agent from the UI.

Binds to 127.0.0.1 only. Keys are read from agent/.env (never printed).
Press Ctrl-C to stop.
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UI = ROOT / "dashboard" / "ui.py"
AGENT = ROOT / "agent" / "find.py"
ENV = ROOT / "agent" / ".env"


def key_names():
    """Names (not values) of keys already configured in agent/.env."""
    if not ENV.exists():
        return []
    names = []
    for line in ENV.read_text().splitlines():
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            names.append(line.split("=", 1)[0].strip())
    return names


def main():
    if not UI.exists():
        sys.exit(f"ERROR: dashboard not found at {UI}")
    if not AGENT.exists():
        print(f"WARNING: agent not found at {AGENT} - live runs will fail.")

    argv = sys.argv[1:]
    open_browser = "--no-open" not in argv
    user_args = [a for a in argv if a != "--no-open"]
    if open_browser and "--open" not in user_args:
        user_args.append("--open")

    keys = key_names()
    print("Cross Market Finder - starting the dashboard ...")
    print(f"  agent : {AGENT}")
    print(f"  keys  : {', '.join(keys) if keys else '(none in agent/.env)'}")
    print("  stop  : Ctrl-C")

    # Replace this process with the dashboard so Ctrl-C and signals pass through.
    os.execv(sys.executable, [sys.executable, str(UI)] + user_args)


if __name__ == "__main__":
    main()
