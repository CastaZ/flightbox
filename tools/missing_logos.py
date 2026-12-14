#!/usr/bin/env python3
"""Which airlines most need a logo: ranks every airline seen without a logo file.

Two inputs, either or both:
  - missing_logos.json, which the box writes as it runs (flights per airline with no
    logo, counted once per flight per day). Copy it off the Pi first:
        scp pi@<pi-ip>:flightbox/missing_logos.json .
  - survey/operators.csv from tools/traffic_survey.py (take-offs + landings per day).

    python3 tools/missing_logos.py                      # table, most-seen first
    python3 tools/missing_logos.py --sources /tmp/airline-logos   # + where a logo exists
    python3 tools/missing_logos.py --csv missing.csv

--sources is a clone of github.com/Jxck-S/airline-logos; the table then says which of
its folders has a logo for each code. Airlines given no logo on purpose in a review
round (survey/review_decisions_round*.json) are marked "none by choice".
"""
import argparse
import csv
import glob
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCES = ("flightaware_logos", "radarbox_logos", "custom_logos", "fr24_banners",
           "radarbox_banners", "avcodes_banners")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--log", default=os.path.join(ROOT, "missing_logos.json"))
    ap.add_argument("--sources", help="clone of Jxck-S/airline-logos")
    ap.add_argument("--csv", help="also write the table here")
    args = ap.parse_args()

    log = json.load(open(args.log)) if os.path.isfile(args.log) else {}
    names = json.load(open(p)) if os.path.isfile(p := os.path.join(ROOT, "survey", "airlines.json")) else {}
    survey = {}
    if os.path.isfile(p := os.path.join(ROOT, "survey", "operators.csv")):
        survey = {r["icao"]: float(r["movements_per_day"]) for r in csv.DictReader(open(p))}
    chosen_none = {"VJT", "PXT"}      # review round 2: no logo reads well at LED size
    for path in glob.glob(os.path.join(ROOT, "survey", "review_decisions_round*.json")):
        for code, d in json.load(open(path)).get("logos", {}).items():
            if (d or {}).get("choice") == "none":
                chosen_none.add(code)

    def has_logo(code):
        return os.path.isfile(os.path.join(ROOT, "logos", f"{code}.png"))

    codes = {c for c in log} | {c for c in survey if len(c) == 3 and c.isalpha()}
    rows = []
    for c in codes:
        if has_logo(c):
            continue
        e = log.get(c, {})
        where = [s for s in SOURCES if args.sources and os.path.isfile(os.path.join(args.sources, s, f"{c}.png"))]
        rows.append({"icao": c, "name": e.get("name") or (names.get(c) or {}).get("name", ""),
                     "flights_logged": e.get("flights", 0), "survey_moves_per_day": survey.get(c, 0.0),
                     "last_seen": e.get("last_seen", ""), "example": e.get("example", ""),
                     "status": "none by choice" if c in chosen_none else
                               (("available: " + ", ".join(where)) if where else
                                ("not in sources" if args.sources else ""))})
    rows.sort(key=lambda r: (-r["flights_logged"], -r["survey_moves_per_day"], r["icao"]))

    print(f"{len(rows)} airlines without a logo (log: {len(log)} airlines from {args.log if log else 'none'})")
    print(f"{'icao':5} {'flights':>7} {'moves/d':>7}  {'last seen':10}  {'name':30} status")
    for r in rows:
        print(f"{r['icao']:5} {r['flights_logged']:>7} {r['survey_moves_per_day']:>7.1f}  {r['last_seen']:10}  "
              f"{r['name'][:30]:30} {r['status']}")
    if args.csv:
        with open(args.csv, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else ["icao"], lineterminator="\n")
            w.writeheader()
            w.writerows(rows)


if __name__ == "__main__":
    main()
