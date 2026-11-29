#!/bin/zsh
# Double-click to test the controller's light bar and rumble (no cameras).
cd "$(dirname "$0")"
.venv/bin/python test_controller.py
echo; read "?Press Return to close."
