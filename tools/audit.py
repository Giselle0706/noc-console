"""Check what the data really looks like, to compare with the data dictionary.

python tools/audit.py --data data
"""
import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.config import INTERVAL, find_column, load_config, parse_time  # noqa: E402
from pipeline.rules import is_planned, merge_by_site                        # noqa: E402
from pipeline.run import load_side_files, stream                            # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="data")
    args = parser.parse_args()
    config = load_config()
    folder = Path(args.data)
    path = folder / config["files"]["kpi"]

    print("FILES")
    for file in sorted(folder.glob("*.csv")):
        with open(file, encoding="utf-8-sig") as f:
            print(f"  {file.name}: {f.readline().strip()}")
            print(f"    first row: {f.readline().strip()}")

    newest, max_late, gap_to_newest = -1, 0, Counter()
    previous_seq, seq_backwards = None, 0
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        column = find_column(header, config["columns"]["time"])
        seq_column = find_column(header, config["columns"]["seq"])
        for row in reader:
            seq = int(row[seq_column])
            seq_backwards += previous_seq is not None and seq <= previous_seq
            previous_seq = seq
            slot = parse_time(row[column], config["naive_time_offset_minutes"]["kpi"]) // INTERVAL
            newest = max(newest, slot)
            max_late = max(max_late, newest - slot)
            gap_to_newest[newest - slot > 0] += 1
    print("\nARRIVAL")
    print(f"  rows where ingest_seq does not increase: {seq_backwards}")
    print(f"  rows behind the newest interval: {gap_to_newest[True]}")
    print(f"  furthest behind: {max_late * 5} minutes (rule R2 allows 120)")

    series, stats = stream(path, config, workers=2)
    print("\nVALUES")
    for key, value in stats.items():
        print(f"  {key}: {value}")
    per_cell = Counter(len(s) for s in series.values())
    print(f"  cells: {len(series)}; readings per cell (most common): {per_cell.most_common(3)}")

    inventory, windows, _ = load_side_files(folder, config)
    print(f"  cells in inventory: {len(inventory)}; never reported: "
          f"{sorted(set(inventory) - set(series))[:10]}")
    for label, key in (("vendor", "vendor"), ("status", "status")):
        print(f"  {label} values: {dict(Counter(i[key] for i in inventory.values()))}")
    print("\n  Traffic and PRB by vendor (a vendor using other units stands out here)")
    for vendor in sorted({i["vendor"] for i in inventory.values()}):
        volumes, prbs, avails = [], [], []
        for cid, s in series.items():
            if inventory.get(cid, {}).get("vendor") == vendor:
                for _, volume, prb, avail, *_ in s.values():
                    volumes.append(volume)
                    avails.append(avail or 0)
                    if prb is not None:
                        prbs.append(prb)
        if volumes:
            print(f"    {vendor or '(none)'}: mean bytes {sum(volumes) / len(volumes):,.0f}, "
                  f"max PRB {max(prbs, default=None)}, max avail_sec {max(avails)}")

    print("\nMAINTENANCE TIME ZONE CHECK (planned count if window times are shifted)")
    incidents = merge_by_site(series)
    for hours in (-5.5, -1, 0, 1, 5.5):
        shifted = {site: [(a + hours * 3600, b + hours * 3600) for a, b in w]
                   for site, w in windows.items()}
        count = sum(is_planned(i, shifted) for i in incidents)
        print(f"  shift {hours:+} h: {count} of {len(incidents)} planned")


if __name__ == "__main__":
    main()
