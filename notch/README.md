# notch — Cross Market Finder menu-bar controller

A tiny native macOS menu-bar app that lives **at the notch** and runs the
dashboard server for you, so you don't have to keep a terminal open.

Click the icon (a cart, filled when the server is up) for:

| Menu item | Does |
|---|---|
| **Open in Safari** | opens `http://127.0.0.1:<port>` |
| **Start / Stop server** | runs `start.py --no-open` as a child process (or stops it) |
| **Show server log…** | a live window with the server's output |
| **Settings…** | port · python path · start-on-launch · open-on-launch |
| **Quit** | stops the server it started, then exits |

Status is live: the header shows *Running / Starting / Stopped*, checked against
`/api/health` every 3 s.

## Run it

```bash
cd notch
./run.sh                 # build (debug) + launch
# or
./build-app.sh           # build CrossMarketFinder.app (release)
open CrossMarketFinder.app
```

The app is `LSUIElement` (menu-bar only, no Dock icon). It finds the repo root by
walking up from the bundle to `start.py`; override with `CMF_ROOT`, and the
interpreter with `CMF_PYTHON`.

## The server log

The child server's stdout/stderr are captured to:

```
~/Library/Logs/CrossMarketFinder/server.log
```

The app sets `PYTHONUNBUFFERED=1` so lines appear **live**. **Show server log…**
tails that file (with *Reveal in Finder* / *Clear* / *Open in Safari*). This is the
"record/show the log" so you can watch runs without a terminal.

## Settings (defaults; extend later)

| Setting | Default |
|---|---|
| Port | `8765` |
| Python path | auto-detect (`/opt/homebrew/bin/python3`, …) |
| Repo folder | auto-detect (walks up from the app to `start.py`) |
| Start on launch | on |
| Open dashboard on launch | off |

Stored in `UserDefaults` (`local.crossmarket.notch`).

**Repo folder.** The app finds the project by walking up from its own bundle to
`start.py`. If you move the `.app` somewhere with no repo above it (e.g. the
Desktop), it can't find the agent — set **Repo folder** in Settings (or click
**Choose repo folder…** in the menu when it reports the error). `CMF_ROOT` still
works as an override.

## Notes

- **Read-only / no secrets.** The app only starts a local server and shows it; the
  agent's own guardrails apply. It never stores API keys — those stay in `agent/.env`.
- If a server is already listening on the port, the app **adopts** it instead of
  starting a second one.

## Files

| File | Role |
|------|------|
| `Sources/CrossMarketNotch/App.swift` | `@main` + `AppDelegate` |
| `ServerController.swift` | start/stop `start.py`, capture log, health |
| `StatusItemController.swift` | the notch icon + menu |
| `LogWindow.swift` · `SettingsWindow.swift` | the log + settings windows |
| `Repo.swift` · `Settings.swift` | repo/python detection, persisted settings |
| `build-app.sh` · `run.sh` | build the `.app` |
