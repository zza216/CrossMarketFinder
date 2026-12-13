# Share Cross Market Finder with a friend

Cross Market Finder is a **local** app: a Python agent + a small web dashboard.
It never runs on a server you don't own, and it never needs your friends to trust
a hosted URL. The easiest way to share it is **one command**.

## What to send them

**Option A — GitHub (recommended)**

```
https://github.com/zza216/CrossMarketFinder
```

Tell them to run:

```bash
git clone https://github.com/zza216/CrossMarketFinder.git
cd CrossMarketFinder
./share/start.sh
```

**Option B — the zip**

Send `CrossMarketFinder-Submission.zip` (or any `git archive` zip). They unzip it
and run `./share/start.sh` from inside the folder.

## What happens on their machine

`./share/start.sh`:
1. checks **Python 3.11+** (nothing to `pip install` — standard library only);
2. creates `agent/.env` from the example and, if the key is missing, opens the
   sign-up page and tells them exactly where to paste it;
3. starts the dashboard at **http://127.0.0.1:8765** and opens the browser.

## What your friend needs (their own, free)

| Key | Why | Where |
|---|---|---|
| `OPENROUTER_API_KEY` | the model that picks each step | https://openrouter.ai/keys (free tier) |
| `EBAY_CLIENT_ID` / `EBAY_CLIENT_SECRET` | live eBay listings (**production** keys) | https://developer.ebay.com/my/keys |

> Keys are **theirs**, stored in their own `agent/.env` (gitignored). Nothing is
> uploaded. Without the OpenRouter key the agent can't run (the model *is* the
> control loop); without eBay keys they can still try the **DEMO** toggle — but
> demo still calls the model, so the OpenRouter key is required.

## Windows

Use **WSL** or **Git Bash**, then the same `./share/start.sh`. (Or `py -3 start.py`
if your Python is on the `py` launcher.)

## Why not "just host it"?

Hosting would mean your OpenRouter/eBay keys live on a server and **everyone's runs
spend your credit** — and it breaks the project's "local, read-only, keys never
leave your machine" promise. The one-command bootstrap keeps it free and safe.

## Safety

Read-only tools only — it can search and compare, but it **cannot** buy, pay, send,
post, or delete anything. Informational only, not financial advice.
