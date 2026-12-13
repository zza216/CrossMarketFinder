#!/usr/bin/env bash
# Cross Market Finder — one-command bootstrap for a friend.
#
#   ./share/start.sh            # checks Python + keys, then opens the dashboard
#   ./share/start.sh 8799       # ...on a custom port
#
# No install, no dependencies beyond Python 3.11+ (standard library only).
# Your API keys stay in agent/.env (gitignored) — never uploaded anywhere.
set -euo pipefail
cd "$(dirname "$0")/.."                    # repo root

say() { printf '%s\n' "$*"; }
open_url() {
  { command -v open >/dev/null 2>&1 && open "$1"; } ||
  { command -v xdg-open >/dev/null 2>&1 && xdg-open "$1"; } || true
}

# 1. Python 3.11+ ------------------------------------------------------------
PY=""
for c in python3 python; do command -v "$c" >/dev/null 2>&1 && { PY="$c"; break; }; done
if [ -z "$PY" ]; then
  say "✗ Python 3 not found."
  say "  Install Python 3.11+ from https://www.python.org/downloads/ (or 'brew install python'),"
  say "  then run this again."
  exit 1
fi
if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
  say "✗ Need Python 3.11+ — found $("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')."
  exit 1
fi
say "✓ Python $("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"

# 2. .env + keys -------------------------------------------------------------
ENV="agent/.env"
if [ ! -f "$ENV" ]; then
  cp agent/.env.example "$ENV"
  say "✓ created $ENV (from the example)"
fi
has_key() { grep -qE "^$1=.+" "$ENV" 2>/dev/null; }

if ! has_key OPENROUTER_API_KEY; then
  say ""
  say "You need a (free) API key — the model is what makes this an agent."
  say ""
  say "  1) OpenRouter  ->  https://openrouter.ai/keys"
  say "     copy the key into  $ENV  as:   OPENROUTER_API_KEY=sk-or-..."
  say ""
  say "  2) eBay Browse API (free)  ->  https://developer.ebay.com/my/keys"
  say "     put PRODUCTION keys into $ENV:  EBAY_CLIENT_ID=...  EBAY_CLIENT_SECRET=..."
  say "     (eBay is only needed for --live; open the dashboard and try DEMO first.)"
  say ""
  say "Then run:  ./share/start.sh"
  open_url "https://openrouter.ai/keys"
  exit 0
fi

# 3. Run ---------------------------------------------------------------------
PORT="${1:-8765}"
say "✓ keys found — starting the dashboard on http://127.0.0.1:${PORT}"
say "  (press Ctrl-C to stop)"
exec "$PY" start.py --port "$PORT"
