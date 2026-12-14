"""python -m unittest"""
import unittest

from pipeline.late import merge_rows
from pipeline.rules import down_runs, is_planned, merge_by_site
from pipeline.run import normalise_prb
from pipeline.sleeping import find_sleeping
from pipeline.worker import DOWN, UP, Processor
from server import Api

COLS = {"seq": 0, "time": 1, "cell": 2, "avail": 3, "bytes": 4, "prb": 5}
SETTINGS = {"min_normal_bytes": 100, "quiet_fraction": 0.02,
            "min_intervals": 12, "baseline_half_window": 2}


def row(seq, slot, counter, avail=300, prb=""):
    return [str(seq), str(slot * 300), "S1-1", str(avail), str(counter), prb]


def process(rows):
    p = Processor(COLS, lateness_slots=24)
    for r in rows:
        p.add_row(r)
    series, stats = p.finish()
    return series["S1-1"], stats


def marks(*slots):
    return {s: (DOWN, 0, None, 0) for s in slots}


class Traffic(unittest.TestCase):
    def test_first_zero_then_difference_then_restart(self):
        series, _ = process([row(1, 0, 500), row(2, 1, 800), row(3, 2, 100)])
        self.assertEqual([series[s][1] for s in (0, 1, 2)], [0, 300, 100])

    def test_late_row_is_put_back_in_time_order(self):
        series, _ = process([row(1, 0, 100), row(2, 2, 300), row(3, 1, 150)])
        self.assertEqual([series[s][1] for s in (0, 1, 2)], [0, 50, 150])

    def test_highest_ingest_seq_wins_in_any_order(self):
        series, stats = process([row(1, 0, 0), row(9, 1, 70), row(5, 1, 40)])
        self.assertEqual(series[1][1], 70)
        self.assertEqual(stats["duplicates"], 1)

    def test_row_two_hours_late_is_still_accepted(self):
        rows = [row(1, 0, 0)] + [row(i, i, i) for i in range(2, 26)] + [row(99, 1, 1)]
        series, stats = process(rows)
        self.assertIn(1, series)
        self.assertEqual(stats["too_late"], 0)


class Late(unittest.TestCase):
    def test_gap_is_filled_and_traffic_recalculated(self):
        series, stats = process([row(1, 0, 100), row(3, 2, 300)])
        merge_rows({"S1-1": series}, [row(9, 1, 150)], COLS, stats)
        self.assertEqual([series[s][1] for s in (0, 1, 2)], [0, 50, 150])

    def test_late_row_replaces_only_with_higher_ingest_seq(self):
        series, stats = process([row(5, 0, 0), row(6, 1, 70)])
        merge_rows({"S1-1": series}, [row(2, 1, 40)], COLS, stats)
        self.assertEqual(series[1][1], 70)
        merge_rows({"S1-1": series}, [row(8, 1, 90)], COLS, stats)
        self.assertEqual(series[1][1], 90)


class Incidents(unittest.TestCase):
    def test_two_down_slots_are_not_an_incident(self):
        self.assertEqual(down_runs(marks(5, 6)), [])
        self.assertEqual(down_runs(marks(5, 6, 7)), [(5, 8)])

    def test_missing_slot_breaks_a_run(self):
        self.assertEqual(down_runs(marks(5, 7)), [])

    def test_overlap_on_a_site_counts_once(self):
        found = merge_by_site({"S1-1": marks(1, 2, 3), "S1-2": marks(3, 4, 5), "S2-1": marks(1, 2, 3)})
        self.assertEqual(len(found), 2)

    def test_back_to_back_runs_do_not_overlap(self):
        found = merge_by_site({"S1-1": marks(1, 2, 3), "S1-2": marks(4, 5, 6)})
        self.assertEqual(len(found), 2)

    def test_planned_needs_to_be_fully_inside(self):
        inc = {"site": "S1", "start": 2, "end": 5}
        self.assertTrue(is_planned(inc, {"S1": [(600, 1500)]}))
        self.assertFalse(is_planned(inc, {"S1": [(600, 1200)]}))


class Sleeping(unittest.TestCase):
    def two_days(self, quiet_day1, quiet_day2):
        series = {t: (UP, 1000, None, 300) for t in range(576)}
        for t in list(quiet_day1) + [t + 288 for t in quiet_day2]:
            series[t] = (UP, 0, None, 300)
        return find_sleeping({"S1-1": series}, SETTINGS)

    def test_new_silence_is_flagged(self):
        self.assertEqual(len(self.two_days([], range(100, 150))), 1)

    def test_daily_quiet_is_not_flagged(self):
        self.assertEqual(self.two_days(range(0, 72), range(0, 72)), [])


class Prb(unittest.TestCase):
    def test_ratio_vendor_becomes_percentage(self):
        series = {"S1-1": {0: (UP, 0, 0.25, 300)}}
        normalise_prb(series, {"S1-1": {"vendor": "BRAVO"}}, ["BRAVO"])
        self.assertEqual(series["S1-1"][0][2], 25)

    def test_data_wins_if_vendor_already_sends_percentage(self):
        series = {"S1-1": {0: (UP, 0, 25.0, 300)}}
        warnings = normalise_prb(series, {"S1-1": {"vendor": "BRAVO"}}, ["BRAVO"])
        self.assertEqual((series["S1-1"][0][2], len(warnings)), (25.0, 1))


class Contract(unittest.TestCase):
    def test_every_api_document_has_handover_ref(self):
        results = {"summary": {}, "incidents": [], "sleeping": [], "cells": [],
                   "traffic": {"bytes": [], "down_cells": []}}
        api = Api(results, "NOC-4856")
        for path in ("/api/summary", "/api/incidents", "/api/sleeping",
                     "/api/traffic", "/api/map", "/api/cells/none", "/api/nope"):
            self.assertEqual(api.get(path)[1]["handover_ref"], "NOC-4856", path)


if __name__ == "__main__":
    unittest.main()
