#!/usr/bin/env python3
"""Run FlightBox in a 480x320 window on a desktop PC (same size as the 3.5" screen),
with live data, optionally at another location:

    python3 tools/run_window.py                      # location from config / local json
    python3 tools/run_window.py 37.7749 -122.4194    # override lat lon
    python3 tools/run_window.py --screen 800x480x4   # 7" screen size (any order with lat lon)

Click right/left half = next/previous page, Esc = quit.
"""
import os
import sys

if "--screen" in sys.argv:                 # WxHxPITCH, e.g. 800x480x4
    i = sys.argv.index("--screen")
    os.environ["FLIGHTBOX_SCREEN"] = sys.argv[i + 1]
    del sys.argv[i:i + 2]

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import flightbox as fb  # noqa: E402

fb.FULLSCREEN = False
if len(sys.argv) == 3:
    fb.HOME_LAT, fb.HOME_LON = float(sys.argv[1]), float(sys.argv[2])
fb.main()
