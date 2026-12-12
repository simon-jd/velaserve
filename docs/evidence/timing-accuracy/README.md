# Streaming timing accuracy on CPU

How closely do VelaServe Go and the Python and Rust vLLM chat request
paths track the server's first output and the gaps between later outputs?
The [stream survey](upstream.md) identifies which cases upstream already
tests. Its checks on output and interval counts leave timing open.

## Results by concurrency

Pending measurement. The [protocol](protocol.md) fixes the 1 ms band,
load matrix and two-round decisions before the first run.

Each row spans 12 combinations of target gap (5, 20 or 50 ms), event
size (100 or 4,096 bytes) and whole or split writes. Each range is the
minimum and maximum of **cell** estimates. Within a cell, pool samples
from the two rounds for the absolute error percentiles (ms) and divide
total client CPU by attempts. Only available estimates enter ranges.
W/A/U/I counts cells within the band, above it, uncertain and incomplete.
The decision uses both rounds separately and accounts for time spent in
the final write. A failure makes the cell incomplete. Its surviving
samples remain descriptive. T/P counts detected request timeouts and
attempts lost to process timeouts, both included in failures.

<!-- table -->
Pending measurement.
<!-- end table -->

## What the errors measure

A scripted HTTP/1.1 server sends eight content events on loopback. For
each request, subtract the time from that client's start to the first
final write from its reported TTFT. For each of seven intervals, subtract
the gap between consecutive final write starts from the observed ITL.
This uses actual monotonic timestamps matched by request and event.
The configured sleeps only set the workload. Each round uses fresh
processes and an excluded warmup. The second pass reverses client order.

## Limits and reproduction

- Open-loop waves synchronize streams at a header barrier. The discrepancy
  includes transport, scheduling and parsing. It cannot by itself identify
  a parser defect or predict model latency. At small widths a round's TTFT
  p99 is the maximum. A transient wall clock step can escape the Go check.
- Go ITL comes from a build-time observation hook. Python uses
  `trust_env=False` to isolate proxy and credential lookup. Process CPU
  includes adapter work and applies only to these request paths.
- A rejected round charges every attempt to its rejection reason. T counts
  only timeouts reached by per-request classification.
- The full planned matrix is retained. See [setup and reproduction](environment.md)
  for versions, CPU placement, raw archives and table generation.
