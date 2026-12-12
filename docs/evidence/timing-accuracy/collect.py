"""Check completed guard windows, then reduce complete, non-overlapping units."""

import argparse
import csv
import gzip
import itertools
import json
import os
from collections import defaultdict
from pathlib import Path

from experiment import CLIENT, GAPS, SERVER, WIDTHS, plan
from scoring import summarize, verdict


def check_window(lines, unit):
    stops = [line.split() for line in lines if f" stop {unit} " in line]
    if len(stops) != 1:
        return "unconfirmed"
    if any(field.startswith("overlap=") for field in stops[0]):
        return "overlap"
    if "exit=0" not in stops[0]:
        return "interrupted"
    return "accepted"


def inventory(data, log):
    prefix = os.environ["OP_PROJECT"] + "/"
    with log.open() as source:
        stops = [line for line in source if f" stop {prefix}timing-" in line]
    accepted = {}
    audit = []
    for path in sorted((data / "runs").glob("timing-*/meta.json")):
        meta = json.loads(path.read_text())
        unit = meta["unit"]
        key = meta["width"], meta["gap"]
        if (unit != prefix + path.parent.name or
                not unit.startswith(f"{prefix}timing-{key[0]}-{key[1]}-") or
                tuple(meta["client"]) != CLIENT or tuple(meta["server"]) != SERVER):
            raise ValueError(f"invalid unit metadata in {path}")
        status = check_window(stops, unit)
        audit.append(dict(attempt=path.parent.name, status=status,
                          kernel=meta["kernel"], revision=meta["revision"]))
        if status == "accepted":
            if key in accepted:
                raise ValueError(f"multiple accepted attempts for {key}")
            accepted[key] = path.parent
    return accepted, audit


def reduce_unit(directory, key):
    groups = defaultdict(list)
    configs = list(plan(*key))
    if sorted(p.name for p in directory.glob("*.json.gz")) != [f"{i:02}.json.gz" for i in range(len(configs))]:
        raise ValueError("wrong number or indices of trials")
    for index, cfg in enumerate(configs):
        with gzip.open(directory / f"{index:02}.json.gz", "rt") as source:
            raw = json.load(source)
        if raw["cfg"] != cfg:
            raise ValueError(f"trial does not match the load plan at {directory.name}/{index}")
        groups[cfg["size"], cfg["split"], cfg["client"]].append(raw)

    for (size, split, client), pair in groups.items():
        fields = dict(width=key[0], gap_ms=key[1], event_bytes=size, split=split, client=client)
        rounds = [summarize([raw]) for raw in pair]
        for i, row in enumerate(rounds, 1):
            yield dict(**fields, rep=i, **row)
        yield dict(**fields, rep="both", **summarize(pair),
                   ttft=verdict(rounds, "ttft"), itl=verdict(rounds, "itl"))


def save(path, rows):
    with path.open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: f"{v:.9g}" if isinstance(v, float) else v for k, v in row.items()})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("windows", type=Path)
    parser.add_argument("--pending", action="store_true")
    args = parser.parse_args()
    data = Path(os.environ["TIMING_DATA"]).resolve()
    accepted, audit = inventory(data, args.windows)
    missing = [k for k in itertools.product(WIDTHS, GAPS) if k not in accepted]
    if args.pending:
        for width, gap in missing:
            print(width, gap)
        return
    if missing:
        raise SystemExit(f"unconfirmed units {missing}")
    if len({(a["revision"], a["kernel"]) for a in audit if a["status"] == "accepted"}) != 1:
        raise SystemExit("mixed revisions or kernels")
    rows = [row for key in sorted(accepted) for row in reduce_unit(accepted[key], key)]
    output = data / "summary"
    output.mkdir(exist_ok=True)
    save(output / "windows.csv", audit)
    save(output / "rounds.csv", [r for r in rows if r["rep"] != "both"])
    save(output / "cells.csv", [r for r in rows if r["rep"] == "both"])


if __name__ == "__main__":
    main()
