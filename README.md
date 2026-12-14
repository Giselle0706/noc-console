Receipt:DGP1.eyJ2IjoxLCJyIjoiMjMyMTQ2IiwibiI6Ikdpc2VsbGUgR2VvcmdlIFNhbGRhbmhhIiwicyI6MTc5NzIyNjgxODg3MSwiYSI6eyJhMSI6IjI3MzE3MyIsImEyIjoiNjkxOTIuMjUiLCJhMyI6IjE2IiwiYTQiOiI0Mi4wOCIsImE1IjoiTUg1OTk1LTEsTUg2MzU2LTMsTUg1MjExLTMsTUg4MTE0LTEsTUg0Nzk2LTIsTUgzMTE3LTMiLCJhNiI6IjY5MTk1LjA4MyIsImE3IjoiMTQifSwidCI6eyJhMSI6WzIzNDg3MDIsMjM1MzAzMl0sImEyIjpbMjM1OTM1MSwyMzY1MDI0XSwiYTMiOlsyMzY5NTU4LDIzNjk3NjVdLCJhNCI6WzIzNzMwODEsMjM3NTI3M10sImE1IjpbMjM5NDExNSwyMzk0MTE1XSwiYTYiOls1NDU0NTQ2LDU0NjUyNDFdLCJhNyI6WzU0Nzk2NzUsNTQ3OTgzNl19LCJjciI6NDcxNDc1MywiZyI6NTUyMTA2NH0.1494sz6

# Network shift handover console

Reads 48 hours of 5-minute counters from 480 mobile cells and shows the next
shift what broke, how much traffic was carried and which cells carry nothing.

## Run it

Needs Python 3.9 or newer. No packages to install.

```bash
# 1. Put kpi_5min.csv (plus the cell and maintenance files) in data/
#    No dataset? Make practice data:  python tools/generate_sample.py
python -m pipeline --data data --workers 4     # process
python -m pipeline --late data/kpi_late.csv    # add late rows, no full re-read
python server.py                               # open http://localhost:8000
python -m unittest                             # tests
python tools/benchmark.py --data data          # rows/s, 1 and 4 workers
python tools/audit.py --data data              # check data against the dictionary
```

On Mac or Linux use `python3`. If your column or file names differ, edit `config.json`.

## How it works

```
kpi_5min.csv -> reader (line by line) -> bounded queues -> N worker processes
             -> merge: site incidents, planned check, sleeping cells
             -> out/results.json -> server.py (JSON API) -> web/ console
```

* **Streaming.** The file is never loaded whole. Each cell always goes to the
  same worker. A worker keeps raw rows only for the last 2 hours; older ones are
  reduced to four values per cell per interval.
* **Memory** grows with cells x intervals (the history the map shows), not with
  duplicates or raw text. Queues are bounded, so a fast reader cannot pile up rows.
* **Late rows.** A full run saves `out/state.pkl`. `--late` loads it, applies R1 to
  the late rows and recalculates traffic, so the main feed is not read again.
* **Incidents** need 3 down intervals in a row (`min_down_intervals`).
* **Rules.** R1 to R7 are in `pipeline/worker.py` and `pipeline/rules.py`.
* **Units and time zones.** Maintenance times are read as India time. CHARLIE PRB
  is converted from 0-1 to 0-100, only if the data really is 0-1.
* **Sleeping cells.** For each day-2 reading, "normal" is the median of the same
  time of day on day 1 (+/- 10 minutes). A cell is flagged when it is available,
  normal is at least 5 MB, it carries 2% of normal or less, and this lasts 12
  readings (1 hour) in a row. Thresholds are in `config.json`. A cell quiet at
  the same time every day has a low "normal" and is not flagged.

## API

`/api/summary`, `/api/incidents`, `/api/sleeping`, `/api/traffic`, `/api/map`,
`/api/cells/<id>`. Every JSON document, including errors, has `handover_ref`.

## Speed

| Workers | Rows per second |
|---------|-----------------|
| 1 | 136,046 |
| 4 | 247,651 |

Measured on my dataset (278,585 rows) on a Windows machine with 8 CPU cores,
median of 3 runs. 4 workers are about 1.8 times faster, not 4 times, because one
process reads the file and has to pass every row to the workers.

## What is wrong in the data dictionary

The `prb_util` line says ALPHA and CHARLIE send a percentage and **BRAVO** sends
a ratio from 0 to 1. In the data it is **CHARLIE** that sends the ratio:

| Vendor | Cells | Highest value in the data | Unit |
|--------|-------|---------------------------|------|
| ALPHA | 195 | 99.5 | percentage |
| BRAVO | 198 | 99.5 | percentage |
| CHARLIE | 87 | 0.995 | ratio 0 to 1 |

This holds for every cell of each vendor. CHARLIE values are multiplied by 100
before averaging (R7).

## Other things the data showed

* 5,412 duplicate rows. 2,216 of them carry a different `dl_bytes_total`, so the
  highest `ingest_seq` rule (R1) changes the result.
* Maintenance times are India time, as documented. 10 windows were approved and
  5 incidents fall inside one; an approved window does not mean work happened.
* 6 cells were decommissioned. None sent rows after its decommission time, and
  their silence is not counted as missing.
* 6 sleeping-cell suspects, all on day 2: zero traffic, zero connected users and
  zero call attempts while available.

## What I cut

* No live updating: the pipeline finishes first, then the console shows the result.
* Results are a JSON file, not a database. History is one 48-hour window.
* Sleeping detection needs a previous day, so day 1 is not checked, and a cell
  that was already asleep on day 1 is missed.
* Partial sleep (traffic far below normal but not near zero) is not flagged.
* A traffic difference across a missing row is counted in the later interval.
* `drop_calls`, `call_attempts`, cluster and band are not shown in the console.
* The reader splits lines on commas to route them, so it assumes no quoted commas
  or line breaks inside fields before the cell ID column.
