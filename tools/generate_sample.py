"""Make practice data with known faults:  python tools/generate_sample.py

This is NOT the assignment dataset. It exists so the project can be run and
checked. truth.json lists what was planted.
"""
import argparse
import csv
import json
import math
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

SLOTS = 576
START = datetime(2026, 1, 10, tzinfo=timezone.utc)


def stamp(slot):
    return (START + timedelta(minutes=5 * slot)).strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp_ist(slot):
    """India time without a zone, like the real maintenance file."""
    return (START + timedelta(minutes=5 * slot + 330)).strftime("%Y-%m-%d %H:%M")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="data")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--force", action="store_true", help="overwrite existing files")
    args = parser.parse_args()
    if (Path(args.out) / "kpi_5min.csv").exists() and not args.force:
        raise SystemExit(f"{args.out}/kpi_5min.csv already exists. Not overwriting; use --force.")
    rng = random.Random(args.seed)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    sites = [f"MH{4400 + i}" for i in range(160)]
    cells = [f"{s}-{n}" for s in sites for n in (1, 2, 3)]
    vendor = {s: rng.choice(["ALPHA", "BRAVO", "CHARLIE"]) for s in sites}

    # (site, cells, first slot, length, planned)
    outages = [("MH4405", (1, 2, 3), 310, 18, False), ("MH4417", (2,), 350, 6, False),
               ("MH4431", (1, 2), 402, 30, False), ("MH4442", (1, 2, 3), 300, 24, True),
               ("MH4450", (1, 2, 3), 324, 12, True), ("MH4463", (3,), 470, 2, False)]
    down = {(f"{s}-{n}", t) for s, ns, a, length, _ in outages
            for n in ns for t in range(a, a + length)}
    down |= {("MH4470-1", 200), ("MH4481-2", 420)}          # single blips: not incidents

    sleeping = {"MH4410-2": (384, 576), "MH4477-1": (420, 492), "MH4499-3": (450, 576)}
    night_quiet = {"MH4420-1", "MH4420-2"}                    # quiet every night: not asleep
    dead = "MH4555-3"                                         # decommissioned

    rows = []
    for cell in cells:
        if cell == dead:
            continue
        site = cell.rsplit("-", 1)[0]
        size = rng.uniform(20e6, 200e6)
        counter = rng.randrange(10**9, 10**11)
        for t in range(SLOTS):
            hour = (t % 288) / 12
            load = 0.55 + 0.45 * math.sin((hour - 9) / 24 * 2 * math.pi)
            if cell in night_quiet and hour < 6:
                load = 0
            is_down = (cell, t) in down
            asleep = cell in sleeping and sleeping[cell][0] <= t < sleeping[cell][1]
            volume = 0 if is_down or asleep else int(size * load * rng.uniform(0.7, 1.3))
            if rng.random() < 0.0001:
                counter = 0                                    # restart
            counter += volume
            if rng.random() < 0.001 and not is_down:
                continue                                       # missing row
            percent = min(100, volume / 3e6 * rng.uniform(.8, 1.2))
            ratio = vendor[site] == "CHARLIE"                  # CHARLIE sends 0-1
            prb = "" if rng.random() < 0.01 else (f"{percent / 100:.4f}" if ratio else f"{percent:.2f}")
            avail = 0 if is_down else 300
            arrival = t + (rng.randint(1, 24) if rng.random() < 0.02 else rng.random())
            rows.append([arrival, stamp(t), cell, avail, counter, prb])
            if rng.random() < 0.004:                           # sent twice, same values
                rows.append([min(t + 24, arrival + rng.random() * 3), stamp(t), cell, avail, counter, prb])

    rows.sort(key=lambda r: r[0])
    with open(out / "kpi_5min.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ingest_seq", "ts", "cell_id", "avail_sec", "dl_bytes_total", "prb_util"])
        for seq, row in enumerate(rows, 1):
            w.writerow([seq] + row[1:])

    with open(out / "cells.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cell_id", "site_id", "vendor", "status"])
        for cell in cells:
            site = cell.rsplit("-", 1)[0]
            w.writerow([cell, site, vendor[site], "decommissioned" if cell == dead else "active"])

    with open(out / "maintenance.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["site_id", "start_ist", "end_ist"])
        for site, _, a, length, planned in outages:
            if planned:
                w.writerow([site, stamp_ist(a - 2), stamp_ist(a + length + 2)])

    truth = {"incidents": len(outages), "planned": sum(o[4] for o in outages),
             "sleeping": sorted(sleeping)}
    (out / "truth.json").write_text(json.dumps(truth, indent=2))
    print(f"{len(rows)} rows written to {out}/kpi_5min.csv")


if __name__ == "__main__":
    main()
