"""Build airports.txt (IATA code <TAB> city) for the FR24 route fallback.

Source: OurAirports (public domain), https://ourairports.com/data/
    curl -o /tmp/airports.csv https://davidmegginson.github.io/ourairports-data/airports.csv
    python3 tools/make_airports.py /tmp/airports.csv
"""
import csv
import os
import sys

src = sys.argv[1] if len(sys.argv) > 1 else "airports.csv"
rank = {"large_airport": 0, "medium_airport": 1, "small_airport": 2}
best = {}
for row in csv.DictReader(open(src, encoding="utf-8")):
    code = (row.get("iata_code") or "").strip().upper()
    if len(code) != 3 or row["type"] not in rank:
        continue
    city = (row.get("municipality") or row.get("name") or "").split("(")[0].split(",")[0].strip()
    r = rank[row["type"]]
    if city and (code not in best or r < best[code][0]):
        best[code] = (r, city)
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "airports.txt")
with open(out, "w", encoding="utf-8") as fh:
    fh.write("# IATA code <TAB> city. Built by tools/make_airports.py from OurAirports (public domain).\n")
    for code in sorted(best):
        fh.write(f"{code}\t{best[code][1]}\n")
print(len(best), "airports ->", os.path.normpath(out))
