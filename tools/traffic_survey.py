#!/usr/bin/env python3
"""Count which airlines and aircraft types actually fly around the Bay Area.

Reads adsb.lol's free daily archive of every aircraft trace (CC0,
github.com/adsblol/globe_history_YYYY, ~3 GB a day) as a stream, so nothing big
is stored, and keeps only what passed near home:

    python3 tools/traffic_survey.py scan 2026-12-05     # -> survey/2026-12-05.json
    python3 tools/traffic_survey.py report              # all days -> survey/*.csv

A *movement* is a take-off or landing at one of AIRPORTS (a low point within
2.5 nm of the field whose trace continues climbing out / came in from outside;
a touch-and-go is two). *Overhead* counts every flight seen airborne within
OVERHEAD_MI of HOME, which is closer to what the box shows.
Needs curl on PATH; no third-party Python packages.
"""
import collections
import csv
import glob
import gzip
import json
import math
import os
import subprocess
import sys
import tarfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "survey")
HOME = (37.7749, -122.4194)     # San Francisco
OVERHEAD_MI = 25
AIRPORTS = {                    # code: (lat, lon, elevation ft); all within ~32 mi of HOME
    "SFO": (37.6188, -122.3750, 13), "OAK": (37.7213, -122.2208, 9),
    "SQL": (37.5119, -122.2495, 5), "PAO": (37.4611, -122.1150, 4),
    "HAF": (37.5134, -122.5012, 66), "HWD": (37.6592, -122.1217, 52),
    "CCR": (37.9897, -122.0569, 26), "DVO": (38.1436, -122.5572, 2),
    "NUQ": (37.4161, -122.0491, 32),
}
# "at the field": within NEAR_NM of it (nearest field only) and on the ground or below
# PATTERN_FT above it. Low enough that approaches to OAK over Hayward, or the Palo Alto
# pattern next to Moffett, don't count for the wrong field.
NEAR_NM, PATTERN_FT, GAP_S = 1.5, 600, 600
BBOX = (37.2, 38.4, -123.0, -121.6)
RELEASE = "https://github.com/adsblol/globe_history_{y}/releases/download/v{d}-planes-readsb-prod-0/v{d}-planes-readsb-prod-0.tar.{part}"


def dist_mi(a, b, c, d):
    p1, p2 = math.radians(a), math.radians(c)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(d - b) / 2) ** 2
    return 7917.6 * math.asin(math.sqrt(h))


def scan_trace(d):
    """-> (movements [(callsign, airport, n)], overhead callsigns) for one aircraft-day."""
    cs = (d.get("r") or "").strip()
    pts = []        # (time, lat, lon, alt or None for ground, callsign)
    for p in d["trace"]:
        if isinstance(p[8], dict):
            if p[8].get("flight", "").strip():
                cs = p[8]["flight"].strip()
            d["category"] = d.get("category") or p[8].get("category")
        if BBOX[0] <= p[1] <= BBOX[1] and BBOX[2] <= p[2] <= BBOX[3]:
            pts.append((p[0], p[1], p[2], None if p[3] == "ground" else p[3], cs))
    if not pts:
        return [], set()
    overhead = {c for _, la, lo, alt, c in pts
                if isinstance(alt, (int, float)) and alt >= 300 and dist_mi(*HOME, la, lo) <= OVERHEAD_MI}
    at = []         # nearest airport of each point, if it's down low at that field
    for _, la, lo, alt, _ in pts:
        if alt is not None and alt > 1000:
            at.append(None)
            continue
        d, code = min((dist_mi(a[0], a[1], la, lo), k) for k, a in AIRPORTS.items())
        at.append(code if d <= NEAR_NM * 1.15078 and (alt is None or alt <= AIRPORTS[code][2] + PATTERN_FT)
                  else None)
    moves = []
    for code in AIRPORTS:
        visit = None    # [first index, last index]
        visits = []
        for i, (ts, la, lo, alt, c) in enumerate(pts):
            if at[i] != code:
                continue
            if visit and ts - pts[visit[1]][0] <= GAP_S:
                visit[1] = i
            else:
                visit = [i, i]
                visits.append(visit)
        for a, b in visits:
            arr = pts[a][3] is not None and a > 0 and pts[a][0] - pts[a - 1][0] <= GAP_S
            dep = pts[b][3] is not None and b + 1 < len(pts) and pts[b + 1][0] - pts[b][0] <= GAP_S
            if arr + dep:
                moves.append((pts[a][4] if arr else pts[b][4], code, arr + dep))
    return moves, overhead


def scan(day):
    y = day[:4]
    d = day.replace("-", ".")
    urls = [RELEASE.format(y=y, d=d, part=p) for p in ("aa", "ab")]
    curl = subprocess.Popen(" && ".join(f"curl -sfL '{u}'" for u in urls), shell=True, stdout=subprocess.PIPE)
    rows, n = [], 0
    with tarfile.open(fileobj=curl.stdout, mode="r|") as tar:
        for m in tar:
            if not (m.isfile() and m.name.endswith(".json")):
                continue
            raw = tar.extractfile(m).read()
            try:
                trace = json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
            except (OSError, ValueError):
                continue
            n += 1
            moves, overhead = scan_trace(trace)
            if moves or overhead:
                rows.append({k: trace.get(k) for k in ("icao", "r", "t", "desc", "ownOp", "dbFlags", "category")}
                            | {"moves": moves, "overhead": sorted(overhead)})
            if n % 20000 == 0:
                print(f"{day}: {n} traces, {len(rows)} local", file=sys.stderr)
    if curl.wait():
        sys.exit(f"{day}: download failed (curl exit {curl.returncode}), nothing written")
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, f"{day}.json"), "w") as fh:
        json.dump({"day": day, "traces": n, "aircraft": rows}, fh)
    print(f"{day}: {n} traces, {len(rows)} local aircraft", file=sys.stderr)


def operator(callsign):
    """ICAO airline prefix of a callsign like UAL123 / SKW5501, else '' (private, N-number)."""
    c = callsign.upper()
    return c[:3] if len(c) > 3 and c[:3].isalpha() and c[3].isdigit() else ""


def report():
    days = sorted(glob.glob(os.path.join(OUT, "20*.json")))
    by_type = collections.defaultdict(lambda: [0, 0, "", collections.Counter()])
    by_op = collections.defaultdict(lambda: [0, 0, collections.Counter()])
    by_airport = collections.Counter()
    for path in days:
        for a in json.load(open(path))["aircraft"]:
            t = a.get("t") or f"?{a.get('category') or ''}"     # not in the aircraft database
            bt = by_type[t]
            bt[2] = bt[2] or (a.get("desc") if a.get("t") else "unknown type, ADS-B category only") or ""
            for cs, apt, n in a["moves"]:
                bt[0] += n
                by_airport[apt] += n
                bt[3][apt] += n
                op = by_op[operator(cs) or "(private)"]
                op[0] += n
                op[2][t] += n
            bt[1] += len(a["overhead"])
            for cs in a["overhead"]:
                by_op[operator(cs) or "(private)"][1] += 1
    nd = max(1, len(days))
    with open(os.path.join(OUT, "types.csv"), "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["rank", "type", "desc", "movements_per_day", "overhead_per_day", "airports"])
        for i, (t, (m, o, desc, apts)) in enumerate(sorted(by_type.items(), key=lambda kv: (-kv[1][0], -kv[1][1])), 1):
            w.writerow([i, t, desc, round(m / nd, 1), round(o / nd, 1),
                        " ".join(f"{k}:{v}" for k, v in apts.most_common(4))])
    with open(os.path.join(OUT, "operators.csv"), "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["rank", "icao", "movements_per_day", "overhead_per_day", "top_types"])
        for i, (op, (m, o, types)) in enumerate(sorted(by_op.items(), key=lambda kv: (-kv[1][0], -kv[1][1])), 1):
            w.writerow([i, op, round(m / nd, 1), round(o / nd, 1),
                        " ".join(f"{k}:{v}" for k, v in types.most_common(4))])
    print(f"{len(days)} day(s): {', '.join(os.path.basename(p)[:10] for p in days)}")
    print("movements/day by airport:", {k: round(v / nd) for k, v in by_airport.most_common()})
    print(f"{len(by_type)} types, {len(by_op)} operators -> {OUT}/types.csv, operators.csv")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "scan":
        for day in sys.argv[2:]:
            scan(day)
    elif sys.argv[1:] == ["report"]:
        report()
    else:
        sys.exit(__doc__)
