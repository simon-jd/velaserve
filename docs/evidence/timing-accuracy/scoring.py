"""Join by case ID, never by completion order. All calculations use ns until export."""

import math
from collections import Counter, defaultdict

NS_PER_MS = 1_000_000
CLOCK_LIMIT = 100_000


def index(rows, n):
    table = defaultdict(list)
    for row in rows:
        i = row["id"]
        if type(i) is not int or not -1 <= i < n:
            raise ValueError("unexpected case ID")
        table[i].append(row)
    return table


def is_timeout(error):
    # The Python backend returns a traceback. Even a refused connection
    # can include a source line passing timeout=real_timeout to aiohttp.
    terminal = error.rstrip().rsplit("\n", 1)[-1]
    if terminal.partition(":")[0].endswith("TimeoutError"):
        return True
    message = terminal.lower()
    if "timed out" in message or "deadline exceeded" in message:
        return True
    return not error.startswith("Traceback ") and "timeout" in message


def check(c, s, split):
    if c["text"] != "abcdefgh" or c["tokens"] != 8 or len(c["itl"]) != 7 or len(s["events"]) != 8:
        return "payload"
    if not all(math.isfinite(x) and x >= 0 for x in [c["ttft"], *c["itl"]]):
        return "invalid_duration"
    last = s["ready"]
    if not 0 < c["start"] <= last:
        return "clock_order"
    for event in s["events"]:
        if split != ("prefix" in event):
            return "split"
        if not last < event.get("prefix", event["send"]) <= event["send"] <= event["end"]:
            return "write_order"
        last = event["end"]
    return None


def samples(c, s, uncertainty):
    last_send = last_end = c["start"]
    for i, (observed, event) in enumerate(zip([c["ttft"], *c["itl"]], s["events"], strict=True)):
        send, end = event["send"], event["end"]
        truth = send - last_send
        value = round(observed * 1e9)
        error = value - truth
        # Let the true send lie anywhere in each final write's bracket.
        # Only TTFT needs conversion of the client start to the server epoch.
        slack = uncertainty if i == 0 else 0
        lower = max(0, send - last_end - value - slack, value - (end - last_send) - slack)
        yield ("ttft" if i == 0 else "itl", error, lower, truth, end - send)
        last_send, last_end = send, end


def reconcile(raw, functional=False):
    cfg, client = raw["cfg"], raw["client"]
    width = cfg["width"]
    n = width * cfg["waves"]

    def reject(reason):
        return Counter({reason: n}), []

    if raw["faults"]:
        return reject("process_timeout" if any("timeout" in f for f in raw["faults"]) else "process")
    if type(client.get("cpu_ns")) is not int or client["cpu_ns"] <= 0:
        return reject("cpu")
    if cfg["client"] != "python":
        if (not 0 <= client["bracket_ns"] <= CLOCK_LIMIT or
                abs(client["drift_ns"]) + client["bracket_ns"] > CLOCK_LIMIT):
            return reject("clock")
    try:
        clients = index(client["rows"], n)
        servers = index(raw["server"], n)
    except ValueError:
        return reject("unexpected_id")

    def reason(i):
        if len(clients[i]) > 1 or len(servers[i]) > 1:
            return "duplicate"
        errors = [r["error"] for r in clients[i] + servers[i] if r.get("error", "").strip()]
        if any(is_timeout(error) for error in errors):
            return "timeout"
        if not clients[i] or not servers[i]:
            return "missing"
        if errors:
            return "request"
        return check(clients[i][0], servers[i][0], cfg["split"])

    warm = reason(-1)
    if warm:
        return reject("warm_" + warm)

    failures = Counter()
    matched = []
    # A delayed wave must not silently turn a low-width cell into a larger one.
    previous_end = 0
    for first in range(0, n, width):
        wave = range(first, first + width)
        reasons = {i: reason(i) for i in wave}
        ready = [servers[i][0]["ready"] for i in wave if len(servers[i]) == 1]
        latest = max(ready, default=0)
        barrier_bad = len(ready) != width or min(ready) <= 0 or any(
            servers[i][0]["events"][0].get("prefix", servers[i][0]["events"][0]["send"]) < latest
            for i in wave if not reasons[i]
        )
        crossing = any(clients[i][0]["start"] < previous_end for i in wave if not reasons[i])
        previous_end = max([previous_end] + [servers[i][0]["events"][-1]["end"]
                                             for i in wave if not reasons[i]])
        for i in wave:
            if reasons[i]:
                failures[reasons[i]] += 1
            elif barrier_bad:
                failures["barrier"] += 1
            elif crossing:
                failures["overlap"] += 1
            elif not functional:
                matched.extend(samples(clients[i][0], servers[i][0], CLOCK_LIMIT))
    return failures, matched


def percentiles(values):
    ordered = sorted(values)
    if not ordered:
        return None, None
    return tuple(ordered[math.ceil(p * len(ordered) / 100) - 1] for p in (50, 99))


def summarize(trials):
    counts = Counter()
    rows = []
    attempts = 0
    cpus = []
    for raw in trials:
        cfg = raw["cfg"]
        attempts += cfg["waves"] * cfg["width"]
        failures, matched = reconcile(raw)
        counts.update(failures)
        rows.extend(matched)
        if not raw["faults"] and raw["client"].get("cpu_ns", 0) > 0:
            cpus.append(raw["client"]["cpu_ns"])
    failed = counts.total()
    if len(rows) != 8 * (attempts - failed):
        raise ValueError("sample count mismatch")
    cpu = sum(cpus) / NS_PER_MS if len(cpus) == len(trials) else None
    result = dict(attempts=attempts, failed=failed, timeouts=counts["timeout"],
                  process_timeout_attempts=counts["process_timeout"],
                  failures=" ".join(f"{k}={v}" for k, v in sorted(counts.items())),
                  cpu_ms=cpu, cpu_ms_per_attempt=cpu / attempts if cpu is not None else None)

    def report(name, values, divisor=NS_PER_MS):
        for q, value in zip((50, 99), percentiles(values)):
            result[f"{name}_p{q}"] = value / divisor if value is not None else None

    for metric in ("ttft", "itl"):
        group = [row for row in rows if row[0] == metric]
        result[metric + "_n"] = len(group)
        report(metric + "_signed_ms", [r[1] for r in group])
        report(metric + "_abs_ms", [abs(r[1]) for r in group])
        report(metric + "_abs_pct", [abs(r[1]) * 100 / r[3] for r in group], 1)
        report(metric + "_lower_ms", [r[2] for r in group])
        report(metric + "_ref_ms", [r[3] for r in group])
    report("write_ms", [r[4] for r in rows])
    return result


def verdict(rounds, metric):
    if len(rounds) != 2 or any(r["failed"] for r in rounds):
        return "incomplete"
    if all(r[metric + "_abs_ms_p99"] <= 1 for r in rounds):
        return "within"
    if all(r[metric + "_lower_ms_p99"] > 1 for r in rounds):
        return "above"
    return "uncertain"
