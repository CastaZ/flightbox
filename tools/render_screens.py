#!/usr/bin/env python3
"""Render every FlightBox screen to PNG without a display or network.

Use this after any change to check nothing crashes and to look at the result:

    python3 tools/render_screens.py            # writes PNGs to ./shots/
    python3 tools/render_screens.py /tmp/out   # or somewhere else
    python3 tools/render_screens.py --screen 800x480x4   # 7" screen (200x120 LEDs)

It draws fake flights (one per aircraft kind, with and without route/logo),
the radar map, every idle scene in IDLE_SCENES (with and without an error status)
and any sample screens an add-on lists in RENDER_SAMPLES ({name: draw(led, t)}).
Then it prints the average ms per frame.
Exits non-zero if anything raises.
"""
import os
import sys
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
if "--screen" in sys.argv:                 # WxHxPITCH, e.g. 800x480x4
    i = sys.argv.index("--screen")
    os.environ["FLIGHTBOX_SCREEN"] = sys.argv[i + 1]
    del sys.argv[i:i + 2]
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import pygame  # noqa: E402
import flightbox as fb  # noqa: E402

out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    ROOT, "shots" if (fb.GW, fb.GH) == (160, 106) else f"shots_{fb.GW}x{fb.GH}")
os.makedirs(out, exist_ok=True)

pygame.init()
screen = pygame.display.set_mode((fb.SCREEN_W, fb.SCREEN_H))
led = fb.LED()
mask = fb.make_grid_mask()
now = time.time()


def flight(cs, type_code, category, desc, route=True, lat=None, lon=None, track=90):
    return {
        "callsign": cs, "raw_callsign": cs, "reg": "N12345", "type": desc,
        "type_code": type_code, "category": category, "alt": 4500, "gs": 180, "dist": 2.3,
        "hex": cs.lower(), "lat": lat or fb.HOME_LAT + 0.02, "lon": lon or fb.HOME_LON,
        "track": track, "fix_time": now, "trail": [],
        "route": {"airline": "United Airlines", "from_code": "SFO", "from_city": "San Francisco",
                  "to_code": "JFK", "to_city": "New York"} if route else None,
    }


FLIGHTS = [
    flight("UAL117", "B789", "A5", "Boeing 787-9"),                       # heavy, has logo
    flight("SWA1234", "B738", "A3", "Boeing 737-800", lon=fb.HOME_LON + 0.05, track=200),
    flight("SKW5501", "AT76", "A2", "ATR 72-600", lat=fb.HOME_LAT - 0.03),  # turboprop
    flight("N123AB", "C172", "A1", "Cessna 172", route=False, lon=fb.HOME_LON - 0.04),
    flight("N911LA", "AS50", "A7", "AS350 Ecureuil", route=False, lat=fb.HOME_LAT + 0.05),
]

# fake weather, so the idle screens are rendered with it
fb.weather.current = {"temp": 58.4, "code": 2, "day": True, "time": now}

times = {}


def bench(name, fn, frames=45):
    t0 = time.perf_counter()
    for k in range(frames):
        if k == frames - 1:
            led.frame()                   # start the last frame's top layer (text) fresh
        fn(now + k / 15)
    times[name] = (time.perf_counter() - t0) / frames * 1000


def shot(name):
    screen.fill((0, 0, 0))
    w, h = fb.DRAW_W, fb.GH * fb.LED_PITCH
    ox, oy = (fb.SCREEN_W - w) // 2, (fb.SCREEN_H - h) // 2      # centred, like the real screen
    screen.blit(pygame.transform.scale(led.frame(), (w, h)), (ox, oy))
    screen.blit(mask, (ox, oy))
    for fn in getattr(led, "hires", []):
        fn(screen, pygame.Rect(ox, oy, w, h))
    pygame.image.save(screen, os.path.join(out, f"{name}.png"))


pages = len(FLIGHTS) + 1
for i, f in enumerate(FLIGHTS):
    bench(f"card {f['callsign']}", lambda t: fb.draw_flight(led, f, i, pages, t))
    shot(f"card_{i}_{f['callsign']}")
bench("map", lambda t: fb.draw_map(led, FLIGHTS, pages - 1, pages, t))
shot("map")
for name, draw in getattr(fb, "RENDER_SAMPLES", {}).items():   # screens from an add-on
    bench(name, lambda t: draw(led, t))
    shot(name)
for scene in fb.IDLE_SCENES:
    for status in ("ok", "Network error (ConnectTimeout)"):
        bench(f"{scene.__name__}{' +error' if status != 'ok' else ''}",
              lambda t: scene(led, status, t))
        shot(f"{scene.__name__}{'_error' if status != 'ok' else ''}")

def all_weather(t):                       # every weather icon, day and night
    led.clear()
    for k, (code, day) in enumerate(((0, 1), (0, 0), (2, 1), (2, 0), (3, 1), (45, 1), (61, 1),
                                     (71, 1), (95, 1))):
        fb.weather.current = {"temp": 40 + k * 7, "code": code, "day": bool(day), "time": now}
        fb.draw_weather(led, 6 + (k % 3) * 52, 10 + (k // 3) * 30, t=t)
        led.text(fb.weather_kind(code, day)[:9], 6 + (k % 3) * 52, 20 + (k // 3) * 30, fb.DIM)
    fb.weather.current = {"temp": 58.4, "code": 2, "day": True, "time": now}


bench("weather icons", all_weather)
shot("weather_icons")

for name, ms in times.items():
    print(f"{name:36s} {ms:6.2f} ms/frame")
print(f"OK - {len(os.listdir(out))} images in {out}")
