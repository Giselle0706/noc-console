"""R5 (incidents) and R6 (planned or unplanned). Pure functions, easy to test."""
from .config import site_of
from .worker import DOWN


def down_runs(series, min_length=3):
    """Runs of consecutive down slots as (start, end), end exclusive.

    A missing slot is not down, so it breaks a run (R4).
    """
    runs, start, prev = [], None, None
    for slot in sorted(s for s, v in series.items() if v[0] == DOWN):
        if start is None:
            start = slot
        elif slot != prev + 1:
            if prev + 1 - start >= min_length:
                runs.append((start, prev + 1))
            start = slot
        prev = slot
    if start is not None and prev + 1 - start >= min_length:
        runs.append((start, prev + 1))
    return runs


def merge_by_site(cell_series, min_length=3):
    """R5: incidents on one site that overlap in time become one."""
    by_site = {}
    for cell_id, series in cell_series.items():
        for start, end in down_runs(series, min_length):
            by_site.setdefault(site_of(cell_id), []).append((start, end, cell_id))

    incidents = []
    for site, runs in by_site.items():
        current = None
        for start, end, cell_id in sorted(runs):
            if current and start < current["end"]:   # overlap (touching is not overlap)
                current["end"] = max(current["end"], end)
                current["cells"].add(cell_id)
            else:
                current = {"site": site, "start": start, "end": end, "cells": {cell_id}}
                incidents.append(current)
    return sorted(incidents, key=lambda i: (i["start"], i["site"]))


def is_planned(incident, windows):
    """R6: planned only if the whole incident is inside one window of its site.

    windows: {site: [(start_epoch, end_epoch)]}. Incident bounds are slots.
    """
    start, end = incident["start"] * 300, incident["end"] * 300
    return any(a <= start and end <= b for a, b in windows.get(incident["site"], []))
