# Stream measurement cost

The Go client parsed 10,863 → 11,982 complete HTTP streams/s (+10.3%) and cut HTTP p99 by 19.6% in a 32-client loopback replay. HTTP median latency rose by 18.2%. The parser allocates less in every measured workload. These results cover client measurement with a local SSE producer. The [GPU placement gate](docs/gate-status.md) remains unrun.

## Experiment

A review of the retention benchmark, the timing-accuracy runs, the stream code and history through the baseline found that every measurement decoded full strings even after text retention was disabled. No issue was returned by the repository issue query. The two questions were whether a client could record the same decisions without these strings and whether small deltas needed a 64 KiB initial buffer.

| Arm | Source |
| --- | --- |
| A, original measurement mode | `a281279eae3255d8837c1bd09905ab710c07262e` |
| B, JSON presence only | `5b35723de1a90a331300d6e91bcc842d84c6a7cb` |
| C, presence and growable 4 KiB initial buffer | `915c10f4056ad898a1fa8636794098562be384dc` |
| Shared stream generator and timers | `043172fe9bf6270eb9fd2e25be32d420ca8c0661` |

MacBook Pro M3 Pro, 6 performance and 6 efficiency cores, 36 GB RAM, macOS 27.0.1 (26A434), arm64, Go 1.27.1, `go build -trimpath`, GOMAXPROCS=6. Each fresh process warms 128 streams, forces GC, measures 16,384 streams with 32 closed-loop clients and cools down with 64. No requests are removed. All six permutations of A, B and C ran for each workload. The [54 timed runs](docs/evidence/stream-parser/runs.jsonl) use the median of six runs per cell, with nearest ranks within each run. CV uses sample standard deviation divided by the mean. [Nine profile passes](docs/evidence/stream-parser/profiles.jsonl) are separate.

Each stream has a role event, 256 deltas, usage with a cache count and DONE. Short deltas include escaped and multilingual text. The HTTP case uses these exact bytes through Go HTTP/1.1 on loopback, flushing the first delta and each subsequent group of 16, and includes request, body, validation, draining and close. Two parser-only controls use memory readers. The large case exercises 256 × 4,096-byte content fields. There is no model or inter-token sleep.

| Input | Arm | P50 / P95 / P99 / P99.9, ms | Streams/s | CV | Allocated B/stream |
| --- | --- | --- | ---: | ---: | ---: |
| HTTP | A | 1.706 / 8.463 / 12.269 / 17.272 | 10,863 | 8.27% | 110,792 |
| HTTP | B | 1.777 / 8.520 / 12.253 / 17.458 | 10,777 | 3.54% | 110,276 |
| HTTP | C | 2.017 / 6.700 / 9.860 / 13.796 | 11,982 | 1.87% | 48,590 |
| Short | A | 0.312 / 3.019 / 46.373 / 132.486 | 15,621 | 3.58% | 103,383 |
| Short | B | 0.312 / 3.002 / 46.299 / 146.363 | 15,653 | 4.20% | 102,873 |
| Short | C | 0.309 / 0.881 / 39.269 / 173.200 | 16,342 | 3.32% | 41,380 |
| Large | A | 1.717 / 25.520 / 210.895 / 473.178 | 3,124 | 4.76% | 1,156,828 |
| Large | B | 1.532 / 25.612 / 205.065 / 490.414 | 3,644 | 0.86% | 108,147 |
| Large | C | 1.550 / 43.311 / 174.050 / 432.235 | 3,534 | 10.94% | 54,889 |

## Profiles and trade-offs

- The [allocation profile](docs/evidence/stream-parser/pprof.txt) attributed 89.95% of original large-stream allocations to JSON string construction. B keeps only a presence marker after the standard decoder validates the value. Large-stream allocations fell 90.7% and throughput improved in six of six pairs. HTTP throughput barely moved.
- In short memory streams, the parser's direct allocations and reflected slice growth accounted for 86.79% of sampled bytes. C grows the measurement scanner from 4 KiB within the unchanged event cap. A to C cut HTTP allocations by 56.1% and large-stream allocations by 95.3%. HTTP GC cycles fell from a median 474.5 to 235.5. Every pair improved HTTP rate and p99. The two-sided exact sign test for HTTP throughput gives p = 0.03125 assuming independent equiprobable signs. All runs share a host.
- Smaller reads carry costs. HTTP median time to first content rose from 1.187 to 1.470 ms. Large-stream p95 rose from 25.5 to 43.3 ms and short memory p99.9 worsened. A pilot reusing 64 KiB buffers did not improve HTTP tail latency and was removed. C targets allocation pressure and concurrent HTTP tails. B remains faster at the median rate for large streams. Short memory rates rose in five of six A/C pairs.
- HTTP profiling includes the client and the server in one address space. The original syscall leaf and JSON decoder accounted for 54.82% and 27.84% of CPU samples respectively. C's syscall leaf reached 91.71%. Even eliminating all remaining user CPU at that mix would reduce sampled CPU by only 8.29%. A profile is a sample, especially on macOS. Allocation totals measure cumulative heap traffic.

## Correctness and reproduction

The reader still checks event limits, UTF-8, JSON grammar, usage snapshots and terminal errors. Full-text mode retains its content. A decoding error reruns the original typed decoder to preserve diagnostics. The fixed corpus compares the ordered digests of 2,048 outputs including bodies, partial observations and error messages across all three revisions. The digests matched within each of Go 1.26.12 and 1.27.1. The two Go versions can report different diagnostics.

Use a full clone with Go, Python 3, Git and tar. From the repository root, run the first command in a fresh output directory to reproduce the profiles, timings and corpus comparisons.

~~~bash
bash scripts/stream-perf.sh stream-results
python3 scripts/summarize-streams.py docs/evidence/stream-parser/runs.jsonl
go test -race ./internal/openai -count=5
go test ./internal/openai -run '^$' -fuzz '^FuzzStreamModes$' -fuzztime 15s -parallel=2
go test ./internal/openai -run '^$' -bench BenchmarkStreamRetention -benchmem
VELASERVE_ALLOW_NO_DOCKER=1 VELASERVE_SKIP_DOCKER=1 bash scripts/verify-stage1.sh
~~~

The Mac run used the same non-container checks as the stage-one CI job because Docker was unavailable there. [CI passed all seven jobs](https://github.com/simon-jd/velaserve/actions/runs/50541879025).

A separate [Arm B smoke test](docs/evidence/stream-parser/kind-smoke.txt) passed on Ubuntu 26.04.1, Go 1.27.3 and revision `76023743ac18032b481fbb6a950099c487294229`. It booted three Kind nodes, eight simulator replicas and the pinned router. The Envoy Gateway returned a complete SSE stream, the Go integration test passed and the scheduler logged an observation. The cluster name, Docker network, image names, kubeconfig and loopback port were isolated for the run. All three test nodes were removed afterward. These are simulator checks. They do not establish GPU behavior.

To repeat the smoke test on an unused Docker host with kubectl and the repository prerequisites, run `bash hack/kind-up.sh arm-b` and then `bash hack/kind-down.sh` to remove the test cluster.
