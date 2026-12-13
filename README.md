# Cross Market Finder — Zakaria's Agent

> One task: **"I want to find an Apple Pencil 2nd Generation."** → the best new
> and used options on eBay, **one pick**, and a straight **buy-now-or-wait** call —
> every price with a source link.

An agent where **the model chooses each next step** and **Python does the money
math**. Informational only — it never buys, pays, logs in, or contacts sellers.

## Run it — primary way: the web dashboard

```bash
python3 start.py            # web dashboard, opens http://127.0.0.1:8765
```

- **Requirements:** Python **3.11+**, standard library only (nothing to install).
- **Keys:** put `OPENROUTER_API_KEY` (the model) and eBay production keys in
  `agent/.env` (gitignored) or the environment. Live runs need them; without a key
  the agent cannot run at all (the model is the control loop).

### Other ways to run

| Way | Command | Platform |
|-----|---------|----------|
| **Web dashboard (primary)** | `python3 start.py` | any OS (Python 3.11+) |
| **CLI (headless)** | `cd agent && python3 find.py "I want to find an Apple Pencil 2nd Generation" --demo` (`--live` for real eBay) | any OS |
| **macOS notch app (optional)** | `cd notch && ./run.sh` | **macOS 14+**, needs a Swift toolchain |

The **notch app is an optional, macOS-only shell** — it runs this *same* web server
and opens it in Safari (see [`notch/README.md`](notch/README.md)). **The web
dashboard is the portable path.**

## Share it

Send a friend the repo link (or the zip); they run **one command**:

```bash
git clone https://github.com/zza216/CrossMarketFinder.git && cd CrossMarketFinder && ./share/start.sh
```

`share/start.sh` checks Python 3.11+, sets up `agent/.env`, opens the key sign-up
pages if a key is missing, then launches the dashboard. Details: [`share/SHARE.md`](share/SHARE.md).

## A sample run

Input `I want to find an Apple Pencil 2nd Generation` (`--live`):

```
PICK    Apple Pencil 2nd Generation (MU8F2AM/A) — USED/good, $29.99 landed
TIMING  Buy now  (confidence: medium)
WHY     ~45% under the $54.99 snapshot median, near the $23.99 low;
        the nearest holiday sale is only ~8% off → no clear reason to wait
SOURCE  https://www.ebay.com/itm/206754760926
cost    $0.0035 · 10.9 s · 7 tool calls
```

Every run is appended to `agent/data/agent_runs.log` (created on first run).

## Layout

| Path | What |
|------|------|
| `start.py` | one-command launcher (the dashboard) |
| `agent/` | the agent — model loop, tools, sources, price history (`data/`) |
| `dashboard/` | local web UI (stdlib `http.server`) |
| `notch/` | **optional** macOS menu-bar app (starts/watches the server) |
| `share/` | one-command bootstrap for a new machine |

## Docs

- Setting up on a new machine: [`share/SHARE.md`](share/SHARE.md)
- Optional macOS menu-bar app: [`notch/README.md`](notch/README.md)

## How it works (short)

The model calls read-only tools — `search_listings` (eBay Browse API, **new + used**),
`get_price_history`, `get_deal_calendar`, `list_sources`, `get_preferences`,
`rank_listings`, `finish` — in whatever order it judges. Code does the filtering,
ranking, and the hard stops (`MAX_TOOL_CALLS=16`, `MAX_TOKENS=150000`, `MAX_USD=0.50`),
and `finish()` rejects any price/URL that did not come from a tool result.

**Never done:** no purchase, no login. Informational only — not advice.
