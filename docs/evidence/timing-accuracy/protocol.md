# Streaming timing accuracy protocol

This protocol fixes the load, scoring and stopping rules before collecting
data. The [coverage survey](upstream.md) explains why the experiment uses
one text delta per event.

## Question and scope

How far do client-reported time to first token (TTFT) and inter-token
latency (ITL) depart from the same stream's actual server sends? Measure
the three HTTP chat request paths on CPU over loopback. The comparison
includes request construction from each client's own start, transport,
scheduling and parsing. It excludes command startup, dataset preparation,
tokenization, model inference and CLI-level scheduling. There is no GPU,
external inference endpoint or API credential.

| Client | Code under test | Observation |
| --- | --- | --- |
| VelaServe Go | `bench.Client.RunGroup` with one child per independent group, `openai.ReadStream` | Existing child TTFT. An experimental Go build overlay collects the same pre-decode `eventAt` only on semantic deltas. Differences give instrumented ITL. The production API has no ITL series. |
| `vllm bench serve` Python | `ASYNC_REQUEST_FUNCS["openai-chat"]` from `vllm/benchmarks/lib/endpoint_request_func.py` | Original `start_time`, `ttft`, `itl` from the unmodified module with aiohttp and asyncio. |
| `vllm-bench` Rust | `OpenAIChatBackend::send_request` in `rust/src/bench/src/backends/openai_chat.rs` | Original `ttft` and `itl`. Export the original `st` into `start_time` after the request. Use reqwest HTTP/1.1, multithread Tokio and mimalloc. |

[prepare.py](prepare.py) reads both upstream paths from Git object
`926d5b192cb02c7aa6d46535c6791408bf7fca71`. It builds just the Rust chat
backend, its headers, data types and SSE reader, without the other backends,
native TLS or engine dependencies. The request function returns its errors
through the output, so the small crate uses an infallible result alias.
No upstream checkout or VelaServe product file is patched in place. The
adapters replace each CLI's arrival scheduler to offer the same arrivals
and collect per-request samples before any filtering or aggregation.

## Workload

Cross every row with each target interval (5, 20, 50 ms), each encoded
event size (100, 4,096 bytes) and both write modes (whole, split). Each
cell runs all three clients twice, for 360 trials. A guarded unit fixes
width and interval and contains 24 trials.

| Concurrent requests per wave | Waves per trial | Requests per trial | TTFT samples per client and cell across both trials if complete |
| ---: | ---: | ---: | ---: |
| 1 | 50 | 50 | 100 |
| 32 | 2 | 64 | 128 |
| 256 | 1 | 256 | 512 |
| 1,024 | 1 | 1,024 | 2,048 |
| 2,048 | 1 | 2,048 | 4,096 |

* Use a fresh fixture and client process per trial. Run one excluded
  request (ID −1) to warm the same code path. All requests use a fresh
  HTTP/1.1 connection with `Connection: close`, one user message
  `case-<id>`, eight requested outputs and streamed usage. The fixture
  never routes on client type. ID numbering restarts for each trial.
* Offer fixed-rate, open-loop **waves**. At time zero and every
  `8 × target interval + 75 ms` release the entire wave, independent of
  previous completions. There is no concurrency semaphore, retry or
  completion-driven refill. At high widths this is a single burst.
  The server waits for all distinct IDs in the wave to finish writing
  response headers before sending any content. This ensures overlapping
  streams even when connections open slowly. Barrier wait contributes
  to both the reference and observed TTFT. Absolute TTFT here has no
  model-serving interpretation.
* Send `a` through `h` as separate nonempty deltas. Size includes
  `data: `, JSON with a padding field, and two LF bytes. After the
  previous send, sleep for the target gap before the next send, including
  a gap after barrier release. Split mode sleeps for the gap minus 1 ms,
  writes half the frame ending inside incomplete JSON, waits 1 ms, then
  writes the remainder. Both modes finish with a separate usage event
  and `[DONE]`. Neither contributes a timing sample. Writes are socket
  calls, with no assumption of matching packet or read boundaries.
* Enumerate widths and intervals in table order, then sizes ascending and
  whole before split. Rotate Go, Python, Rust left by the zero-based cell
  index modulo three. Reverse that order on the second pass of each cell.
  Each client leads 20 of the 60 first passes.

## Reference and error

All absolute times use Linux `CLOCK_MONOTONIC` on the same host. For each
content event the fixture records the time just before its final socket
write (`S[i]`) and immediately after return (`E[i]`). Split events also
record the first write start. No client can parse the complete JSON from
that prefix. The reference is the start of the final write. Its duration
captures uncertainty due to blocking or preemption. It cannot identify
the exact instant the kernel delivered the last byte.

For each request let `A` be its own client TTFT start on this clock.
Python uses monotonic `perf_counter`. Rust maps its original `Instant`
to the epoch. Go maps the original UTC `DispatchedAt` without changing the
production wall-clock duration arithmetic. For each mapping use the
narrowest of 32 bracketing reads, and recheck after the trial. Reject
a trial if the absolute drift plus larger bracket exceeds 100 microseconds.
A wall-clock step that reverses within a trial could escape this check.

| Metric | Reference in ns | Signed error in ns |
| --- | --- | --- |
| TTFT | `S[0] - A` | `round(client_ttft_seconds × 1e9) - reference` |
| ITL for i = 1…7 | `S[i] - S[i-1]` | `round(client_itl_seconds[i-1] × 1e9) - reference` |

Report nearest-rank p50 and p99 (rank `ceil(n × p / 100)`, one-based)
of signed and absolute errors in milliseconds and absolute error as a
percentage of its paired reference. Include reference and write-duration
percentiles. Pool equal-weight individual samples within each cell, keeping
the two rounds separately too. Never subtract percentiles or use the
configured gap as a reference. Report client process CPU (user plus system
across threads) in ms and ms per offered request, from just before wave
scheduling through joining measured requests. This includes adapter work,
excludes warmup, process launch and result serialization, and gives no
estimate of server CPU.

## Decision and stopping rules

The practical noise band is **1 ms** at p99, one fifth of the smallest
target gap. This is a fixed reporting threshold, not a statistical test.
For a conservative cross-check, compute each observation's distance to the
range of possible references if each final write can land anywhere in its
bracket. For TTFT the range is `[S[0]-A-0.1 ms, E[0]-A+0.1 ms]` for
all clients. For ITL it is `[S[i]-E[i-1], E[i]-S[i-1]]`. Distance is
zero inside the range. Apply these rules separately to TTFT and ITL.

1. Any failure in either round makes the cell **incomplete**. Keep its
   successful samples descriptive only.
2. If p99 absolute error is at most 1 ms in both rounds, label **within**.
3. If p99 distance to the range exceeds 1 ms in both rounds, label **above**.
4. Otherwise label **uncertain**. A single large tail or a long server
   write cannot establish a repeatable discrepancy by itself.

Small cells have coarse tails. For 50 or 64 requests the per-round TTFT
p99 is the maximum. A delay relative to a server write alone cannot prove
a parser defect. If all metrics are within the band and the survey has no
independent gap, stop at reporting. Investigate an upstream candidate only
with a stable independent reproduction and a fresh duplicate search.

## Accounting

* Join by trial and ID. Check uniqueness, dispatch before header readiness,
  the wave barrier, write order, split shape, exact text, usage of eight
  output tokens, eight server events, seven finite nonnegative ITLs and a
  finite nonnegative TTFT. Reject missing or duplicate matches. Mark a
  later wave overlapping the previous valid final writes as failed.
  An unexpected ID, invalid warmup, clock check or process failure invalidates
  the trial. No failed observation receives a made-up latency.
* The wave gate waits up to 5 s per handler. Each request has a 15 s
  client timeout. The client watchdog allows 40 s plus the scheduled
  periods. Keep the full offered denominator, failures by reason, detected
  request timeouts and attempts lost to a process timeout. An opaque
  transport error stays a request failure. CPU is unavailable if a process
  failed. A failed trial stays in its slot without a retry.
* The guard runs one unit at a time. Each attempt has its own directory.
  Keep interrupted or overlapping units in the window audit and repeat the
  unit with a new attempt ID. Only a unique successful stop with no overlap
  qualifies. [collect.py](collect.py) checks the load plan and paired order,
  rejects multiple eligible copies, and requires all 15 units from the
  same revision and kernel before producing the tables.
