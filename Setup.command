#!/bin/zsh
# PTZ Pad one-time setup. Double-click (or right-click > Open the first time).
cd "$(dirname "$0")"
echo "=== PTZ Pad setup ==="

# Let the other launchers in this folder open normally (files from a zip,
# AirDrop or the internet are flagged by macOS until cleared).
xattr -dr com.apple.quarantine . 2>/dev/null

# 1. Homebrew
if ! command -v brew >/dev/null 2>&1; then
  [ -x /opt/homebrew/bin/brew ] && eval "$(/opt/homebrew/bin/brew shellenv)"
  [ -x /usr/local/bin/brew ] && eval "$(/usr/local/bin/brew shellenv)"
fi
if ! command -v brew >/dev/null 2>&1; then
  echo "\nHomebrew is not installed. Install it first by pasting this into Terminal:"
  echo '  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"'
  echo "Then double-click Setup.command again."
  read "?Press Return to close."; exit 1
fi

# 2. Python 3.14 (pygame has no build for 3.15 yet). Installing it by name
#    also stops Homebrew's cleanup from removing it later.
if ! brew list python@3.14 >/dev/null 2>&1; then
  echo "\nInstalling Python 3.14 (a few minutes)..."
  brew install python@3.14 || { echo "Python install failed."; read "?Press Return to close."; exit 1; }
fi
PY="$(brew --prefix python@3.14)/bin/python3.14"

# 3. Private Python environment in this folder + add-ons
echo "\nSetting up PTZ Pad's add-ons..."
rm -rf .venv
"$PY" -m venv .venv && .venv/bin/pip install -q --upgrade pip && .venv/bin/pip install -r requirements.txt || {
  echo "\nSetup failed - see the messages above."; read "?Press Return to close."; exit 1; }

echo "\n=== Setup done. Now double-click 'Start PTZ Pad.command'. ==="
read "?Press Return to close."
