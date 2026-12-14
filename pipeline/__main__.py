"""Command line:  python -m pipeline --data data --workers 4"""
import argparse
import json
from pathlib import Path

from .config import load_config
from .late import run_late
from .run import run


def main():
    parser = argparse.ArgumentParser(description="Process 5-minute cell counters.")
    parser.add_argument("--data", default="data", help="folder with kpi_5min.csv")
    parser.add_argument("--out", default="out/results.json")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--config", default=None)
    parser.add_argument("--late", default=None,
                        help="apply a file of late rows to the last full run")
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers must be at least 1")

    config = load_config(args.config)
    out = Path(args.out)
    state = out.with_name("state.pkl")
    if args.late:
        processed = run_late(args.data, args.late, config, state)
    else:
        processed = run(args.data, config, args.workers, state)
    results = {"handover_ref": config["handover_ref"], **processed}
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(results, f, separators=(",", ":"))

    s = results["summary"]
    print(f"rows               {s['data_quality']['rows']}")
    print(f"speed              {s['rows_per_second']} rows/s with {s['workers']} workers")
    print(f"window             {s['first_interval']} to {s['last_interval']}")
    print(f"cells              {s['cell_count']}")
    print(f"total traffic      {s['total_gb']} GB")
    print(f"incidents          {s['incidents_total']} "
          f"({s['incidents_unplanned']} unplanned, {s['incidents_planned']} planned)")
    print(f"sleeping suspects  {', '.join(x['cell'] for x in results['sleeping']) or 'none'}")
    print(f"data quality       {s['data_quality']}")
    for warning in s["warnings"]:
        print("WARNING:", warning)
    print(f"written            {out}")


if __name__ == "__main__":
    main()
