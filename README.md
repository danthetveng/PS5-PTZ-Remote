# PS5 PTZ Remote

Control Canon PTZ cameras with a **PS5 DualSense controller**, see **ATEM tally on the controller's light bar**, and cut or dissolve cameras to air without reaching for the switcher. Built for live production, such as church services, events and streams. Everything is set up from a web page, so you never need to edit code.

Tested with Canon **CR-N500** cameras (Canon XC HTTP protocol) and an **ATEM 2 M/E Constellation HD**, on macOS.

## Features

- **Two-speed pan/tilt:** the left stick moves at normal speed, the right stick slowly for fine moves.
- **Touchpad nudges:** slide a finger for tiny adjustments. The light bar pulses while you adjust.
- **Smooth trigger zoom:** R2 zooms in, L2 zooms out, and pressure sets the speed, with a soft start.
  - 2 quick presses: crash zoom all the way, then two pulses when it's done.
  - 3 quick presses: slow zoom all the way.
  - 2 presses and hold: slow zoom while held.
- **Presets 1–8** on the D-pad and face buttons. Presets automatically use a **slower, safe speed when the camera is live**.
- **Camera switching** on L1/R1. The controller buzzes 1× for camera 1, 2× for camera 2, and so on.
- **Tally on the light bar:** red when on program on both M/Es, yellow on one M/E, green on preview.
- **Take to air:** double-tap L3 to **cut**, double-tap R3 to **dissolve**, on both M/Es. The camera goes to preview first, and the take only happens once the switcher confirms it.
- **Aux routing (optional):** the selected camera follows a chosen ATEM aux output.
- **Web settings, password protected:**
  - The main page has every speed as a slider, plus camera select, tally and button assignment.
  - The configuration page has cameras (IP, login, ATEM input), the ATEM IP, the port and the password.
  - Passwords are never sent to the browser.
- Cameras using **different zoom-speed modes** (0–15 or 0–127) are matched automatically.
- Works over **USB or Bluetooth**, including the light bar and rumble.

## Requirements

- macOS, Apple Silicon or Intel. The code is plain Python, but the launchers are macOS `.command` files.
- [Homebrew](https://brew.sh)
- **Python 3.14**, which Setup installs. pygame has no build for 3.15 yet. This app uses `pygame-ce`.
- A PS5 DualSense controller.
- Canon PTZ cameras that support the XC HTTP protocol (`/-wvhttp-01-/control.cgi`).
- Optional: a Blackmagic ATEM switcher on the same network, for tally, take and aux.

## Install

1. Download or clone this repo, and put the folder somewhere permanent, for example Documents.
2. Install Homebrew if you don't have it:
   ```
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
   ```
3. Right-click **Setup.command → Open → Open**. Right-clicking is only needed the first time; after that, double-clicking works. Setup installs Python 3.14 and the add-ons into a private `.venv` in this folder.
4. Double-click **Start PTZ Pad.command**. The first time, it asks in Terminal for:
   - a settings-page password (you choose it);
   - the cameras' login (user and password).

   These are saved only on this computer, in `ptz_local.json`.
5. When macOS asks for **Input Monitoring / Bluetooth** permission, allow it, then restart PTZ Pad.
6. Open **http://localhost:8765**, or `http://<this-mac's-ip>:8765` from another computer, and log in. On the **Configuration** page, enter your cameras' IP addresses and ATEM inputs and your ATEM's IP. The defaults are only examples (192.168.10.x).

To check the controller without cameras, double-click **Test Controller.command**.

## Controls

| Control | Action |
|---|---|
| Left stick | Pan/tilt, normal speed |
| Right stick | Pan/tilt, slow |
| Touchpad slide | Tiny pan/tilt adjustments |
| Touchpad click | Auto/manual focus |
| R3 (single press) | One-shot autofocus |
| R2 / L2 | Zoom in / out (2 presses = crash zoom, 3 = slow zoom all the way, 2 + hold = slow zoom while held) |
| D-pad ↑ → ↓ ← | Presets 1–4 |
| △ ○ ✕ □ | Presets 5–8 |
| L1 / R1 | Previous / next camera |
| Double-tap L3 | **Cut** the selected camera to air, both M/Es |
| Double-tap R3 | **Dissolve** the selected camera to air, both M/Es |

All buttons can be reassigned on the main page: click **Assign**, then press a controller button.

> ⚠️ Double-tapping L3 or R3 changes what's on air. Try it when you're not live first.

## Settings and files

| File | What it holds | In git? |
|---|---|---|
| `ptz_config.json` | Cameras, ATEM IP, buttons, speeds, aux (created by the app) | No |
| `ptz_local.json` | Settings-page password and default camera login (owner-only permissions) | No |

### Forgot the settings-page password?

1. Close PTZ Pad.
2. Near the top of `ptz_pad.py`, set `RESET_WEB_PASSWORD = "newpassword"` and save.
3. Start PTZ Pad once. It says the password was reset.
4. Put the line back to `RESET_WEB_PASSWORD = ""`.

## Troubleshooting

- **Controller does nothing:** allow Input Monitoring for Terminal/Python in System Settings → Privacy & Security, restart PTZ Pad, and close other apps using the controller.
- **No light bar or rumble over Bluetooth:** run Test Controller. If it still fails, power-cycle the controller by holding PS for 10 s.
- **Camera "Offline":** check its IP on the Configuration page, and that this computer can reach it.
- **"ATEM not reachable":** check the ATEM IP on the Configuration page.
- **Settings page won't open:** something else may be using the port. Run `lsof -i :8765`, or change the port on the Configuration page.
- **"PTZ Pad isn't set up":** run Setup.command again. Homebrew sometimes removes Python versions it thinks are unused; Setup reinstalls it.

## License

MIT. See [LICENSE](LICENSE).
