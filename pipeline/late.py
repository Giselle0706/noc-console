"""Apply rows that arrive after a full run, without reading the main feed again.

A full run saves every cell's readings (with counter and ingest_seq). Late rows
are merged into those, then traffic is recalculated from the counters.
"""
import csv
import pickle
import time
from pathlib import Path

from .config import find_column
from .worker import DOWN, UP, Processor


def save_state(path, series, stats, workers, rows_per_second):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        pickle.dump((series, stats, workers, rows_per_second), f, pickle.HIGHEST_PROTOCOL)


def merge_rows(series, lines_or_rows, columns, stats, naive_offset=0):
    """Put late rows into series. R1 still applies; the 2 hour limit does not."""
    # A processor that never closes a slot, so it only parses and applies R1.
    late = Processor(columns, lateness_slots=10**9, naive_offset=naive_offset)
    for row in lines_or_rows:
        late.add_row(row)
    stats["rows"] += late.stats["rows"]
    stats["bad_rows"] += late.stats["bad_rows"]
    stats["duplicates"] += late.stats["duplicates"]

    for cell_id, cell in late.cells.items():
        slots = series.setdefault(cell_id, {})
        for slot, (seq, avail, counter, prb, users) in cell.pending.items():
            old = slots.get(slot)
            if old is not None:
                stats["duplicates"] += 1
                if seq < old[6]:
                    continue
            state = DOWN if avail == 0 else UP
            slots[slot] = (state, 0, prb, avail, users, counter, seq)
            late._observe(avail, prb)

    stats["avail_max"] = max(stats["avail_max"], late.stats["avail_max"])
    for key, pick in (("prb_min", min), ("prb_max", max)):
        found = [v for v in (stats[key], late.stats[key]) if v is not None]
        stats[key] = pick(found) if found else None
    _recalculate(series, stats)


def _recalculate(series, stats):
    """R3 again, in time order, for every cell."""
    stats["restarts"] = 0
    for slots in series.values():
        last = None
        for slot in sorted(slots):
            row = slots[slot]
            counter, volume = row[5], 0
            if counter is not None:
                if last is not None:
                    if counter < last:
                        volume = counter
                        stats["restarts"] += 1
                    else:
                        volume = counter - last
                last = counter
            slots[slot] = (row[0], int(volume)) + row[2:]


def run_late(data_dir, late_path, config, state_path):
    from .run import build_results, load_side_files, normalise_prb

    started = time.perf_counter()
    if not Path(state_path).exists():
        raise SystemExit(f"{state_path} not found. Do one full run first (without --late).")
    if not Path(late_path).exists():
        raise SystemExit(f"{late_path} not found.")
    with open(state_path, "rb") as f:
        series, stats, workers, speed = pickle.load(f)

    names = config["columns"]
    with open(late_path, encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        columns = {k: find_column(header, names[k])
                   for k in ("cell", "time", "seq", "avail", "bytes")}
        for k in ("prb", "users"):
            columns[k] = find_column(header, names[k], required=False)
        merge_rows(series, (r for r in reader if r), columns, stats,
                   config["naive_time_offset_minutes"]["kpi"])

    inventory, windows, warnings = load_side_files(Path(data_dir), config)
    warnings += normalise_prb(series, inventory, config.get("prb_ratio_vendors", []))
    results = build_results(series, stats, inventory, windows, config)
    results["summary"].update(
        workers=workers, seconds=round(time.perf_counter() - started, 2),
        rows_per_second=speed, warnings=warnings)
    return results
