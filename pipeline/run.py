"""Stream the CSV, fan out to workers, then apply the site-level rules."""
import csv
import multiprocessing as mp
import queue
import time
from pathlib import Path

from .config import INTERVAL, find_column, iso, parse_time, site_of
from .late import save_state
from .rules import is_planned, merge_by_site
from .sleeping import find_sleeping
from .worker import DOWN, MISSING, UP, worker_main

BATCH_LINES = 4000
OFF = "3"        # map state: decommissioned


def stream(kpi_path, config, workers):
    """Read line by line and send each line to the worker that owns its cell."""
    with open(kpi_path, encoding="utf-8-sig", newline="") as f:
        header = next(csv.reader([f.readline()]))
        names = config["columns"]
        columns = {k: find_column(header, names[k])
                   for k in ("cell", "time", "seq", "avail", "bytes")}
        for k in ("prb", "users"):              # optional columns
            columns[k] = find_column(header, names[k], required=False)
        lateness = config["allowed_lateness_minutes"] * 60 // INTERVAL
        offset = config["naive_time_offset_minutes"]["kpi"]

        ctx = mp.get_context("spawn")            # same behaviour on Windows, Mac, Linux
        outbox = ctx.Queue()
        inboxes = [ctx.Queue(maxsize=8) for _ in range(workers)]   # bounded = bounded memory
        procs = [ctx.Process(target=worker_main,
                             args=(q, outbox, columns, lateness, offset), daemon=True)
                 for q in inboxes]
        for p in procs:
            p.start()

        owner, batches = {}, [[] for _ in range(workers)]
        cell_col = columns["cell"]
        for line in f:
            parts = line.split(",", cell_col + 1)     # cheap: full parsing is the worker's job
            if len(parts) <= cell_col:
                continue
            key = parts[cell_col].strip().strip('"')
            n = owner.get(key)
            if n is None:
                n = owner[key] = len(owner) % workers
            batches[n].append(line)
            if len(batches[n]) >= BATCH_LINES:
                _put(inboxes[n], batches[n], procs[n])
                batches[n] = []

        for n in range(workers):
            if batches[n]:
                _put(inboxes[n], batches[n], procs[n])
            _put(inboxes[n], None, procs[n])

    series, stats = {}, []
    for _ in range(workers):
        status, payload = outbox.get()
        if status == "error":
            raise SystemExit(f"Worker failed: {payload}")
        series.update(payload[0])
        stats.append(payload[1])
    for p in procs:
        p.join()
    return series, _combine(stats)


def _put(q, item, proc):
    while True:
        try:
            q.put(item, timeout=1)
            return
        except queue.Full:
            if not proc.is_alive():
                raise SystemExit("A worker stopped unexpectedly.")


def _combine(stats):
    total = {k: sum(s[k] for s in stats)
             for k in ("rows", "duplicates", "too_late", "bad_rows", "restarts")}
    total["avail_max"] = max(s["avail_max"] for s in stats)
    for key, pick in (("prb_min", min), ("prb_max", max)):
        found = [s[key] for s in stats if s[key] is not None]
        total[key] = pick(found) if found else None
    return total


def _first_existing(folder, names):
    for name in names:
        if (folder / name).exists():
            return folder / name
    return None


def load_side_files(folder, config):
    """Inventory (vendor, decommissioned) and maintenance windows. Both optional."""
    names, warnings = config["columns"], []
    cells, windows = {}, {}

    path = _first_existing(folder, config["files"]["cells"])
    if path:
        with open(path, encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            header = next(reader)
            c = find_column(header, names["cell"])
            v = find_column(header, names["vendor"], required=False)
            s = find_column(header, names["status"], required=False)
            d = find_column(header, names["decommissioned_at"], required=False)
            for row in reader:
                if row:
                    off = row[d].strip() if d is not None else ""
                    cells[row[c].strip()] = {
                        "off_slot": parse_time(off) // INTERVAL if off else None,
                        "vendor": row[v].strip() if v is not None else "",
                        "status": row[s].strip().lower() if s is not None else ""}
    else:
        warnings.append("No cell inventory file: vendor and decommissioned status unknown.")

    path = _first_existing(folder, config["files"]["maintenance"])
    if path:
        offset = config["naive_time_offset_minutes"]["maintenance"]
        with open(path, encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            header = next(reader)
            site = find_column(header, names["site"])
            a = find_column(header, names["window_start"])
            b = find_column(header, names["window_end"])
            for row in reader:
                if row:
                    windows.setdefault(row[site].strip(), []).append(
                        (parse_time(row[a], offset), parse_time(row[b], offset)))
    else:
        warnings.append("No maintenance file: every incident is marked unplanned.")
    return cells, windows, warnings


def normalise_prb(series, inventory, ratio_vendors):
    """R7 wants 0-100. Some vendors are documented as sending 0-1.

    The data wins: a listed vendor is converted only if its values really stay
    within 0-1, and any mismatch is reported.
    """
    highest = {}
    for cid, slots in series.items():
        vendor = inventory.get(cid, {}).get("vendor", "")
        for row in slots.values():
            if row[2] is not None and row[2] > highest.get(vendor, -1):
                highest[vendor] = row[2]

    warnings, convert = [], set()
    for vendor, top in highest.items():
        if vendor in ratio_vendors and top <= 1:
            convert.add(vendor)
        elif vendor in ratio_vendors:
            warnings.append(f"{vendor} PRB goes up to {top}: not a 0-1 ratio, left unchanged.")
        elif top <= 1:
            warnings.append(f"{vendor or 'unknown vendor'} PRB never exceeds 1: check its unit.")

    for cid, slots in series.items():
        if inventory.get(cid, {}).get("vendor", "") in convert:
            for slot, row in slots.items():
                if row[2] is not None:
                    slots[slot] = row[:2] + (round(row[2] * 100, 4),) + row[3:]
    return warnings


def build_results(series, stats, inventory, windows, config):
    """Turn per-cell series into the documents the console shows."""
    if not any(series.values()):
        raise SystemExit("No usable rows. Check the column names and formats in config.json.")
    first = min(min(s) for s in series.values() if s)
    last = max(max(s) for s in series.values() if s)
    slots = last - first + 1
    cell_ids = sorted(series)

    bytes_by_slot, down_by_slot = [0] * slots, [0] * slots
    cells = []
    for cid in cell_ids:
        state = [str(MISSING)] * slots
        volume, prb, total, prb_sum, prb_n = [None] * slots, [None] * slots, 0, 0.0, 0
        for slot, (st, vol, p, *_) in series[cid].items():
            i = slot - first
            state[i], volume[i], prb[i] = str(st), vol, p
            total += vol
            bytes_by_slot[i] += vol
            down_by_slot[i] += st == DOWN
            if p is not None:                      # R7
                prb_sum, prb_n = prb_sum + p, prb_n + 1
        info = inventory.get(cid, {})
        if info.get("off_slot") is not None:       # silence after this is expected
            for i in range(max(0, info["off_slot"] - first), slots):
                if state[i] == str(MISSING):
                    state[i] = OFF
        cells.append({"cell": cid, "site": site_of(cid), "vendor": info.get("vendor", ""),
                      "status": info.get("status", ""), "bytes": total,
                      "prb_avg": round(prb_sum / prb_n, 2) if prb_n else None,
                      "state": "".join(state), "volume": volume, "prb": prb})

    incidents = []
    for n, inc in enumerate(merge_by_site(series, config["min_down_intervals"]), 1):
        incidents.append({
            "id": n, "site": inc["site"], "cells": sorted(inc["cells"]),
            "start": iso(inc["start"] * INTERVAL), "end": iso(inc["end"] * INTERVAL),
            "start_slot": inc["start"] - first, "end_slot": inc["end"] - first,
            "minutes": (inc["end"] - inc["start"]) * 5,
            "planned": is_planned(inc, windows)})

    decommissioned = {c for c, i in inventory.items() if i["status"].startswith("decom")}
    sleeping = find_sleeping(series, config["sleeping"], decommissioned)
    for s in sleeping:
        s["start_slot"], s["end_slot"] = s["start"] - first, s["end"] - first
        s["start"], s["end"] = iso(s["start"] * INTERVAL), iso(s["end"] * INTERVAL)

    total = sum(bytes_by_slot)
    vendor_bytes = {}
    for c in cells:
        key = c["vendor"] or "unknown"
        vendor_bytes[key] = vendor_bytes.get(key, 0) + c["bytes"]
    prbs = [p for c in cells for p in c["prb"] if p is not None]

    summary = {
        "first_interval": iso(first * INTERVAL), "last_interval": iso(last * INTERVAL),
        "start_epoch": first * INTERVAL, "slots": slots, "cell_count": len(cells),
        "total_bytes": total, "total_gb": round(total / 1e9, 3),          # R3
        "gb_by_vendor": {k: round(v / 1e9, 3) for k, v in sorted(vendor_bytes.items())},
        "prb_avg": round(sum(prbs) / len(prbs), 3) if prbs else None,
        "incidents_total": len(incidents),
        "incidents_unplanned": sum(not i["planned"] for i in incidents),
        "incidents_planned": sum(i["planned"] for i in incidents),
        "sleeping_count": len(sleeping),
        "missing_readings": sum(c["state"].count("0") for c in cells),
        "down_readings": sum(c["state"].count(str(DOWN)) for c in cells),
        "data_quality": stats,
    }
    return {"summary": summary, "incidents": incidents, "sleeping": sleeping, "cells": cells,
            "traffic": {"bytes": bytes_by_slot, "down_cells": down_by_slot}}


def run(data_dir, config, workers, state_path=None):
    folder = Path(data_dir)
    kpi = folder / config["files"]["kpi"]
    if not kpi.exists():
        raise SystemExit(f"{kpi} not found.")
    started = time.perf_counter()
    series, stats = stream(kpi, config, workers)
    read_seconds = time.perf_counter() - started
    if state_path:                               # before PRB units are converted
        save_state(state_path, series, stats, workers, int(stats["rows"] / read_seconds))
    inventory, windows, warnings = load_side_files(folder, config)
    warnings += normalise_prb(series, inventory, config.get("prb_ratio_vendors", []))
    results = build_results(series, stats, inventory, windows, config)
    seconds = time.perf_counter() - started
    results["summary"].update(
        workers=workers, seconds=round(seconds, 2),
        rows_per_second=int(stats["rows"] / seconds), warnings=warnings)
    return results
