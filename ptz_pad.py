import os, sys, json, time, threading, secrets
os.environ["SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS"] = "1"
# Over Bluetooth the DualSense starts in a basic mode (buttons/sticks only).
# This tells SDL to switch it to enhanced mode so the light bar and rumble
# work over Bluetooth too (USB always has them). Must be set before pygame.
os.environ["SDL_JOYSTICK_HIDAPI_PS5_RUMBLE"] = "1"
import requests, pygame
from requests.auth import HTTPDigestAuth
from flask import Flask, request, session, redirect, jsonify
import re, math
import PyATEMMax
# Light bar uses pygame-ce's own Joystick.set_led (pysdl2 not needed; loading
# a second copy of SDL alongside pygame's causes macOS class conflicts).

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "ptz_config.json")
# Passwords live only on this computer, in ptz_local.json (never uploaded to
# GitHub). On the first run they are asked for in the Terminal window.
LOCAL_FILE = os.path.join(HERE, "ptz_local.json")

# ===================== FORGOT THE SETTINGS PAGE PASSWORD? =====================
# Type a new password between the quotes, save this file, start PTZ Pad once,
# then put this back to "" (empty) and save again.
RESET_WEB_PASSWORD = ""
# ==============================================================================

def save_local():
    with open(LOCAL_FILE, "w") as f:
        json.dump(LOCAL, f, indent=2)
    os.chmod(LOCAL_FILE, 0o600)  # readable by this user only

def load_local():
    if os.path.exists(LOCAL_FILE):
        with open(LOCAL_FILE) as f:
            return json.load(f)
    if not sys.stdin.isatty():
        sys.exit("ptz_local.json is missing. Run PTZ Pad once from Terminal "
                 "(double-click Start PTZ Pad.command) to set the passwords.")
    import getpass
    print("\nFirst run on this computer: set the passwords.")
    print("They are saved only on this computer, in ptz_local.json.\n")
    loc = {"web_password": getpass.getpass("Settings page password: "),
           "camera_user": input("Camera login user [admin]: ").strip() or "admin",
           "camera_password": getpass.getpass("Camera password: ")}
    with open(LOCAL_FILE, "w") as f:
        json.dump(loc, f, indent=2)
    os.chmod(LOCAL_FILE, 0o600)  # readable by this user only
    print("Saved.\n")
    return loc

LOCAL = load_local()
if RESET_WEB_PASSWORD:
    LOCAL["web_password"] = RESET_WEB_PASSWORD
    save_local()
    print("\n*** Settings page password was RESET from the source code. ***")
    print("*** Now set RESET_WEB_PASSWORD back to \"\" in ptz_pad.py.  ***\n")

LABELS = {"cam_prev": "Previous camera", "cam_next": "Next camera",
          "oneshot_af": "One-shot AF", "focus_toggle": "Auto/manual focus",
          **{f"preset{i}": f"Preset {i}" for i in range(1, 9)}}
TAKE_LABELS = {"take_cut": "Cut to air, both M/Es (double-tap)",
               "take_auto": "Dissolve to air, both M/Es (double-tap)"}
BTN_NAMES = {0: "Cross", 1: "Circle", 2: "Square", 3: "Triangle", 4: "Create",
             5: "PS", 6: "Options", 7: "L3", 8: "R3", 9: "L1", 10: "R1",
             11: "D-pad up", 12: "D-pad down", 13: "D-pad left",
             14: "D-pad right", 15: "Touchpad"}

DEFAULT = {
    "cameras": [{"name": f"PTZ{i}", "ip": f"192.168.10.1{i}",
                 "user": LOCAL.get("camera_user", "admin"),
                 "password": LOCAL.get("camera_password", ""), "input": i}
                for i in (1, 2, 3)],
    "atem_ip": "192.168.10.240",
    "buttons": {"cam_prev": 9, "cam_next": 10, "oneshot_af": 8, "focus_toggle": 15,
                "preset1": 11, "preset2": 14, "preset3": 12, "preset4": 13,
                "preset5": 3, "preset6": 1, "preset7": 0, "preset8": 2},
    # pan/tilt = left stick, pan2/tilt2 = right stick (slow)
    "axes": {"pan": 0, "tilt": 1, "pan2": 2, "tilt2": 3,
             "zoom_out": 4, "zoom_in": 5},
    "pt_max": 6000, "preset_speed": 60, "deadzone": 0.12,
    # Preset recall speed (1-100) when the selected camera is on program
    "live_preset_speed": 15,
    # Double-tap these to take the selected camera to air on both M/Es:
    # L3 (button 7) = CUT, R3 (button 8) = AUTO (dissolve)
    "take_buttons": {"cut": 7, "auto": 8},
    # Max seconds between the two taps of a take double-tap
    "double_tap": 0.35,
    # Settings page port (takes effect next time PTZ Pad starts)
    "web_port": 8765,
    # Right stick (slow) pan/tilt top speed; left stick uses pt_max
    "slow_max": 1500,
    # Double-tap R2/L2 zooms all the way in/out at this speed (1-15)
    "dt_zoom_speed": 10,
    # Double-press-and-hold R2/L2 = slow zoom at this fixed speed (1-15)
    "slow_zoom_speed": 3,
    # Touchpad slide (minor adjustment) pan/tilt top speed
    "touch_max": 300,
    # Top zoom speed sent to ANY camera in high speed (0-127) mode, so all
    # cameras match. Lower it if one camera can't reach 127 (some settings cap it).
    "zoom_speed_cap": 127,
    # Route the selected camera to this ATEM aux when switching cameras
    "aux": {"enabled": False, "number": 1},
}

lock = threading.Lock()
state = {"cur": 0, "learning": None, "online": {}, "focus_auto": True,
         "tally": {}, "zoom_limit": False, "slow": False,
         "auto_zoom": None, "zoom_hold": False, "touch_adj": False,
         "zoom_ramp": {}}
PAD = None
COLORS = {"red": (255, 0, 0), "yellow": (255, 150, 0), "blue": (0, 80, 255),
          "green": (0, 255, 0), "off": (0, 0, 0)}

def load():
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE) as f:
            saved = json.load(f)
        merged = {**json.loads(json.dumps(DEFAULT)), **saved}
        # New default buttons get added unless their button is already taken
        btns = dict(saved.get("buttons", {}))
        for k, v in DEFAULT["buttons"].items():
            if k not in btns:
                btns[k] = None if v in btns.values() else v
        # Drop actions that no longer exist (e.g. old "slow_hold")
        merged["buttons"] = {k: v for k, v in btns.items() if k in LABELS}
        merged["axes"] = {**DEFAULT["axes"], **saved.get("axes", {})}
        merged["take_buttons"] = {**DEFAULT["take_buttons"],
                                  **saved.get("take_buttons", {})}
        merged["aux"] = {**DEFAULT["aux"], **saved.get("aux", {})}
        merged["axes"].pop("focus", None)
        merged.pop("slow_pct", None)
        # A settings file copied from another computer has no passwords:
        # fill blanks from this computer's ptz_local.json
        for cam in merged.get("cameras", []):
            if not cam.get("password"):
                cam["password"] = LOCAL.get("camera_password", "")
            if not cam.get("user"):
                cam["user"] = LOCAL.get("camera_user", "admin")
        return merged
    return json.loads(json.dumps(DEFAULT))

cfg = load()

def save():
    with open(CONFIG_FILE, "w") as f:
        json.dump(cfg, f, indent=2)

save()

# ---------- camera commands ----------
http = requests.Session()

def cam_get(cam, path, params=None):
    url = f"http://{cam['ip']}/-wvhttp-01-/{path}"
    return http.get(url, params=params, timeout=1,
                    auth=HTTPDigestAuth(cam["user"], cam["password"]))

# All camera commands go through ONE sender thread, so they arrive in order.
# Commands with a "kind" (pan/tilt, zoom) are coalesced: if a newer one of
# the same kind arrives before the old one was sent, only the newest is sent.
# (Each command can take ~50 ms over a VPN/remote link; the stick loop runs every 20 ms.)
send_cv = threading.Condition()
pending = []  # [kind, cam, params]
last_sent = {}  # (kind, ip) -> params

def send(params, kind=None):
    with lock:
        if not cfg["cameras"]:
            return
        cam = dict(cfg["cameras"][state["cur"] % len(cfg["cameras"])])
    with send_cv:
        if kind:
            for item in pending:
                if item[0] == kind and item[1]["ip"] == cam["ip"]:
                    item[2] = params
                    break
            else:
                pending.append([kind, cam, params])
        else:
            pending.append([None, cam, params])
        send_cv.notify()

def send_worker():
    while True:
        with send_cv:
            while not pending:
                send_cv.wait()
            kind, cam, params = pending.pop(0)
            # Skip a move that's identical to the last one sent to this camera
            key = (kind, cam["ip"])
            if kind and last_sent.get(key) == params:
                continue
            # A stop / preset etc. resets what the camera is doing, and a
            # failed send must not be skipped as a "duplicate" next time.
            for k in [k for k in last_sent if k[1] == cam["ip"]]:
                if not kind or k == key:
                    del last_sent[k]
        try:
            r = cam_get(cam, "control.cgi", scale_zoom(cam, params))
            if r.status_code != 200:
                print(cam["name"], "error", r.status_code)
            elif kind:
                with send_cv:
                    last_sent[key] = params
        except requests.RequestException as e:
            print(cam["name"], "send failed:", e)

def status_loop():
    while True:
        with lock:
            cams = [dict(c) for c in cfg["cameras"]]
        result = {}
        for i, c in enumerate(cams):
            try:
                r = cam_get(c, "info.cgi")
                result[i] = r.status_code == 200
                # Cameras can use different zoom speed scales (0-15, or 0-127
                # with Canon's fine speed mode). Remember each camera's max.
                m = re.search(r"^c\.1\.zoom\.speed\.max:=(\d+)\s*$", r.text, re.M)
                if m:
                    zoom_speed_max[c["ip"]] = int(m.group(1))
            except requests.RequestException:
                result[i] = False
        state["online"] = result
        time.sleep(5)

# Zoom speeds are worked out on a 0-15 scale; convert to each camera's own
# range before sending, so the same squeeze = the same speed on every camera.
zoom_speed_max = {}  # ip -> camera's c.1.zoom.speed.max

def scale_zoom(cam, params):
    """Normal mode cameras use 0-15. With Canon's high speed control on, the
    scale is 0-127, but some settings (e.g. Powered IS) cap the top lower
    (one camera reported 85). Use the same 0-127 scale on every fine-mode camera
    and clamp to its cap, so speeds match camera to camera."""
    if "c.1.zoom.speed.dir" not in params:
        return params
    cap = zoom_speed_max.get(cam["ip"], 15)
    if cap <= 15:
        return params
    cap = min(cap, cfg.get("zoom_speed_cap", 127))  # keep all cameras matched
    p = dict(params)
    # Spread the 0-15 range over 0-cap so the whole trigger squeeze is usable
    p["c.1.zoom.speed.dir"] = min(cap, max(1, round(params["c.1.zoom.speed.dir"] * cap / 15)))
    return p

# ---------- ATEM tally ----------
# Red = program on both M/Es, yellow = program on one, green = preview
ATEM = None

def route_aux():
    """Send the selected camera's ATEM input to the chosen aux (if enabled)."""
    with lock:
        aux = dict(cfg["aux"])
        if not aux.get("enabled") or not cfg["cameras"]:
            return
        i = state["cur"] % len(cfg["cameras"])
        cam = cfg["cameras"][i]
        inp = int(cam.get("input", i + 1))
    if ATEM is None or not ATEM.switcherAlive:
        print("Aux: ATEM not connected, not routed")
        return
    try:
        ATEM.setAuxSourceInput(int(aux["number"]) - 1, inp)
        print(f"Aux {aux['number']}: {cam['name']} (input {inp})")
    except Exception as e:
        print("Aux:", e)

def tally_loop():
    global ATEM
    atem = ATEM = PyATEMMax.ATEMMax()
    cur_ip = None
    while True:
        try:
            # ATEM IP changed on the config page: drop the old connection
            if cur_ip and cfg["atem_ip"] != cur_ip:
                print("ATEM IP changed to", cfg["atem_ip"], "- reconnecting")
                try:
                    atem.disconnect()
                except Exception:
                    pass
                atem = ATEM = PyATEMMax.ATEMMax()
                cur_ip = None
                state["tally"] = {}
            # PyATEMMax never sets .connected (full handshake) with this
            # Constellation's firmware, but state data does arrive, so go by
            # switcherAlive and wait a moment for the state dump.
            if not atem.switcherAlive:
                ip = cfg["atem_ip"]
                state["atem"] = f"connecting to {ip}..."
                atem.connect(ip)
                if not atem.waitForConnection(timeout=15,
                                              waitForFullHandshake=False):
                    print("ATEM not reachable")
                    state["atem"] = f"not reachable at {ip}"
                    atem.disconnect()
                    time.sleep(3)
                    continue
                time.sleep(3)
                cur_ip = ip
                print("ATEM connected:", atem.atemModel)
                state["atem"] = f"connected: {atem.atemModel} ({ip})"
            src = lambda s: int(getattr(s.videoSource, "value", s.videoSource))
            pgm = [src(atem.programInput[m]) for m in (0, 1)]
            pvw = [src(atem.previewInput[m]) for m in (0, 1)]
            with lock:
                cams = list(enumerate(cfg["cameras"]))
            t = {}
            for i, c in cams:
                inp = int(c.get("input", i + 1))
                live = pgm.count(inp)
                t[i] = ("red" if live == 2 else "yellow" if live == 1
                        else "green" if inp in pvw else "off")
            state["tally"] = t
        except Exception as e:
            print("ATEM:", e)
            time.sleep(2)
        time.sleep(0.1)

# ---------- light bar + rumble ----------
def set_led(color, level=1.0):
    try:
        if PAD:
            PAD.set_led(tuple(int(c * level) for c in COLORS[color]))
    except Exception as e:
        print("LED:", e)

def buzz(times, length=150, gap=0.35, strength=0.7):
    # Camera switch: N buzzes of 150 ms at 70%. Crash zoom done: 2 x 130 ms at 100%.
    def go():
        for _ in range(times):
            try:
                PAD.rumble(strength, strength, length)
            except Exception:
                return
            time.sleep(gap)
    if PAD:
        threading.Thread(target=go, daemon=True).start()

# ---------- zoom limit ----------
def zoom_pos():
    with lock:
        if not cfg["cameras"]:
            return None
        cam = dict(cfg["cameras"][state["cur"] % len(cfg["cameras"])])
    try:
        # Camera replies with lines like "c.1.zoom:=756"
        txt = cam_get(cam, "info.cgi", {"item": "c.1.zoom"}).text
        m = re.search(r"^c\.1\.zoom:=(-?\d+)\s*$", txt, re.M)
        return int(m.group(1)) if m else None
    except requests.RequestException:
        return None

def zoom_watch():
    # If the trigger is held but zoom position stops changing, we hit the end
    prev, still = None, 0
    while True:
        if last.get("zoom", ("stop",))[0] != "stop":
            pos = zoom_pos()
            still = still + 1 if pos is not None and pos == prev else 0
            prev = pos
            az = state["auto_zoom"]
            if az and az["mode"] not in ("full", "slowall"):
                # Slow zoom is held like a trigger: rumble at the end as usual
                state["zoom_limit"] = (az["mode"] == "hold" and still >= 2
                                       and time.time() - az["t"] > 0.8)
            elif az:
                # Crash (2 presses) or slow-all-the-way (3 presses) zoom
                # reached the end: no continuous rumble, two pulses = done
                state["zoom_limit"] = False
                if still >= 2 and time.time() - az["t"] > 0.8:
                    print("Zoom all the way: reached the end")
                    # Full strength (max); length gives the motors time to spin up
                    buzz(2, length=130, gap=0.25, strength=1.0)
                    state["auto_zoom"] = None
                    state["zoom_hold"] = True
                    last["zoom"] = ("stop", 0)
            else:
                state["zoom_limit"] = still >= 2
        else:
            prev, still = None, 0
            state["zoom_limit"] = False
        time.sleep(0.2)

# ---------- controller ----------
last = {}
def changed(key, val):
    if last.get(key) == val:
        return False
    last[key] = val
    return True

engaged, smooth = {}, {}
def axis(name, v):
    """Dead zone with hysteresis: must pass deadzone+0.04 to start moving,
    and drop below deadzone-0.04 to stop, so it can't flicker at the edge.
    Output is rescaled so speed starts near 0 at the edge. Range -1..1."""
    dzv = cfg["deadzone"]
    on, off = dzv + 0.04, max(dzv - 0.04, 0.02)
    if engaged.get(name):
        engaged[name] = abs(v) > off   # let go -> stops immediately
    else:
        engaged[name] = abs(v) > on
    if not engaged[name]:
        smooth.pop(name, None)
        return 0.0
    # Light smoothing (~50 ms) so thumb wobble doesn't jitter the speed
    s = smooth[name] = v if name not in smooth else smooth[name] * 0.7 + v * 0.3
    a = abs(s)
    return max(min((a - off) / (1 - off), 1.0), 0.001) * (1 if s > 0 else -1)

levels = {}
def speed(name, v, top):
    """Squared curve, 16 steps, so small stick changes don't flood commands.
    A step only changes once the stick clearly moves past it, so a little
    thumb wobble while holding a move doesn't make the speed flip back and forth."""
    if not v:
        levels.pop(name, None)
        return 0
    raw = v * v * 16
    lvl = levels.get(name)
    if lvl is None or abs(raw - lvl) > 0.8:
        lvl = max(1, min(16, round(raw)))
    levels[name] = lvl
    return max(10, int(top * lvl / 16))

taps = {}
def double_tap(name, v):
    """True on the 2nd squeeze of two quick squeezes (each squeeze short,
    gap between them short)."""
    t = taps.setdefault(name, {"down": False, "down_at": 0, "up_at": 0, "short": False})
    now = time.time()
    # Low thresholds so the 2nd squeeze is recognised the moment it starts
    # (otherwise it briefly runs as a normal zoom before switching to slow).
    if not t["down"] and v > 0.08:
        t["down"] = True
        hit = t["short"] and now - t["up_at"] < 0.35
        t["down_at"], t["short"] = now, False
        return name if hit else None
    if t["down"] and v < 0.04:
        t["down"], t["up_at"] = False, now
        t["short"] = now - t["down_at"] < 0.35
    return None

def stop_all():
    state["auto_zoom"] = None
    with send_cv:  # drop any queued moves; the stop replaces them
        pending[:] = [it for it in pending if it[0] not in ("pt", "zoom")]
    send({"c.1.pan": "stop", "c.1.tilt": "stop", "c.1.zoom": "stop",
          "c.1.focus.action": "stop"})
    last.clear()

def select(i):
    stop_all()
    with lock:
        state["cur"] = i % max(len(cfg["cameras"]), 1)
    print("Camera:", cfg["cameras"][state["cur"]]["name"])
    buzz(state["cur"] + 1)
    route_aux()

def focus_mode():
    with lock:
        if not cfg["cameras"]:
            return None
        cam = dict(cfg["cameras"][state["cur"] % len(cfg["cameras"])])
    try:
        txt = cam_get(cam, "info.cgi", {"item": "c.1.focus"}).text
        m = re.search(r"^c\.1\.focus:=(\w+)\s*$", txt, re.M)
        return m.group(1) if m else None
    except requests.RequestException:
        return None

def on_button(b):
    with lock:
        if state["learning"]:
            act = state["learning"]
            if act in TAKE_LABELS:
                # Double-tap actions: separate from single-press actions, so
                # one button can have both (e.g. R3 = AF, double-tap = dissolve)
                tb = cfg["take_buttons"]
                for k in list(tb):
                    if tb[k] == b:
                        tb[k] = None
                tb[act[5:]] = b              # "take_cut" -> "cut"
            else:
                for k, v in cfg["buttons"].items():
                    if v == b:
                        cfg["buttons"][k] = None
                cfg["buttons"][act] = b
            state["learning"] = None
            save()
            return
        action = next((k for k, v in cfg["buttons"].items() if v == b), None)
    if action == "cam_prev":
        select(state["cur"] - 1)
    elif action == "cam_next":
        select(state["cur"] + 1)
    elif action == "oneshot_af":
        send({"c.1.focus.action": "one_shot"})
    elif action == "focus_toggle":
        # Ask the camera which mode it's really in, then flip it
        mode = focus_mode()
        if mode is not None:
            state["focus_auto"] = mode == "auto"
        state["focus_auto"] = not state["focus_auto"]
        print("Focus:", "auto" if state["focus_auto"] else "manual")
        send({"c.1.focus": "auto" if state["focus_auto"] else "manual"})
    elif action and action.startswith("preset"):
        # Safety: if this camera is on program, recall presets slowly
        live = is_live()
        spd = cfg["live_preset_speed"] if live else cfg["preset_speed"]
        print(f"Preset {action[6:]}" + (f" (camera LIVE: slow speed {spd})" if live else ""))
        send({"p": int(action[6:]), "p.ptzspeed": spd})

def is_live():
    """Selected camera is on program on either M/E (tally red or yellow)."""
    return state["tally"].get(state["cur"]) in ("red", "yellow")

def vsrc(s):
    return int(getattr(s.videoSource, "value", s.videoSource))

def take(kind):
    """Put the selected camera on preview on both M/Es, then CUT or AUTO
    (dissolve, using the switcher's current transition) on both M/Es."""
    with lock:
        if not cfg["cameras"]:
            return
        i = state["cur"] % len(cfg["cameras"])
        cam = cfg["cameras"][i]
        inp = int(cam.get("input", i + 1))
    if ATEM is None or not ATEM.switcherAlive:
        print("Take: ATEM not connected, nothing sent")
        return
    def go():
        try:
            for m in (0, 1):
                ATEM.setPreviewInputVideoSource(m, inp)
            # Only take once the switcher confirms the camera is on preview
            # on both M/Es, so we never cut the wrong source to air.
            t0 = time.time()
            while not all(vsrc(ATEM.previewInput[m]) == inp for m in (0, 1)):
                if time.time() - t0 > 0.8:
                    print("Take cancelled: switcher didn't confirm preview")
                    return
                time.sleep(0.02)
            for m in (0, 1):
                (ATEM.execCutME if kind == "cut" else ATEM.execAutoME)(m)
            print(("CUT" if kind == "cut" else "AUTO (dissolve)"),
                  f"{cam['name']} on both M/Es")
            buzz(1, length=250, gap=0.3, strength=1.0)  # one firm buzz
        except Exception as e:
            print("Take failed:", e)
    threading.Thread(target=go, daemon=True).start()

take_tap = {}             # button -> time of its last press (take double-tap)

TOUCHPAD_BTN = 15
touch = {"down": False, "x": 0, "y": 0, "t": 0, "vx": 0.0, "vy": 0.0,
         "dist": 0.0, "slid": False, "last_move": 0}

def touch_event(ev):
    """Track finger on the DualSense touchpad (x, y are 0..1, y grows downward)."""
    if getattr(ev, "finger", 0) != 0:
        return
    now = time.time()
    if ev.type == pygame.CONTROLLERTOUCHPADDOWN:
        touch.update(down=True, x=ev.x, y=ev.y, t=now, vx=0.0, vy=0.0,
                     dist=0.0, slid=False, last_move=now)
    elif ev.type == pygame.CONTROLLERTOUCHPADMOTION and touch["down"]:
        dt = max(now - touch["t"], 0.005)
        dx, dy = ev.x - touch["x"], ev.y - touch["y"]
        # Smoothed finger velocity, in touchpad-widths per second
        touch["vx"] = touch["vx"] * 0.5 + (dx / dt) * 0.5
        touch["vy"] = touch["vy"] * 0.5 + (dy / dt) * 0.5
        touch["dist"] += abs(dx) + abs(dy)
        if touch["dist"] > 0.03:
            touch["slid"] = True
        touch.update(x=ev.x, y=ev.y, t=now, last_move=now)
    elif ev.type == pygame.CONTROLLERTOUCHPADUP:
        touch.update(down=False, vx=0.0, vy=0.0)

def touch_move():
    """Pan/tilt from the finger: moves only while the finger is moving.
    Returns (pan, tilt, pan_speed, tilt_speed) or None if not adjusting."""
    if not (touch["down"] and touch["slid"]):
        return None
    if time.time() - touch["last_move"] > 0.08:   # finger stopped
        touch["vx"] = touch["vy"] = 0.0
    vx, vy = touch["vx"], -touch["vy"]           # finger up = tilt up
    # Ignore the smaller direction if it's tiny, so a sideways slide doesn't drift
    if abs(vy) < 0.35 * abs(vx): vy = 0.0
    if abs(vx) < 0.35 * abs(vy): vx = 0.0
    top = cfg["touch_max"]
    def spd(v):
        if abs(v) < 0.05:
            return 0
        # A slide of ~1 pad-width per second = top speed; 8 steps
        lvl = max(1, min(8, round(abs(v) * 8)))
        return max(10, int(top * lvl / 8))
    ps, ts = spd(vx), spd(vy)
    pan = ("right" if vx > 0 else "left") if ps else "stop"
    tilt = ("up" if vy > 0 else "down") if ts else "stop"
    return pan, tilt, ps, ts

def pad_loop():
    global PAD
    pygame.init()
    pygame.joystick.init()
    from pygame._sdl2 import controller as sdl_ctrl
    sdl_ctrl.init()
    pad = ctrl = None
    while True:
        if pad is None and pygame.joystick.get_count() > 0:
            pad = pygame.joystick.Joystick(0)
            pad.init()
            g = pad.get_guid()
            conn = {"0300": "USB", "0500": "Bluetooth"}.get(g[:4], "unknown")
            print("Controller:", pad.get_name(), f"({conn})")
            PAD = pad
            try:  # game-controller mode gives us touchpad finger position
                ctrl = sdl_ctrl.Controller(0)
            except Exception as e:
                print("Touchpad finger tracking not available:", e)
        for ev in pygame.event.get():
            if ev.type == pygame.JOYBUTTONDOWN:
                # Touchpad click acts on release, and only if the finger didn't slide
                if ev.button == TOUCHPAD_BTN and not state["learning"]:
                    continue
                # Double-tap L3 = CUT, double-tap R3 = AUTO (take the selected
                # camera to air on both M/Es). A single press still does that
                # button's normal job (R3 = one-shot AF); the 2nd tap doesn't.
                tb = cfg["take_buttons"]
                kind = None if state["learning"] else (
                    "cut" if ev.button == tb.get("cut") else
                    "auto" if ev.button == tb.get("auto") else None)
                if kind:
                    now, lt = time.time(), take_tap.get(ev.button)
                    if lt and now - lt < cfg["double_tap"]:
                        take_tap.pop(ev.button, None)
                        take(kind)
                        continue
                    take_tap[ev.button] = now
                on_button(ev.button)
            elif ev.type == pygame.JOYBUTTONUP:
                if ev.button == TOUCHPAD_BTN and not state["learning"]:
                    if touch["slid"]:
                        print("Touchpad click ignored (finger slid)")
                    else:
                        on_button(ev.button)
            elif ev.type in (pygame.CONTROLLERTOUCHPADDOWN,
                             pygame.CONTROLLERTOUCHPADMOTION,
                             pygame.CONTROLLERTOUCHPADUP):
                touch_event(ev)
            elif ev.type == pygame.JOYDEVICEREMOVED:
                pad = ctrl = None
                touch["down"] = False
                stop_all()
        if pad is None:
            time.sleep(0.5)
            continue
        ax = cfg["axes"]

        # Left stick = normal pan/tilt (top speed pt_max).
        # Right stick = slow pan/tilt (top speed slow_max).
        # If both are pushed, the left stick wins.
        x, y = axis("pan", pad.get_axis(ax["pan"])), axis("tilt", pad.get_axis(ax["tilt"]))
        x2, y2 = axis("pan2", pad.get_axis(ax["pan2"])), axis("tilt2", pad.get_axis(ax["tilt2"]))
        slow = False
        if not (x or y):
            x, y, slow = x2, y2, bool(x2 or y2)
        ptmax = cfg["slow_max"] if slow else cfg["pt_max"]
        state["slow"] = slow

        pan = ("right" if x > 0 else "left") if x else "stop"
        tilt = ("down" if y > 0 else "up") if y else "stop"
        ps, ts = speed("pan", x, ptmax), speed("tilt", y, ptmax)
        # Touchpad minor adjustments (only when both sticks are centered)
        tm = touch_move() if not (x or y) else None
        state["touch_adj"] = tm is not None
        if tm:
            pan, tilt, ps, ts = tm
        if changed("pt", (pan, tilt, ps, ts)):
            p = {"c.1.pan": pan, "c.1.tilt": tilt}
            if ps: p["c.1.pan.speed"] = ps
            if ts: p["c.1.tilt.speed"] = ts
            send(p, kind="pt")

        zi = (pad.get_axis(ax["zoom_in"]) + 1) / 2
        zo = (pad.get_axis(ax["zoom_out"]) + 1) / 2

        # Multi-press on R2 (in) / L2 (out):
        #  - 2 quick presses             -> crash zoom all the way
        #  - 3 quick presses             -> slow zoom all the way
        #  - 2nd press held              -> slow zoom while held
        # Slow zoom starts the moment the 2nd press begins, so nothing ever
        # jumps. After a quick 2nd release we wait ~0.35 s (still zooming
        # slowly) for a 3rd press; if none comes it speeds up to the crash.
        d = double_tap("tele", zi) or double_tap("wide", zo)
        if d and not state["auto_zoom"]:
            state["auto_zoom"] = {"dir": d, "armed": False, "t": time.time(),
                                  "mode": "pending"}
            last["zoom"] = ("auto", d)
            send({"c.1.zoom": d, "c.1.zoom.speed.dir": cfg["slow_zoom_speed"]},
                 kind="zoom")
        az = state["auto_zoom"]
        touching = zi > 0.05 or zo > 0.05
        same = (zi if az and az["dir"] == "tele" else zo) > 0.05
        if az:
            way = "in" if az["dir"] == "tele" else "out"
            if not az["armed"]:
                held = time.time() - az["t"]
                if az["mode"] == "pending":            # 2nd press in progress
                    if touching and held > 0.35:
                        az["mode"] = "hold"
                        print("Slow zoom", way, "(held)")
                    elif not touching:
                        az.update(mode="wait3", t=time.time())
                elif az["mode"] == "hold" and not touching:
                    print("Slow zoom stopped")         # let go = stop
                    state["auto_zoom"] = None
                    last["zoom"] = ("stop", 0)
                    send({"c.1.zoom": "stop"}, kind="zoom")
                elif az["mode"] == "wait3":
                    if same:                           # 3rd press
                        print("Triple press: slow zoom all the way", way)
                        az.update(mode="slowall", t=time.time())
                    elif touching:                     # other trigger = stop
                        print("Zoom stopped")
                        state["auto_zoom"] = None
                        state["zoom_hold"] = True
                        last["zoom"] = ("stop", 0)
                        send({"c.1.zoom": "stop"}, kind="zoom")
                    elif held > 0.35:                  # no 3rd press: crash
                        print("Crash zoom all the way", way)
                        az.update(mode="full", armed=True, t=time.time())
                        send({"c.1.zoom": az["dir"],
                              "c.1.zoom.speed.dir": cfg["dt_zoom_speed"]},
                             kind="zoom")
                elif az["mode"] == "slowall" and not touching:
                    az["armed"] = True                 # 3rd press released
            elif touching:                    # any trigger touch = stop
                print("Double-tap zoom stopped")
                state["auto_zoom"] = None
                state["zoom_hold"] = True
                last["zoom"] = ("stop", 0)
                send({"c.1.zoom": "stop"}, kind="zoom")
        elif state["zoom_hold"]:              # after a stop, wait for release
            state["zoom_hold"] = touching
        else:
            z = ("tele", round(zi * 15)) if zi > 0.05 else \
                ("wide", round(zo * 15)) if zo > 0.05 else ("stop", 0)
            # Soft start: every trigger zoom eases from speed 1 up to the
            # pressure speed over ~0.4 s (smoother on-air, and a quick tap
            # of a double-press barely moves the lens).
            if z[0] != "stop":
                ramp = state["zoom_ramp"]
                if ramp.get("dir") != z[0]:
                    ramp.clear(); ramp.update(dir=z[0], t=time.time())
                e = min((time.time() - ramp["t"]) / 0.4, 1.0)
                cap = 1 + int(14 * e * e)   # gentle at first, full by 0.4 s
                z = (z[0], min(max(z[1], 1), cap))
            else:
                state["zoom_ramp"].clear()
            if changed("zoom", z):
                p = {"c.1.zoom": z[0]}
                if z[0] != "stop": p["c.1.zoom.speed.dir"] = max(z[1], 1)
                send(p, kind="zoom")

        # (Manual focus is no longer on the controller; R3 one-shot AF and
        #  the touchpad auto/manual toggle remain.)

        # Tally colour for the selected camera
        color = state["tally"].get(state["cur"], "off")
        if state["touch_adj"]:
            # Pulse the tally colour (blue if no tally) while adjusting
            base = color if color != "off" else "blue"
            level = 0.15 + 0.85 * (0.5 + 0.5 * math.sin(time.time() * 2 * math.pi * 2))
            level = round(level * 10) / 10
            if changed("led", (base, level)):
                set_led(base, level)
        elif changed("led", color):
            set_led(color)

        # Rumble until the trigger is released once zoom runs out
        if state["zoom_limit"]:
            pad.rumble(1.0, 1.0, 250)
        time.sleep(0.02)

RUN_PORT = cfg["web_port"]   # port the settings page is using this run

# ---------- web page ----------
app = Flask(__name__)
app.secret_key = secrets.token_hex(16)

# Every slider on the main page: key, label, min, max, step, help text.
# The page is drawn from this list and every value is checked against it.
SLIDERS = [
    ("pt_max", "Left stick top speed", 100, 10000, 100, "Normal pan/tilt."),
    ("slow_max", "Right stick top speed", 10, 10000, 10, "Slow pan/tilt for fine moves."),
    ("touch_max", "Touchpad slide top speed", 10, 10000, 10, "Minor adjustments while your finger slides."),
    ("preset_speed", "Preset speed", 1, 100, 1, "Preset recall speed when the camera is NOT live."),
    ("live_preset_speed", "Preset speed when LIVE", 1, 100, 1, "Used automatically while the selected camera is on program."),
    ("dt_zoom_speed", "Crash zoom speed", 1, 15, 1, "2 quick presses on R2/L2 = zoom all the way in/out."),
    ("slow_zoom_speed", "Slow zoom speed", 1, 15, 1, "3 presses = slow zoom all the way; 2 presses + hold = slow zoom while held."),
    ("zoom_speed_cap", "Zoom speed cap", 15, 127, 1, "Top zoom speed for cameras in high-speed mode (0-127). Keeps all cameras matched."),
    ("deadzone", "Stick dead zone", 0.02, 0.40, 0.01, "How far a stick must move before the camera moves."),
    ("double_tap", "Take double-tap time (s)", 0.20, 0.60, 0.05, "Max time between the two taps for Cut / Dissolve."),
]
SLIDER_KEYS = {s[0]: s for s in SLIDERS}
HOST_RE = re.compile(r"^[A-Za-z0-9.\-]{1,253}$")   # IP address or host name

def public_cfg():
    """Settings for the browser, WITHOUT any passwords."""
    c = json.loads(json.dumps(cfg))
    for cam in c["cameras"]:
        cam["has_password"] = bool(cam.pop("password", ""))
    return c

def bad(msg):
    return jsonify(ok=False, error=msg), 400

@app.before_request
def guard():
    if request.endpoint not in ("login",) and not session.get("ok"):
        if request.path.startswith("/api/"):
            return jsonify(ok=False, error="Not logged in"), 401
        return redirect("/login")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST" and request.form.get("pw") == LOCAL["web_password"]:
        session["ok"] = True
        return redirect("/")
    return ("<!doctype html><meta name=viewport content='width=device-width'>"
            "<body style='font-family:-apple-system,sans-serif;background:#111;color:#eee'>"
            "<form method=post style='margin:60px 16px'><h2>PTZ Pad</h2>"
            "<input type=password name=pw placeholder=Password autofocus "
            "style='background:#222;color:#eee;border:1px solid #444;padding:6px'> "
            "<button>Log in</button></form></body>")

@app.route("/logout")
def logout():
    session.clear()
    return redirect("/login")

@app.route("/api/state")
def api_state():
    with lock:
        return jsonify(cur=state["cur"], learning=state["learning"],
                       slow=state["slow"], online=state["online"],
                       tally=state["tally"], atem=state.get("atem", "starting..."),
                       cfg=public_cfg(), labels=LABELS, take_labels=TAKE_LABELS,
                       names=BTN_NAMES, sliders=SLIDERS,
                       default_user=LOCAL.get("camera_user", "admin"),
                       default_has_pw=bool(LOCAL.get("camera_password")),
                       port_running=RUN_PORT)

@app.post("/api/setting")
def api_setting():
    """Change one slider value: {"key": ..., "value": ...}"""
    key, val = request.json.get("key"), request.json.get("value")
    if key not in SLIDER_KEYS:
        return bad("Unknown setting")
    _, _, lo, hi, step, _ = SLIDER_KEYS[key]
    try:
        v = float(val)
    except (TypeError, ValueError):
        return bad("Not a number")
    v = max(lo, min(hi, v))
    v = round(v, 2) if isinstance(step, float) else int(round(v))
    with lock:
        cfg[key] = v
        save()
    return jsonify(ok=True, value=v)

@app.post("/api/cameras")
def api_cameras():
    """Save the camera list. A blank password keeps the camera's old one."""
    new = request.json.get("cameras", [])
    with lock:
        old = cfg["cameras"]
        out = []
        for c in new:
            name = str(c.get("name", "")).strip() or f"PTZ{len(out) + 1}"
            ip = str(c.get("ip", "")).strip()
            if ip and not HOST_RE.match(ip):
                return bad(f"'{ip}' is not a valid IP address for {name}")
            try:
                inp = int(c.get("input", len(out) + 1))
            except (TypeError, ValueError):
                return bad(f"ATEM input for {name} must be a number")
            user = str(c.get("user", "")).strip() or LOCAL.get("camera_user", "admin")
            pw = c.get("password") or ""
            o = c.get("orig")
            if not pw and isinstance(o, int) and 0 <= o < len(old):
                pw = old[o].get("password", "")
            if not pw and o is None:
                pw = LOCAL.get("camera_password", "")
            out.append({"name": name, "ip": ip, "user": user,
                        "password": pw, "input": inp})
        cfg["cameras"] = out
        state["cur"] %= max(len(out), 1)
        save()
    return jsonify(ok=True)

@app.post("/api/system")
def api_system():
    """ATEM IP, settings page port, default camera login."""
    j = request.json
    with lock:
        if "atem_ip" in j:
            ip = str(j["atem_ip"]).strip()
            if not HOST_RE.match(ip):
                return bad("Not a valid ATEM IP address")
            cfg["atem_ip"] = ip
        if "web_port" in j:
            try:
                port = int(j["web_port"])
            except (TypeError, ValueError):
                return bad("Port must be a number")
            if not 1024 <= port <= 65535:
                return bad("Port must be between 1024 and 65535")
            cfg["web_port"] = port
        save()
        if "default_user" in j:
            LOCAL["camera_user"] = str(j["default_user"]).strip() or "admin"
        if j.get("default_password"):
            LOCAL["camera_password"] = str(j["default_password"])
        save_local()
    return jsonify(ok=True)

@app.post("/api/password")
def api_password():
    j = request.json
    if j.get("current") != LOCAL["web_password"]:
        return bad("Current password is wrong")
    new = str(j.get("new", ""))
    if len(new) < 4:
        return bad("New password must be at least 4 characters")
    if new != j.get("confirm"):
        return bad("New passwords don't match")
    LOCAL["web_password"] = new
    save_local()
    return jsonify(ok=True)

@app.post("/api/aux")
def api_aux():
    with lock:
        try:
            num = max(1, min(12, int(request.json.get("number", 1))))
        except (TypeError, ValueError):
            return bad("Aux must be a number")
        cfg["aux"] = {"enabled": bool(request.json.get("enabled")), "number": num}
        save()
    return jsonify(ok=True)

@app.post("/api/learn")
def api_learn():
    a = request.json.get("action")
    if a is not None and a not in LABELS and a not in TAKE_LABELS:
        return bad("Unknown action")
    state["learning"] = a
    return jsonify(ok=True)

@app.post("/api/unassign")
def api_unassign():
    a = request.json.get("action")
    with lock:
        if a in TAKE_LABELS:
            cfg["take_buttons"][a[5:]] = None
        elif a in LABELS:
            cfg["buttons"][a] = None
        else:
            return bad("Unknown action")
        save()
    return jsonify(ok=True)

@app.post("/api/select")
def api_select():
    select(int(request.json["index"]))
    return jsonify(ok=True)

@app.route("/")
def index():
    return MAIN_PAGE

@app.route("/config")
def config_page():
    return CONFIG_PAGE

STYLE = """<meta name=viewport content='width=device-width,initial-scale=1'>
<style>
:root{color-scheme:dark}
body{font-family:-apple-system,sans-serif;background:#111;color:#eee;margin:0;padding:16px;max-width:900px}
a{color:#6af}h2{margin:0 0 4px}h3{margin:22px 0 8px;border-bottom:1px solid #333;padding-bottom:4px}
nav{display:flex;gap:16px;align-items:center;margin-bottom:8px;flex-wrap:wrap}
table{border-collapse:collapse;width:100%}td,th{padding:6px;border-bottom:1px solid #2a2a2a;text-align:left;vertical-align:middle}
.wrap{overflow-x:auto}
input,select{background:#222;color:#eee;border:1px solid #444;padding:5px;border-radius:4px;font-size:14px}
input[type=text],input[type=password]{width:130px}input.num{width:60px}
button{padding:6px 12px;border-radius:4px;border:1px solid #555;background:#2a2a2a;color:#eee;cursor:pointer}
button.primary{background:#2a5;border-color:#2a5}button.danger{border-color:#a33;color:#f88}
.on{color:#3c3}.off{color:#e44}.live{background:#1f3a24}.learn{color:#fc3}.muted{color:#999;font-size:13px}
.slider{display:grid;grid-template-columns:200px 1fr 70px;gap:10px;align-items:center;padding:6px 0}
.slider input[type=range]{width:100%}.slider .val{text-align:right;font-variant-numeric:tabular-nums}
.slider .muted{grid-column:1/-1;margin-top:-6px}
.tally{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:6px;background:#333}
.t-red{background:#e22}.t-yellow{background:#fa0}.t-green{background:#2c2}
#msg{position:fixed;bottom:16px;left:16px;right:16px;max-width:600px;padding:10px;border-radius:6px;display:none}
.ok{background:#1f3a24}.err{background:#4a1c1c}
@media(max-width:600px){.slider{grid-template-columns:1fr 60px}.slider label{grid-column:1/-1}}
</style>"""

COMMON_JS = """
async function api(p,b){let r=await fetch(p,b?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}:{});
 if(r.status==401){location='/login';return{}}let j=await r.json();if(j.ok===false)flash(j.error,true);return j}
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
let mt;function flash(t,e){msg.textContent=t;msg.className=e?'err':'ok';msg.style.display='block';clearTimeout(mt);mt=setTimeout(()=>msg.style.display='none',e?5000:1500)}
"""

MAIN_PAGE = """<!doctype html><html><head><title>PTZ Pad</title>""" + STYLE + """</head><body>
<nav><h2>PTZ Pad</h2><a href=/config>Configuration</a><a href=/logout>Log out</a></nav>
<div class=muted id=atem></div>
<h3>Cameras</h3><div class=wrap><table id=cams></table></div>
<h3>Speeds <span id=slowTag class=learn></span></h3><div id=sliders></div>
<h3>Aux output</h3>
<p><label><input type=checkbox id=auxOn onchange=saveAux()> Send the selected camera to</label>
<select id=auxNum onchange=saveAux()></select>
<br><span class=muted>Changes the aux only when you switch cameras.</span></p>
<h3>Controller buttons</h3>
<p class=muted>Click Assign, then press the button on the controller. A button used by another action moves to the new one.
Cut/Dissolve are double-taps, so they can share a button with a single-press action (e.g. R3 = one-shot AF, double-tap R3 = Dissolve).</p>
<div class=wrap><table id=btns></table></div>
<div id=msg></div>
<script>""" + COMMON_JS + """
let built=false;
function buildSliders(s){sliders.innerHTML=s.sliders.map(([k,l,lo,hi,st,h])=>`<div class=slider>
<label for=sl_${k}>${esc(l)}</label><input type=range id=sl_${k} min=${lo} max=${hi} step=${st} value="${s.cfg[k]}"
 oninput="vl_${k}.value=this.value" onchange="setv('${k}',this.value)">
<input class="num val" id=vl_${k} value="${s.cfg[k]}" onchange="setv('${k}',this.value)">
<div class=muted>${esc(h)}</div></div>`).join('')}
async function setv(k,v){let r=await api('/api/setting',{key:k,value:v});if(r.ok){document.getElementById('sl_'+k).value=r.value;document.getElementById('vl_'+k).value=r.value;flash('Saved')}}
async function saveAux(){let r=await api('/api/aux',{enabled:auxOn.checked,number:+auxNum.value});if(r.ok)flash('Saved')}
function btnName(s,b){return b==null?'<span class=muted>(none)</span>':esc(s.names[b]||'Button '+b)}
function btnRow(s,a,label,b){let l=s.learning==a;return `<tr><td>${esc(label)}</td><td class="${l?'learn':''}">${l?'Press a button on the controller...':btnName(s,b)}</td>
<td><button onclick="api('/api/learn',{action:${l?'null':"'"+a+"'"}})">${l?'Cancel':'Assign'}</button>
${!l&&b!=null?`<button onclick="api('/api/unassign',{action:'${a}'})">Clear</button>`:''}</td></tr>`}
async function refresh(){let s=await api('/api/state');if(!s.cfg)return;
 if(!built){built=true;buildSliders(s);auxNum.innerHTML=[...Array(12)].map((_,i)=>`<option value=${i+1}>Aux ${i+1}</option>`).join('');
  auxOn.checked=!!s.cfg.aux.enabled;auxNum.value=s.cfg.aux.number}
 atem.textContent='Switcher: '+s.atem;
 slowTag.textContent=s.slow?'RIGHT STICK (SLOW)':'';
 cams.innerHTML='<tr><th></th><th>Camera</th><th>IP</th><th>Tally</th><th>Status</th></tr>'+s.cfg.cameras.map((c,i)=>{let on=s.online[i],t=s.tally[i]||'off';
  return `<tr class="${i==s.cur?'live':''}"><td><button onclick="api('/api/select',{index:${i}})">${i==s.cur?'SELECTED':'Select'}</button></td>
  <td>${esc(c.name)}</td><td>${esc(c.ip)}</td><td><span class="tally t-${t}"></span>${t=='off'?'':esc(t)}</td><td class="${on?'on':'off'}">${on?'Online':'Offline'}</td></tr>`}).join('')
  +(s.cfg.cameras.length?'':'<tr><td colspan=5 class=muted>No cameras yet: add them on the <a href=/config>Configuration</a> page.</td></tr>');
 btns.innerHTML=Object.keys(s.labels).map(a=>btnRow(s,a,s.labels[a],s.cfg.buttons[a])).join('')
  +Object.keys(s.take_labels).map(a=>btnRow(s,a,s.take_labels[a],s.cfg.take_buttons[a.slice(5)])).join('')}
refresh();setInterval(refresh,1000);
</script></body></html>"""

CONFIG_PAGE = """<!doctype html><html><head><title>PTZ Pad Config</title>""" + STYLE + """</head><body>
<nav><h2>Configuration</h2><a href=/>&larr; Main page</a><a href=/logout>Log out</a></nav>
<p class=muted>Everything here is saved on this computer and applies right away (except the port).</p>

<h3>Cameras</h3>
<p class=muted>Passwords are never shown. Leave a password box empty to keep the current one; type to change it.</p>
<div class=wrap><table id=cams></table></div>
<p><button onclick=addCam()>Add camera</button> <button class=primary onclick=saveCams()>Save cameras</button>
<span id=dirty class=learn></span></p>

<h3>Switcher (ATEM)</h3>
<p>ATEM IP <input type=text id=atemIp> <button class=primary onclick="sys({atem_ip:atemIp.value})">Save</button>
<br><span class=muted id=atemSt></span></p>

<h3>Default camera login</h3>
<p class=muted>Used when you add a new camera, and when a settings file copied from another computer has no passwords.</p>
<p>User <input type=text id=defUser> &nbsp; Password <input type=password id=defPw autocomplete=new-password>
<button class=primary onclick="sys({default_user:defUser.value,default_password:defPw.value}).then(()=>defPw.value='')">Save</button>
<br><span class=muted id=defSt></span></p>

<h3>Settings page</h3>
<p>Port <input class=num id=port style="width:80px"> <button class=primary onclick="sys({web_port:+port.value})">Save</button>
<br><span class=muted id=portSt></span></p>
<p><b>Change password</b><br>
<input type=password id=pwCur placeholder="Current" autocomplete=current-password>
<input type=password id=pwNew placeholder="New" autocomplete=new-password>
<input type=password id=pwNew2 placeholder="New again" autocomplete=new-password>
<button class=primary onclick=chgPw()>Change</button>
<br><span class=muted>Forgot it? Set RESET_WEB_PASSWORD near the top of ptz_pad.py (see READ ME FIRST).</span></p>
<div id=msg></div>
<script>""" + COMMON_JS + """
let cams_=[],loaded=false;
function drawCams(s){cams.innerHTML='<tr><th>Name</th><th>IP address</th><th>ATEM input</th><th>User</th><th>Password</th><th>Status</th><th></th></tr>'+
 cams_.map((c,i)=>`<tr><td><input type=text id=n${i} value="${esc(c.name)}" oninput=mark()></td>
 <td><input type=text id=i${i} value="${esc(c.ip)}" placeholder="192.168.10.11" oninput=mark()></td>
 <td><input class=num id=a${i} value="${esc(c.input)}" oninput=mark()></td>
 <td><input type=text id=u${i} value="${esc(c.user)}" oninput=mark()></td>
 <td><input type=password id=p${i} autocomplete=new-password placeholder="${c.orig==null?'(default)':c.has_password?'unchanged':'(none set)'}" oninput=mark()></td>
 <td id=st${i}>${c.orig==null?'<span class=muted>new</span>':'...'}</td>
 <td><button class=danger onclick=delCam(${i})>Remove</button></td></tr>`).join('')}
function readCams(){return cams_.map((c,i)=>({orig:c.orig,has_password:c.has_password,name:document.getElementById('n'+i).value,ip:document.getElementById('i'+i).value,
 input:document.getElementById('a'+i).value,user:document.getElementById('u'+i).value,password:document.getElementById('p'+i).value}))}
function mark(){dirty.textContent='Unsaved changes'}
function addCam(){cams_=readCams();cams_.push({orig:null,name:'PTZ'+(cams_.length+1),ip:'',input:cams_.length+1,user:defUser.value||'admin',has_password:false});drawCams();mark()}
function delCam(i){if(!confirm('Remove '+(document.getElementById('n'+i).value||'this camera')+'?'))return;cams_=readCams();cams_.splice(i,1);drawCams();mark()}
async function saveCams(){let r=await api('/api/cameras',{cameras:readCams()});if(r.ok){flash('Cameras saved');dirty.textContent='';loaded=false;await refresh()}}
async function sys(b){let r=await api('/api/system',b);if(r.ok){flash('Saved');loaded=false;await refresh()}return r}
async function chgPw(){let r=await api('/api/password',{current:pwCur.value,new:pwNew.value,confirm:pwNew2.value});if(r.ok){flash('Password changed');pwCur.value=pwNew.value=pwNew2.value=''}}
async function refresh(){let s=await api('/api/state');if(!s.cfg)return;
 if(!loaded){loaded=true;cams_=s.cfg.cameras.map((c,i)=>({...c,orig:i}));drawCams(s);
  atemIp.value=s.cfg.atem_ip;defUser.value=s.default_user;port.value=s.cfg.web_port;
  defSt.textContent=s.default_has_pw?'A default password is set.':'No default password set.'}
 atemSt.textContent='Status: '+s.atem;
 portSt.textContent=s.cfg.web_port!=s.port_running?`Running on ${s.port_running}; restart PTZ Pad to use ${s.cfg.web_port}.`:`Running on ${s.port_running}.`;
 cams_.forEach((c,i)=>{if(c.orig==null)return;let st=document.getElementById('st'+i);if(!st)return;let on=s.online[c.orig];
  st.textContent=on?'Online':'Offline';st.className=on?'on':'off'})}
refresh();setInterval(refresh,2000);
</script></body></html>"""

if __name__ == "__main__":
    threading.Thread(target=send_worker, daemon=True).start()
    threading.Thread(target=status_loop, daemon=True).start()
    threading.Thread(target=tally_loop, daemon=True).start()
    threading.Thread(target=zoom_watch, daemon=True).start()
    threading.Thread(target=lambda: app.run(host="0.0.0.0", port=RUN_PORT,
                     threaded=True, use_reloader=False), daemon=True).start()
    print(f"Settings page: http://localhost:{RUN_PORT}  (configuration: /config)")
    try:
        pad_loop()
    except KeyboardInterrupt:
        stop_all()
        time.sleep(0.3)
