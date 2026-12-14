# FlightBox

A small LED-style display that shows which plane is flying overhead right now
(callsign, airline, route, altitude, speed, distance, aircraft type), a DIY take on
the FlightWall Mini. It runs on a Raspberry Pi with a 7" 800×480 DSI touchscreen
(a 200×120 LED grid). The smaller 3.5" 480×320 SPI touchscreen also works.

- Hardware and install: [docs/pi-setup.md](docs/pi-setup.md)

## Hardware shopping

| Part | Link | Notes |
|---|---|---|
| 7" 800×480 DSI touchscreen | [Amazon](https://a.co/d/0igHlWeK) | Plugs into the Pi's DSI ribbon port; touch works with no driver. Setup: [7" DSI screen](docs/pi-setup.md#7-dsi-screen-pi-3b) |
| Raspberry Pi | [Amazon](https://a.co/d/0i5NdI04) | The 7" setup is tested on a Pi 3B+. Use a 5 V 2.5 A micro-USB supply |
| microSD card | any | 16 GB or larger |

No antenna needed: flight data comes over the internet from the free adsb.fi feed.
Wi-Fi is required, and the box also uses it to set its clock.

**This README is written for developers changing the code.** Read it
fully before editing; the [Invariants](#invariants--do-not-break) section lists the
things that have bitten us before.

---

## Repo layout

```
flightbox.py                  the whole app: one file, no build step
logos/<ICAO>.png              (not in git) airline logos keyed by ICAO airline code, see "Airline logos"
flightbox.local.example.json  template for per-device settings
flightbox.local.json          (git-ignored) real settings on a device, e.g. location
flightbox_personal.py         (optional, not in this repo) add-on, see "Add-ons" below
tools/render_screens.py       headless render of every screen to PNG + timing (use after every change)
tools/run_window.py           run in a window on a PC with live data (--screen 800x480x4 for the 7")
airports.txt                  IATA code -> city, for routes from the Flightradar24 cross-check
tools/make_airports.py        rebuilds airports.txt from OurAirports (public domain)
tools/traffic_survey.py       count local airlines / aircraft types from adsb.lol's daily archive
tools/missing_logos.py        rank the airlines seen without a logo (from the box's missing_logos.json + survey)
docs/pi-setup.md              Pi install (7" DSI or 3.5" SPI screen), driver notes, troubleshooting
```

Runtime dependencies: Python 3.11+, `pygame` (2.x), `requests`. On the Pi they come from
apt (`python3-pygame python3-requests`). Nothing else.

## Quick start (desktop)

```bash
python3 -m venv .venv && .venv/bin/pip install pygame requests
.venv/bin/python tools/render_screens.py --screen 800x480x4                 # 7" screens -> ./shots_200x120/
.venv/bin/python tools/render_screens.py                                     # 3.5" screens -> ./shots/
.venv/bin/python tools/run_window.py --screen 800x480x4 37.7749 -122.4194   # live 7" window at a location
```

### Airline logos

Logos are third-party trademarks, so they aren't distributed in this repo, and the app
works without them (cards then show the callsign full width). To add them, put PNGs
named by ICAO airline code into `logos/`, e.g. from
[sexym0nk3y/airline-logos](https://github.com/sexym0nk3y/airline-logos) (check its terms):

```bash
git clone --depth 1 https://github.com/sexym0nk3y/airline-logos /tmp/airline-logos
mkdir -p logos && cp /tmp/airline-logos/logos/*.png logos/
```

## Architecture

Everything is in `flightbox.py`, in this order:

1. **Config:** UPPER_CASE constants at the top, overridden by `flightbox.local.json` if
   present (`LOCAL_SETTINGS`, applied by `_apply_local_settings()`). JSON lists become
   tuples where the default is a tuple. Settings are applied once at import and again
   after the add-on loads, so add-on settings can be overridden too. Unknown keys are
   reported.
2. **Data: `Feed` thread.** Every `POLL_SECONDS` it calls `fetch_flights()`:
   - adsb.fi `.../lat/{lat}/lon/{lon}/dist/{r}` (free, no key, personal non-commercial
     use, **max 1 req/s**). The parser accepts readsb-style `ac` and dump1090-style
     `aircraft`, so a local receiver only needs `API_URL = "http://localhost:8080/data/aircraft.json"`.
   - Filters: has position, numeric `alt_baro` (not `"ground"`), `MIN_ALT_FT..MAX_ALT_FT`,
     within `RADIUS_NM`. Sorted by distance, nearest `MAX_FLIGHTS` kept.
   - Route/airline per callsign from adsbdb (`lookup_route`), cached in `route_cache`.
     Network failures aren't cached. **adsbdb routes are often stale or wrong:** airlines
     reuse flight numbers, e.g. a JetBlue "LAS→BOS" shown over San Francisco (in one
     sample over SF, 12 of 20). So each poll `route_plausible()` checks the plane's
     position: if origin → plane → destination is a detour of more than
     `ROUTE_MAX_DETOUR` (15 %) of the direct route, and more than `ROUTE_MIN_DETOUR_MI`,
     the route is dropped and only the airline is kept (the card shows `NO ROUTE`).
     `ROUTE_CHECK = False` turns this off.
   - **Flightradar24 cross-check** (`FR24Routes`, `fr24_routes`; **off by default**, turn
     on with `"FR24_ROUTES": true` in `flightbox.local.json`). When a route is missing or
     was dropped, it asks the feed behind flightradar24.com's live map once for the whole
     area, then uses FR24's route for every plane it covered (it wins over adsbdb's,
     which can be wrong even when plausible). Cities come from `airports.txt`
     (`airport_city()`). **Unofficial:** no key and not a supported API, so it may be
     blocked or change any time, and it's against FR24's terms for automated use, so
     it's your call to turn it on. Polite: at most one request per `FR24_MIN_SECONDS` (60 s), only
     when something is missing; routes kept `FR24_KEEP_SECONDS` (3 h), misses
     `FR24_MISS_SECONDS`; any failure is logged, keeps adsbdb's result and backs off
     `FR24_BACKOFF_SECONDS` (15 min).
   - **Regional airlines** (`REGIONAL_AIRLINES`, e.g. SkyWest `SKW`, Republic `RPA`)
     broadcast their own callsign whichever brand they fly for. With the FR24
     cross-check on, its feed's airline field gives the brand (e.g. `UAL` for a SkyWest
     flight sold as United), stored as `route["brand"]`. `airline_code(f)` then picks
     the logo and colour from the brand, and the name comes from `BRAND_NAMES` (e.g.
     "United Express"). The callsign stays as broadcast. A regional with no known brand
     also triggers the FR24 request. Without FR24, cards show the operator (SkyWest).
   - Keeps a per-hex trail (`Feed.trails`, `TRAIL_POINTS`) for the map.
   - `missing_logos.note()` counts each airline flight (once per day) whose card has no
     logo file into `MISSING_LOGO_LOG` (`missing_logos.json`, git-ignored, saved at most
     every `MISSING_LOGO_SAVE_SECONDS`). `tools/missing_logos.py` ranks it.
   - Status string `"ok"` or `"Network error (...)"`, shown on the idle screen only when not ok.
3. **Rendering: simulated LED matrix.** Everything draws onto `LED.surf`, a 160×106
   surface (`GW×GH` = screen / `LED_PITCH` 3). `main` scales it ×3 and overlays the dot
   mask from `make_grid_mask()`.
   - **Screen sizes:** `GW×GH` is 160×106 on the 3.5" 480×320 screen (`LED_PITCH` 3) and
     200×120 on a 7" 800×480 (`LED_PITCH` 4; with `PIXEL_ASPECT` 1.076 for its wide pixels,
     pages are drawn on a 215-column canvas that `LED.frame()` squeezes onto the 200 real
     columns, so pictures aren't stretched. Text, logos and plane sprites skip the squeeze
     (`LED.text`/`LED.blit_top` put them on a full-size top layer); size boxes around text
     with `led.text_width()` and gaps next to text with `cols(n)`, not `len(text) * 6`). Lay screens out from `GW`/`GH` (centre on
     `GW // 2`, anchor bottoms to `GH`), or convert a position from the original
     160×106 design with `fx(x)` / `fy(y)`. Test both: `tools/render_screens.py
     --screen 800x480x4` (→ `shots_200x120/`), `tools/run_window.py --screen 800x480x4`.
   - Text: `LED.text()` with the 5×7 `FONT` (6 px advance; capitals, digits, punctuation,
     plus a `HEART` glyph). `clean()` runs `TEXT_HOOKS`, uppercases, strips accents, turns
     emoji hearts and `<3` into `HEART`, keeps `COLOR_GLYPHS` characters, drops other
     non-ASCII symbols and replaces unknown ASCII with `?`. Text wider than
     `max_w` is cut, or scrolls as a marquee when `scroll_t` is given.
   - Flight card (`draw_flight`): airline logo top-left (`load_logo`: trims padding,
     fits `LOGO_BOX`, lifts dark ink so it shows on black, derives a fallback colour,
     cached), callsign in airline colour (`AIRLINE_COLORS` by ICAO prefix), FROM ─✈─ TO
     with an aircraft sprite from `aircraft_kind()`, stats row, page dots. A wide logo
     (a word mark) may grow past `LOGO_BOX`'s width into the room left of the callsign,
     up to half the screen (`load_logo(code, box)` caches per box). A regional
     airline flying for a bigger one (`flight_brand()`: `OPERATOR_BRANDS`, or
     `route["brand"]` from a route hook) shows that airline's logo and colour, its
     `BRAND_NAMES` line (DELTA CONNECTION) and the operator (SKYWEST) beneath.
   - Aircraft icons: `aircraft_kind()` looks the ICAO type code up in `KIND_PREFIXES`
     (longest matching prefix wins, so `C172` isn't caught by the C-17's `C17`), then
     falls back to the ADS-B category (`CATEGORY_KIND`), then `jet`. Sprites: heavy,
     jumbo (747), superjumbo (A380), jet, regional, rearjet (CRJ/ERJ), bizjet,
     turboprop, twin, small (high wing), lowwing, heli, blimp. `tools/traffic_survey.py`
     shows which types are commonest locally.
   - Radar map (`draw_map`): north-up, 3 rings (outer = `RADIUS_NM`, whose distance is the
     bottom-left label, not the ring spacing), sweep, numbered
     dots with heading and fading trail. Positions are dead-reckoned between polls
     (`_live_position`) so planes glide.
   - Idle scenes: the `IDLE_SCENES` tuple, signature `scene(led, status, t)`. The default
     is `draw_idle_clock` (clock, date, weather, stars and a passing jet).
   - Weather: the `Weather` thread (`weather`, started in `main` if `WEATHER`) polls
     Open-Meteo (free, no key) every `WEATHER_POLL_SECONDS` for temperature + WMO code at
     `HOME_LAT/LON` rounded to 0.1° (~10 km). `draw_weather(led, x, y, align, t, scale=1)`
     draws a 9×7 pixel icon (`WEATHER_ICONS`, 2 frames, via `weather_kind()`) and "58F"
     (°F, or °C with `USE_METRIC`); it draws nothing and returns 0 when there's no fresh
     data (`WEATHER_MAX_AGE`). Scenes call it where they have room.
4. **Add-ons:** see below.
5. **`main` loop:** 15 fps. Each frame:
   - Read `feed` under its lock. Ask each extension for a pop-up (`take_popup`) and
     pages (`pages`).
   - A pop-up takes over for its duration. A tap, or `still_valid()` returning False,
     dismisses it.
   - Else, with no flights and no extra pages: `draw_idle()` (scene changes every
     `IDLE_SCENE_SECONDS`, wall-clock based).
   - Else, build a page list: cards → map (`MAP_PAGE`) → extension pages → one idle page
     (`IDLE_IN_ROTATION`, or always when there are no flights). Durations are
     `ROTATE_SECONDS` for cards/map, the extension's own seconds, and `IDLE_PAGE_SECONDS`
     (`IDLE_SCENE_SECONDS` with no flights). Each time the idle page is entered
     (`page_start` changes), the next scene plays from its start: the scene gets
     `t - page_start`.
   - Input: `MOUSEBUTTONDOWN` right half = next, left half = previous. Holding the screen
     for `LONG_PRESS_SECONDS` calls the add-ons' `long_press()` (an amber bar fills along
     the bottom while held, only if an add-on has the hook). Esc quits.

## Add-ons

`flightbox.py` executes an optional `flightbox_personal.py` sitting next to it **inside
its own namespace** (like an `#include`), just before `main`. The add-on can use and
override anything defined above it. Hooks:

- **Settings:** define new UPPER_CASE constants. `flightbox.local.json` can override them.
- **`IDLE_SCENES`:** replace or extend it with your own `scene(led, status, t)` functions.
- **`EXTENSIONS`:** append an object with any of:
  - `start()`: called once when the display starts (start background threads here;
    never do network I/O on the render thread).
  - `pages()`: returns a list of `(draw(led, t), seconds)` extra rotation pages, called
    every frame, so keep it cheap. `t` is seconds since the page appeared (like idle
    scenes in the rotation), so a page can animate from its start and notice it's back.
  - `take_popup()`: returns `None`, or `(draw(led, t, elapsed), seconds, still_valid)`
    to take over the screen now.
  - `long_press()`: called when the screen has been held for `LONG_PRESS_SECONDS`;
    returns `None` or a pop-up tuple like `take_popup()`. A tap still dismisses it, so
    a pop-up that does something drastic can offer "tap to cancel".
  - `asleep()`: return `True` to turn the screen off (called every frame, keep it
    cheap). The core then shows one black frame, switches the backlight off
    (`set_backlight`: `BACKLIGHT_DIR`'s `bl_power`, if writable, see docs/pi-setup.md)
    and idles at 4 fps. A tap wakes it for `SLEEP_WAKE_SECONDS`; pop-ups play unseen
    unless `SLEEP_POPUPS_WAKE` (sticky ones always keep it awake).
- **`ROUTE_HOOKS`:** append functions `hook(flight, route) -> route`. They run in the
  `Feed` thread after the adsbdb lookup and `route_plausible()` check (so they may do
  network I/O, but should cache and stay polite). `route` is a dict like
  `lookup_route()`'s, an airline-only dict when the check rejected the route, or `None`.
  Return it unchanged when you have nothing better. Exceptions are logged and ignored.
  A hook may add `"brand"`: the ICAO code of the airline selling the flight (UAL for
  a SkyWest-flown United Express), used by the card's header.
- **`COLOR_GLYPHS` / `TEXT_HOOKS`:** register a character (use private-use code points)
  in `COLOR_GLYPHS` as `{scale: Surface}` (7×`scale` px tall) and `LED.text()` draws it
  in its own colours, two text cells wide. `clean()` runs each `TEXT_HOOKS` function
  `str -> str` first, so a hook can turn e.g. emoji into those characters, and keeps
  registered characters (followed by the blank `WIDE` cell) instead of dropping them.
- **`RENDER_SAMPLES`:** a dict `{name: draw(led, t)}` of sample screens that
  `tools/render_screens.py` renders, so the add-on's own pages get tested too.

This keeps personal or experimental features out of the shared code. A private fork
can carry its add-on file and still merge core updates from this repo cleanly.

## Invariants / do not break

- **Never block the render loop on the network.** All HTTP happens in background threads
  (`Feed`, add-on threads). Shared state is read and written under a lock.
- **Touch arrives as `MOUSEBUTTONDOWN` only.** Don't also handle `FINGERDOWN`, or taps
  fire twice.
- **Scenes read the clock from `datetime.datetime.now()`, never from `t`.** In the
  rotation, `t` is time-since-page-start, not epoch.
- **Everything must fit the LED grid** (`GW×GH`: 200×120 on the 7", 160×106 on the
  3.5"; test both) and stay cheap. Current frames cost well under 1 ms on a desktop
  CPU; a Pi 3B+ uses about half of one core. Cache
  anything expensive (see `load_logo` and the `LED` glyph/text caches).
- **No secrets or personal locations in the repo.** `HOME_LAT/LON` stay at the Heathrow
  placeholder in code. Real values go in `flightbox.local.json` (git-ignored).
- **Polite polling:** adsb.fi ≤ 1 req/s (default every 10 s).
- **Keep the core one dependency-light file.** No new pip-only dependencies: the Pi
  installs from apt.
- **Keep core ↔ add-on one-way:** the core must work with no add-on present, and never
  reference add-on names directly. Only the hooks above.

## How to verify a change

1. `python3 -m py_compile flightbox.py`
2. `python3 tools/render_screens.py`. It must finish with `OK`. Look at the PNGs in
   `shots/` for anything you touched (cards, map, every idle scene, with and without an
   error status).
3. For rotation/timing logic: run `main()` with `SDL_VIDEODRIVER=dummy`, monkeypatch
   `fb.Feed` with a fake (class with `lock`, `status`, `flights`, `run()`), shorten the
   `*_SECONDS` constants, wrap the `draw_*` / scene functions to log which page was drawn,
   and post `pygame.QUIT` from a `threading.Timer` after a few seconds.
4. Live: `python3 tools/run_window.py <lat> <lon>` at a busy location.

## Deploying to the Pi

The Pi runs it as a kiosk: console auto-login → `~/.bash_profile` → `startx` →
`~/.xinitrc` → `exec python3 /home/pi/flightbox/flightbox.py`. X11 uses the `fbdev`
driver on the screen's framebuffer (`/etc/X11/xorg.conf.d/99-spi-screen.conf`: `fb0`
for the 7" DSI screen, the SPI one for the 3.5"). Full details
in [docs/pi-setup.md](docs/pi-setup.md).

```bash
ssh pi@<pi-ip> 'cd ~/flightbox && git pull && pkill -f flightbox.py; sudo systemctl restart getty@tty1'
```

- If the Pi is unreachable but its SD card is mounted on a Linux PC (`rootfs`
  partition), files under `/home/pi` are owned by uid 1000 and can be copied directly.
  Keep `flightbox.local.json` intact.
- Logs: `/tmp/xorg_errors` (X), and run `DISPLAY=:0 python3 ~/flightbox/flightbox.py` by
  hand to see Python errors. Avoid `pkill -f <pattern>` in a remote command whose own
  command line contains that pattern: it kills the SSH shell itself.
- **Never run goodtft `LCD-show` scripts** on the Pi. They overwrite `config.txt` and
  `.bash_profile`.

## Ideas / backlog

- **Better routes:** an official route source that knows today's schedule (FlightAware
  AeroAPI, Flightradar24 API; both paid) as an optional key in `flightbox.local.json`,
  instead of the unofficial FR24 cross-check.
- **Flight tracker:** given a flight number (IATA→ICAO prefix, e.g. UA→UAL), find that
  callsign in the global feed and show a special live card.
- Night mode (dim palette or screen off on a schedule), weather/sunset on the idle screen.
- Run as a systemd service with restart-on-failure. Today a crash leaves the screen
  blank until reboot.
- Rare-plane alerts (A380, 747, military), daily stats page.
- RTL-SDR + dump1090 local receiver.

## Credits

- Flight data: [adsb.fi](https://adsb.fi) open data. Routes: [adsbdb](https://www.adsbdb.com),
  optionally cross-checked with [Flightradar24](https://www.flightradar24.com) (unofficial, off by default).
- Airport cities: [OurAirports](https://ourairports.com/data/) (public domain).
- Weather: [Open-Meteo](https://open-meteo.com) (free for non-commercial use, CC BY 4.0).
- Airline logos: [sexym0nk3y/airline-logos](https://github.com/sexym0nk3y/airline-logos)
  (third-party; check its terms before any non-personal use).
- Inspired by [FlightTracker](https://github.com/ColinWaddell/FlightTracker) and
  [skylight](https://github.com/cpaczek/skylight).
- Originally made for [Spencer](https://spencerburleigh.com/) as a birthday gift because he really likes airplanes :)
