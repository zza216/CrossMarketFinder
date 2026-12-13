#!/usr/bin/env bash
# Build (debug) and launch the notch controller.
set -euo pipefail
cd "$(dirname "$0")"
./build-app.sh debug
open CrossMarketFinder.app
