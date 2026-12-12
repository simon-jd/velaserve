"""One fresh fixture and client per trial. Only 'run' writes measurement data."""

import argparse
import gzip
import itertools
import json
import os
import platform
import re
import resource
import subprocess
from pathlib import Path

from scoring import reconcile

HERE = Path(__file__).resolve().parent
WIDTHS = (1, 32, 256, 1024, 2048)
GAPS = (5, 20, 50)
CLIENTS = ("go", "python", "rust")
SERVER = (4, 5, 6, 7, 20, 21, 22, 23)
CLIENT = (0, 1, 2, 3, 16, 17, 18, 19)


def plan(width, gap):
    unit = WIDTHS.index(width) * len(GAPS) + GAPS.index(gap)
    waves = (50 + width - 1) // width
    for j, (size, split) in enumerate(itertools.product((100, 4096), (False, True))):
        first = (4 * unit + j) % 3
        order = CLIENTS[first:] + CLIENTS[:first]
        for rep, clients in enumerate((order, order[::-1]), 1):
            for i, client in enumerate(clients):
                index = unit * 24 + j * 6 + (rep - 1) * 3 + i
                yield dict(width=width, gap=gap, size=size, split=split, waves=waves,
                           rep=rep, client=client, port=27600 + index % 100)


def pinned(cpus, *args):
    return ["taskset", "-c", ",".join(map(str, cpus)), *map(str, args)]


def trial(data, cfg, server_cpus, client_cpus):
    width, waves, gap = cfg["width"], cfg["waves"], cfg["gap"]
    period = 8 * gap + 75
    servers = pinned(server_cpus, data / "fixture", "-port", cfg["port"],
                     "-width", width, "-waves", waves, "-gap", gap, "-size", cfg["size"])
    if cfg["split"]:
        servers.append("-split")
    program = {
        "go": [data / "go-client"],
        "python": [data / "py/bin/python", "-B", HERE / "python_client.py"],
        "rust": [data / "chat/target/release/timing-chat"],
    }[cfg["client"]]
    command = pinned(client_cpus, *program, cfg["port"], width, waves, period)
    # No inherited credentials, proxy settings or external runtime overrides.
    env = {"PATH": os.environ["PATH"], "TIMING_DATA": str(data), "LC_ALL": "C.UTF-8"}
    raw = {"cfg": cfg, "server": [], "client": {}, "faults": []}
    with subprocess.Popen(servers, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env) as proc:
        ready = proc.stdout.readline()
        if ready == b"ready\n":
            try:
                result = subprocess.run(command, env=env, capture_output=True,
                                        timeout=40 + waves * period / 1000)
                if result.returncode:
                    raw["faults"].append("client_exit")
                    raw["stderr"] = result.stderr.decode(errors="replace")[-2000:]
                else:
                    raw["client"] = json.loads(result.stdout)
            except subprocess.TimeoutExpired:
                raw["faults"].append("client_timeout")
            except ValueError:
                raw["faults"].append("client_json")
        else:
            raw["faults"].append("startup")
        try:
            stdout, stderr = proc.communicate(timeout=25)
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout, stderr = proc.communicate()
            raw["faults"].append("server_timeout")
        if proc.returncode:
            raw["faults"].append("server_exit")
            raw["server_stderr"] = stderr.decode(errors="replace")[-2000:]
        else:
            try:
                raw["server"] = json.loads(stdout) or []
            except ValueError:
                raw["faults"].append("server_json")
    return raw


def smoke(data):
    cpus = sorted(os.sched_getaffinity(0))
    if len(cpus) < 2:
        raise RuntimeError("need separate development CPUs")
    for i, (client, split) in enumerate(itertools.product(CLIENTS, (False, True))):
        cfg = dict(width=2, waves=2, gap=5, port=27690 + i, rep=0,
                   size=4096 if split else 100, client=client, split=split)
        raw = trial(data, cfg, cpus[:1], cpus[-1:])
        failures, _ = reconcile(raw, functional=True)
        if failures:
            print(client, split, failures, raw.get("stderr", ""), raw.get("server_stderr", ""))
            for row in raw["client"].get("rows", [])[:2]:
                print(row.get("error", "")[:300])
            raise SystemExit(1)
        print(f"{client} {'split' if split else 'whole'}: content, usage, IDs and event counts OK")


def run(data, width, gap):
    unit = os.environ.get("OP_GUARD_UNIT", "")
    if not re.fullmatch(r"[\w.-]+/timing-" + f"{width}-{gap}" + r"-[\w.-]+", unit):
        raise SystemExit("expected guard unit timing-WIDTH-GAP-ATTEMPT")
    if not os.environ.get("OP_MEASURE_CPUS") or os.sched_getaffinity(0) != set(CLIENT + SERVER):
        raise SystemExit("unexpected measurement CPU set")
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft < 8192:
        resource.setrlimit(resource.RLIMIT_NOFILE, (8192, hard))

    target = data / "runs" / unit.split("/")[1]
    target.mkdir(parents=True, exist_ok=False)
    meta = dict(unit=unit, width=width, gap=gap, server=SERVER, client=CLIENT,
                kernel=platform.release(), revision=subprocess.check_output(
                    ["git", "-C", HERE, "rev-parse", "HEAD"], text=True).strip())
    (target / "meta.json").write_text(json.dumps(meta))
    for index, cfg in enumerate(plan(width, gap)):
        raw = trial(data, cfg, SERVER, CLIENT)
        with gzip.open(target / f"{index:02}.json.gz", "wt", compresslevel=3) as out:
            json.dump(raw, out, separators=(",", ":"))
        if "startup" in raw["faults"]:
            # No request was sent. A bind failure must not target another listener.
            raise SystemExit("fixture did not start")
    print("Recorded", target.name, "pending guard stop check")


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("smoke")
    launch = commands.add_parser("run")
    launch.add_argument("width", type=int, choices=WIDTHS)
    launch.add_argument("gap", type=int, choices=GAPS)
    args = parser.parse_args()
    data = Path(os.environ["TIMING_DATA"]).resolve()
    if args.action == "smoke":
        smoke(data)
    else:
        run(data, args.width, args.gap)


if __name__ == "__main__":
    main()
