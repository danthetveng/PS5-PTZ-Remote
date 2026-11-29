# Developer notes: PS5 PTZ Remote

Single-file Python app (`ptz_pad.py`) plus a controller test (`test_controller.py`). Read the README first for the user-facing view.

## Architecture
- **Main thread:** `pad_loop()` reads the DualSense with pygame-ce (Joystick API for sticks and buttons, `pygame._sdl2.controller.Controller` for touchpad finger events) every 20 ms.
- **`send_worker`:** ONE thread sends all camera HTTP commands, in order. Pan/tilt (`kind="pt"`) and zoom (`kind="zoom"`) commands are coalesced, so the newest wins, and identical repeats are skipped (but only after a confirmed 200, so a failed stop is retried). Commands take about 50 ms each over slower links; one thread per command caused out-of-order delivery and jumpy moves.
- **`status_loop`:** polls each camera's `info.cgi` every 5 s for online status and `c.1.zoom.speed.max`.
- **`tally_loop`:** PyATEMMax connection for tally, take and aux. Reconnects when `cfg["atem_ip"]` changes.
- **`zoom_watch`:** polls zoom position to detect the end of range (rumble, crash-zoom-done pulses).
- **Flask web UI** on `cfg["web_port"]` (default 8765, all interfaces). `/` is the main page and `/config` the configuration page. The slider list is the `SLIDERS` table.

## Settings
- `ptz_config.json` (gitignored): everything tunable. `DEFAULT` in the code is only the first-run template. `load()` merges new default keys into older files.
- `ptz_local.json` (gitignored, chmod 600): settings-page password and default camera login. Asked for on the first run in Terminal.
- `RESET_WEB_PASSWORD` near the top of `ptz_pad.py` resets a forgotten web password.
- Passwords are never sent to the browser: `public_cfg()` strips them, and a blank password box keeps the old value.

## Canon XC HTTP (CR-N500, firmware 1.8.0)
- `GET /-wvhttp-01-/control.cgi?...`. The camera echoes keys it accepted and silently drops unknown ones. `info.cgi` needs no auth. Lines look like `c.1.zoom:=756`.
- Pan/tilt: `c.1.pan|tilt=left/right/up/down/stop`, `c.1.pan.speed`, `c.1.tilt.speed` (10–10000).
- Zoom: `c.1.zoom=tele|wide|stop`, `c.1.zoom.speed.dir`. The range is 0–15 normally, or 0–127 with "high speed control"; some settings cap it lower (one camera reported 85). The app works on a 0–15 scale, and `scale_zoom()` spreads it over 0–`zoom_speed_cap` for 0–127 cameras.
- Focus: `c.1.focus=auto|manual`, `c.1.focus.action=far|near|one_shot|stop`.
- Presets: `p=N&p.ptzspeed=1..100`.

## ATEM (PyATEMMax)
- With some Constellation firmware, `.connected` (full handshake) never becomes True even though state arrives. Use `switcherAlive` plus a short wait.
- Take: `setPreviewInputVideoSource(m, inp)` on M/E 1 and 2, wait for `previewInput` to confirm, then `execCutME` / `execAutoME`. Aux N is index N−1 in `setAuxSourceInput`.

## Controller (SDL via pygame-ce)
- Don't also load pysdl2. Two SDL copies conflict on macOS. pygame-ce's `Joystick.set_led` and `rumble` work.
- Bluetooth: set `SDL_JOYSTICK_HIDAPI_PS5_RUMBLE=1` before importing pygame (enhanced reports), or the light bar and rumble do nothing.
- DualSense indices on macOS (HIDAPI): axes 0/1 = left stick, 2/3 = right stick, 4/5 = L2/R2. Buttons: 0 Cross, 1 Circle, 2 Square, 3 Triangle, 4 Create, 5 PS, 6 Options, 7 L3, 8 R3, 9 L1, 10 R1, 11–14 D-pad, 15 touchpad.

## Setup gotchas
- pygame has no wheel for Python 3.15, so use 3.14 with `pygame-ce` (same `import pygame`). Never install both pygame and pygame-ce.
- Homebrew can auto-remove `python@3.14` when it's only a dependency, which breaks `.venv`. `brew install python@3.14` (as `Setup.command` does) marks it as installed on request.

## Testing tips
- When a real controller is plugged in, simulations must replace `pygame.event.get`, or real input mixes in.
- Test web APIs with `app.test_client()` against a scratch copy of the config.
