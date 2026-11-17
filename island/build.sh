#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

echo "Building MeeraIsland..."
swift build -c release 2>&1

BINARY=".build/release/MeeraIsland"
if [ ! -f "$BINARY" ]; then
    echo "ERROR: Binary not found at $BINARY"
    exit 1
fi

APP="MeeraIsland.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS"
cp "$BINARY" "$APP/Contents/MacOS/"
cp Info.plist "$APP/Contents/"

echo "Built $APP successfully."
