"""Quick controller check: connection type, light bar colours, and rumble.
Does NOT talk to the cameras or the ATEM. Close PTZ Pad before running."""
import os, time
os.environ["SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS"] = "1"
os.environ["SDL_JOYSTICK_HIDAPI_PS5_RUMBLE"] = "1"   # same setting as PTZ Pad
import pygame

pygame.init()
pygame.joystick.init()
time.sleep(1)
if pygame.joystick.get_count() == 0:
    print("No controller found. Is it on and paired/plugged in?")
    raise SystemExit
pad = pygame.joystick.Joystick(0)
g = pad.get_guid()
conn = {"0300": "USB", "0500": "Bluetooth"}.get(g[:4], "unknown")
print("Controller:", pad.get_name(), "| connection:", conn)

for name, rgb in (("RED", (255, 0, 0)), ("GREEN", (0, 255, 0)),
                  ("BLUE", (0, 80, 255)), ("YELLOW", (255, 150, 0))):
    print("Light bar should be", name)
    pad.set_led(rgb)
    pygame.event.pump()
    time.sleep(1.2)

print("Two strong pulses now...")
for _ in range(2):
    ok = pad.rumble(1.0, 1.0, 130)
    pygame.event.pump()
    time.sleep(0.25)
print("Rumble command accepted by SDL:", ok)
pad.set_led((0, 0, 0))
pygame.event.pump()
time.sleep(0.3)
print("Done. Did you see the 4 colours and feel 2 pulses?")
