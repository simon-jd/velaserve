"""Validate balanced paired stream runs and print medians by revision."""
import itertools
import json
from pathlib import Path
import statistics as stats
import sys

base = "a281279eae3255d8837c1bd09905ab710c07262e"
middle = "5b35723de1a90a331300d6e91bcc842d84c6a7cb"
candidate = "915c10f4056ad898a1fa8636794098562be384dc"
revisions = (base, middle, candidate)
runs = list(map(json.loads, Path(sys.argv[1]).read_text().splitlines()))
if len(runs) != 54 or len({(r["go"], r["os"], r["arch"]) for r in runs}) != 1:
    raise ValueError("need all 54 measurements with a common platform")
for mode in ("memory", "http", "large"):
    subset = [r for r in runs if r["mode"] == mode]
    if len({r["dataset_sha256"] for r in subset}) != 1 or any(
        (r["profile"], r["streams"], r["frames"], r["clients"], r["procs"])
        != (False, 16384, 256, 32, 6) for r in subset
    ):
        raise ValueError("changed workload")
    orders = [tuple(r["sha"] for r in subset[i:i+3]) for i in range(0, len(subset), 3)]
    if sorted(orders) != sorted(itertools.permutations(revisions)):
        raise ValueError("unbalanced run order")
    for rev in revisions:
        side = [r for r in subset if r["sha"] == rev]
        rates = [r["streams_per_s"] for r in side]
        latencies = [stats.median(column) for column in zip(*(r["ms"] for r in side))]
        print(mode, rev[:7], "p50/p95/p99/p99.9 ms", *map(lambda x: round(x, 3), latencies),
              "streams/s", round(stats.median(rates), 2),
              "CV %", round(100*stats.stdev(rates)/stats.mean(rates), 2),
              "bytes/stream", round(stats.median(r["alloc_bytes_per_stream"] for r in side)))
