"""A worker owns a fixed set of cells, so it never needs to talk to other workers.

For each cell it holds only the rows that may still change (the last ~2 hours).
Older rows are "finalised" in time order, which is when traffic is calculated.
"""
import csv

from .config import INTERVAL, parse_time

MISSING, UP, DOWN = 0, 1, 2


class Cell:
    __slots__ = ("pending", "newest", "done_upto", "last_counter", "series")

    def __init__(self):
        self.pending = {}         # slot -> (seq, avail, counter, prb, users)
        self.newest = -1          # newest slot seen for this cell
        self.done_upto = -1       # every slot <= this is finalised
        self.last_counter = None
        self.series = {}          # slot -> (state, bytes, prb, avail, users, counter, seq)


class Processor:
    def __init__(self, columns, lateness_slots, naive_offset=0):
        self.col = columns
        # +1 slot of margin: an interval starting at t ends at t+5 min.
        self.hold = lateness_slots + 1
        self.naive_offset = naive_offset
        self.cells = {}
        self.times = {}           # cache: the same timestamp text repeats 480 times
        self.stats = {"rows": 0, "duplicates": 0, "too_late": 0, "bad_rows": 0,
                      "restarts": 0, "avail_max": 0.0, "prb_min": None, "prb_max": None}

    def add_lines(self, lines):
        for row in csv.reader(lines):
            self.add_row(row)

    def add_row(self, row):
        col, stats = self.col, self.stats
        stats["rows"] += 1
        try:
            cell_id = row[col["cell"]].strip()
            text = row[col["time"]]
            slot = self.times.get(text)
            if slot is None:
                slot = self.times[text] = parse_time(text, self.naive_offset) // INTERVAL
            seq = int(row[col["seq"]])
            avail = _number(row[col["avail"]])
            counter = _number(row[col["bytes"]])
            prb = _number(row[col["prb"]]) if col["prb"] is not None else None
            users = _number(row[col["users"]]) if col.get("users") is not None else None
        except (ValueError, IndexError):
            stats["bad_rows"] += 1
            return

        cell = self.cells.get(cell_id)
        if cell is None:
            cell = self.cells[cell_id] = Cell()

        if slot <= cell.done_upto:
            stats["too_late"] += 1
            return

        old = cell.pending.get(slot)
        if old is not None:                     # R1: highest ingest_seq wins
            stats["duplicates"] += 1
            if seq < old[0]:
                return
        cell.pending[slot] = (seq, avail, counter, prb, users)

        if slot > cell.newest:                  # R2: time moved on, close old slots
            cell.newest = slot
            self._finalise(cell, slot - self.hold)

    def _finalise(self, cell, upto):
        if upto <= cell.done_upto:
            return
        for slot in sorted(s for s in cell.pending if s <= upto):
            seq, avail, counter, prb, users = cell.pending.pop(slot)
            volume = 0
            if counter is not None:             # R3: running counter
                last = cell.last_counter
                if last is not None:
                    if counter < last:          # restart: the reading is the traffic
                        volume = counter
                        self.stats["restarts"] += 1
                    else:
                        volume = counter - last
                cell.last_counter = counter
            state = DOWN if avail == 0 else UP  # R4
            cell.series[slot] = (state, int(volume), prb, avail, users, counter, seq)
            self._observe(avail, prb)
        cell.done_upto = upto

    def _observe(self, avail, prb):
        """Track value ranges so the data dictionary can be checked."""
        s = self.stats
        if avail is not None and avail > s["avail_max"]:
            s["avail_max"] = avail
        if prb is not None:
            s["prb_min"] = prb if s["prb_min"] is None else min(prb, s["prb_min"])
            s["prb_max"] = prb if s["prb_max"] is None else max(prb, s["prb_max"])

    def finish(self):
        for cell in self.cells.values():
            self._finalise(cell, cell.newest)
        return {cid: c.series for cid, c in self.cells.items()}, self.stats


def _number(text):
    text = text.strip()
    if not text:
        return None                             # R7: empty stays empty, not zero
    return int(text) if text.isdigit() else float(text)


def worker_main(inbox, outbox, columns, lateness_slots, naive_offset):
    """Process entry point: read batches until None, then send results back."""
    try:
        processor = Processor(columns, lateness_slots, naive_offset)
        while True:
            batch = inbox.get()
            if batch is None:
                break
            processor.add_lines(batch)
        outbox.put(("ok", processor.finish()))
    except Exception as exc:                    # report instead of hanging the parent
        outbox.put(("error", repr(exc)))
