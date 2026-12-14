"""Sleeping cells: available, but carrying (almost) nothing when it normally does.

"Normal" for a slot = median traffic of the same time of day on the previous day,
taken over a few neighbouring slots so one odd reading does not matter.
A cell that is quiet at the same time every day has a low "normal", so it is
never flagged.
"""
from statistics import median

from .worker import UP

DAY = 288  # slots in 24 hours


def baseline(series, slot, half_window):
    values = [series[s][1] for s in range(slot - DAY - half_window, slot - DAY + half_window + 1)
              if s in series and series[s][0] == UP]
    return median(values) if values else None


def _users(row):
    """Connected users, if the data has that column."""
    return row[4] if row and len(row) > 4 else None


def _average(values):
    known = [v for v in values if v is not None]
    return round(sum(known) / len(known), 1) if known else None


def find_sleeping(cell_series, settings, excluded=()):
    suspects = []
    for cell_id, series in cell_series.items():
        if cell_id in excluded:
            continue
        best, run = None, []
        for slot in range(min(series, default=0) + DAY, max(series, default=-1) + 1):
            row = series.get(slot)
            if row is None:
                continue                      # a gap neither proves nor ends sleep
            state, volume = row[0], row[1]
            normal = baseline(series, slot, settings["baseline_half_window"])
            quiet = (state == UP and normal is not None
                     and normal >= settings["min_normal_bytes"]
                     and volume <= normal * settings["quiet_fraction"])
            if quiet:
                before = series.get(slot - DAY)
                run.append((slot, volume, normal, _users(row), _users(before)))
                if len(run) >= settings["min_intervals"] and (best is None or len(run) > len(best)):
                    best = list(run)
            else:
                run = []
        if best:
            expected = sum(r[2] for r in best)
            suspects.append({
                "cell": cell_id,
                "start": best[0][0],
                "end": best[-1][0] + 1,
                "quiet_intervals": len(best),
                "carried_bytes": int(sum(r[1] for r in best)),
                "expected_bytes": int(expected),
                "users": _average(r[3] for r in best),
                "users_day_before": _average(r[4] for r in best),
                "still_quiet": best[-1][0] >= max(series) - 1,
            })
    return sorted(suspects, key=lambda s: -s["expected_bytes"])
