import copy
import gzip
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from collect import check_window, reduce_unit
from experiment import CLIENTS, GAPS, WIDTHS, plan
from scoring import percentiles, reconcile, summarize, verdict


def synthetic(width=2):
    """Inputs for arithmetic and failure tests only."""
    clients, servers = [], []
    for i in range(-1, width):
        start = 1_000_000_000 + 2_000_000 * i
        clients.append(dict(id=i, start=start, text="abcdefgh", tokens=8,
                            ttft=.013, itl=[.004] + [.005] * 6))
        events = []
        for j in range(8):
            send = start + 10_000_000 + 5_000_000 * j
            events.append(dict(send=send, end=send + 200_000))
        servers.append(dict(id=i, ready=start + 1_000_000, events=events))
    return dict(cfg=dict(client="go", width=width, waves=1, split=False), faults=[],
                client=dict(rows=clients, cpu_ns=6_000_000, bracket_ns=100, drift_ns=-50),
                server=servers[::-1])


class TestTiming(unittest.TestCase):
    def test_pair_by_id_and_subtract_actual_gaps(self):
        raw = synthetic()
        failures, samples = reconcile(raw)
        self.assertFalse(failures)
        self.assertEqual(samples[0], ("ttft", 3_000_000, 2_700_000, 10_000_000, 200_000))
        self.assertEqual(samples[1], ("itl", -1_000_000, 800_000, 5_000_000, 200_000))
        summary = summarize([raw, raw])
        self.assertEqual(summary["cpu_ms_per_attempt"], 3)
        self.assertEqual(summary["ttft_abs_pct_p99"], 30)
        self.assertEqual(summary["itl_abs_ms_p50"], 0)
        self.assertEqual(summary["itl_n"], 28)
        self.assertEqual(summary["itl_abs_ms_p99"], 1)
        self.assertEqual(summary["ttft_lower_ms_p99"], 2.7)
        self.assertEqual(verdict([summary, summary], "ttft"), "above")
        self.assertEqual(verdict([summary, summary], "itl"), "within")
        self.assertEqual(percentiles(range(100)), (49, 98))

    def test_uncertainty_and_timeout(self):
        raw = synthetic()
        raw["client"]["rows"][1]["ttft"] = .0111
        raw["client"]["rows"][2]["ttft"] = .0111
        uncertain = summarize([raw])
        self.assertEqual(verdict([uncertain, uncertain], "ttft"), "uncertain")
        raw["client"]["rows"][2]["error"] = "deadline exceeded"
        broken = summarize([raw])
        self.assertEqual(broken["timeouts"], 1)
        self.assertEqual(broken["failed"], 1)
        self.assertEqual(broken["ttft_n"], 1)
        self.assertEqual(verdict([uncertain, broken], "ttft"), "incomplete")
        raw["faults"] = ["client_timeout"]
        lost = summarize([raw])
        self.assertEqual(lost["failed"], 2)
        self.assertIsNone(lost["cpu_ms"])
        self.assertIsNone(lost["ttft_abs_ms_p99"])
        self.assertIn("process_timeout=2", lost["failures"])

    def test_python_timeout_uses_terminal_exception(self):
        trace = ("Traceback (most recent call last):\n"
                 "    req, traces=traces, timeout=real_timeout\n")
        for terminal, timeout in [
            ("aiohttp.client_exceptions.ClientConnectorError: Connection refused", False),
            ("ConnectionResetError: Connection reset by peer", False),
            ("OSError: Too many open files", False),
            ("TimeoutError", True),
            ("aiohttp.client_exceptions.ConnectionTimeoutError: Connection failed", True),
        ]:
            for missing in (False, True):
                with self.subTest(terminal=terminal, missing=missing):
                    raw = synthetic(1)
                    raw["cfg"]["client"] = "python"
                    raw["client"]["rows"][1]["error"] = trace + terminal + "\n"
                    if missing:
                        raw["server"].pop(0)
                    result = summarize([raw])
                    reason = "timeout" if timeout else ("missing" if missing else "request")
                    self.assertEqual(result["failures"], reason + "=1")
                    self.assertEqual(result["timeouts"], int(timeout))
                    self.assertEqual(result["failed"], 1)
                    self.assertEqual(result["ttft_n"], 0)

    def test_reject_invalid_matches(self):
        raw = synthetic()
        for edit, counts in [
            (lambda c, s: c["rows"].pop(), {"missing": 1}),
            (lambda c, s: s.pop(0), {"missing": 1, "barrier": 1}),
            (lambda c, s: c["rows"].append(c["rows"][1]), {"duplicate": 1}),
            (lambda c, s: s.append(s[0]), {"duplicate": 1, "barrier": 1}),
            (lambda c, s: s[0].update(id=77), {"unexpected_id": 2}),
            (lambda c, s: s[0]["events"].pop(), {"payload": 1}),
            (lambda c, s: c["rows"][1].update(text="abcdabcd"), {"payload": 1}),
            (lambda c, s: c["rows"][1].update(tokens=7), {"payload": 1}),
            (lambda c, s: c["rows"][1]["itl"].pop(), {"payload": 1}),
            (lambda c, s: c["rows"][1].update(ttft=float("nan")), {"invalid_duration": 1}),
            (lambda c, s: c.update(drift_ns=-200_000), {"clock": 2}),
            (lambda c, s: s[-1].update(error="wave timeout"), {"warm_timeout": 2}),
            (lambda c, s: s[0]["events"][1].update(send=0), {"write_order": 1}),
            (lambda c, s: s[0]["events"][0].update(prefix=1), {"split": 1}),
            (lambda c, s: s[0].update(ready=1_011_000_000), {"barrier": 2}),
        ]:
            with self.subTest(expected=counts):
                trial = copy.deepcopy(raw)
                edit(trial["client"], trial["server"])
                failures, rows = reconcile(trial)
                self.assertEqual(failures, counts)
                self.assertEqual(len(rows), (2 - sum(counts.values())) * 8)

    def test_wave_overlap_and_watchdog(self):
        raw = synthetic()
        raw["cfg"].update(width=1, waves=2)
        self.assertEqual(reconcile(raw)[0], {"overlap": 1})
        raw["faults"].append("client_timeout")
        self.assertEqual(summarize([raw])["process_timeout_attempts"], 2)

    def test_balanced_order_and_load(self):
        first = Counter()
        for width in WIDTHS:
            for gap in GAPS:
                configs = list(plan(width, gap))
                self.assertEqual(len(configs), 24)
                for i in range(0, 24, 6):
                    group = configs[i:i+6]
                    clients = [c["client"] for c in group]
                    self.assertEqual(clients[:3], clients[5:2:-1])
                    self.assertCountEqual(clients[:3], CLIENTS)
                    self.assertEqual(len({(c["split"], c["size"]) for c in group}), 1)
                    self.assertGreaterEqual(group[0]["waves"] * width, 50)
                    first[clients[0]] += 1
        self.assertEqual(set(first.values()), {20})

    def test_stop_and_archive(self):
        unit = "project/timing-1-5-a"
        good = f"date stop {unit} exit=0 load=0"
        self.assertEqual(check_window([good], unit), "accepted")
        self.assertEqual(check_window([good + " overlap=other"], unit), "overlap")
        self.assertEqual(check_window([good.replace("exit=0", "exit=76")], unit), "interrupted")
        self.assertEqual(check_window([good, good], unit), "unconfirmed")
        self.assertEqual(check_window([], unit), "unconfirmed")
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for i, cfg in enumerate(plan(1, 5)):
                raw = dict(cfg=cfg, faults=["client_exit"], client={}, server=[])
                with gzip.open(directory / f"{i:02}.json.gz", "wt") as stream:
                    json.dump(raw, stream)
            cells = list(reduce_unit(directory, (1, 5)))
            self.assertEqual(len(cells), 36)
            self.assertTrue(all(r["attempts"] == r["failed"] for r in cells))
            with self.assertRaises(ValueError):
                list(reduce_unit(directory, (1, 20)))


if __name__ == "__main__":
    unittest.main()
