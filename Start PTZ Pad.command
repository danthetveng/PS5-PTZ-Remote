#!/bin/zsh
# Double-click to start PTZ Pad. Close this window (or press Ctrl+C) to stop.
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ] || ! .venv/bin/python -c "" 2>/dev/null; then
  echo "PTZ Pad isn't set up on this computer (or Python was removed)."
  echo "Double-click Setup.command first."
  read "?Press Return to close."; exit 1
fi
.venv/bin/python ptz_pad.py
echo; read "?PTZ Pad stopped. Press Return to close."
