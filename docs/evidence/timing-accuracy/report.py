"""Render the concurrency table from paired cell summaries."""

import csv
import itertools
import sys
from collections import Counter
from pathlib import Path

from experiment import CLIENTS, GAPS, WIDTHS


def table(rows):
    cells = {}
    for row in rows:
        key = (int(row["width"]), row["client"], int(row["gap_ms"]),
               int(row["event_bytes"]), row["split"])
        if key in cells or row["rep"] != "both":
            raise ValueError(f"expected one paired row per cell: {key}")
        cells[key] = row
    modes = list(itertools.product(GAPS, (100, 4096), ("False", "True")))
    if len(cells) != len(WIDTHS) * len(CLIENTS) * len(modes):
        raise ValueError("wrong cell count")

    yield ("| Width | Client | TTFT p50 | TTFT p99 | ITL p50 | ITL p99 | "
           "CPU ms/attempt | TTFT W/A/U/I | ITL W/A/U/I | Failed/offered | T/P |")
    yield "| ---: | --- | ---: | ---: | ---: | ---: | ---: | --- | --- | ---: | --- |"
    for width, client in itertools.product(WIDTHS, CLIENTS):
        group = [cells[width, client, *m] for m in modes]

        def span(field):
            values = [float(r[field]) for r in group if r[field] != ""]
            if not values:
                return "—"
            return f"{min(values):.3f}–{max(values):.3f}"

        def counts(field):
            labels = Counter(r[field] for r in group)
            order = ("within", "above", "uncertain", "incomplete")
            if labels.keys() - set(order):
                raise ValueError(f"unknown verdict in {field}")
            return "/".join(str(labels[k]) for k in order)

        def total(field):
            return sum(int(r[field]) for r in group)

        yield "| " + " | ".join([
            f"{width:,}", {"go": "Go", "python": "Python", "rust": "Rust"}[client],
            *(span(f"{metric}_abs_ms_p{q}") for metric in ("ttft", "itl") for q in (50, 99)),
            span("cpu_ms_per_attempt"), counts("ttft"), counts("itl"),
            f"{total('failed'):,}/{total('attempts'):,}",
            f"{total('timeouts'):,}/{total('process_timeout_attempts'):,}",
        ]) + " |"


if __name__ == "__main__":
    with Path(sys.argv[1]).open(newline="") as source:
        print("\n".join(table(csv.DictReader(source))))
