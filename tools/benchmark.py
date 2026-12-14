"""Rows per second with 1 and 4 workers:  python tools/benchmark.py --data data"""
import argparse
import os
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.config import load_config  # noqa: E402
from pipeline.run import run             # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="data")
    parser.add_argument("--repeat", type=int, default=3)
    args = parser.parse_args()
    config = load_config()
    print(f"CPU cores: {os.cpu_count()}   (median of {args.repeat} runs, whole pipeline)")
    for workers in (1, 4):
        speeds = [run(args.data, config, workers)["summary"]["rows_per_second"]
                  for _ in range(args.repeat)]
        print(f"{workers} worker(s): {int(statistics.median(speeds)):,} rows/s")


if __name__ == "__main__":
    main()
