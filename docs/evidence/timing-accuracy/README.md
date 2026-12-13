# Streaming timing accuracy on CPU

With one stream, VelaServe Go and the vLLM Python and Rust chat clients
all stayed within 1 ms of server writes at p99 for both time to first
token (TTFT) and inter-token latency (ITL). At **1,024 and 2,048 streams**,
Go and Python exceeded that band for both metrics in every configuration.
At 2,048, Rust exceeded it in all six configurations with 4,096-byte events.
With 100-byte events, Rust stayed within the band for TTFT in two cases
and the other four were uncertain.

## Absolute error by concurrency

Each row covers 12 configurations at one wave width (concurrent streams):
three target gaps (5, 20, 50 ms), two event sizes (100, 4,096 bytes)
and two write modes (whole, split). Each range gives the smallest and
largest **per-configuration** estimate in milliseconds. For each configuration,
we pooled two rounds of individual absolute errors for p50 and p99 and
divided total client process CPU time by requests offered.

<!-- table -->
| Width | Client | TTFT p50 | TTFT p99 | ITL p50 | ITL p99 | CPU ms/attempt | TTFT W/A/U/I | ITL W/A/U/I | Failed/offered | T/P |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | --- | --- | ---: | --- |
| 1 | Go | 0.055–0.212 | 0.162–0.329 | 0.016–0.038 | 0.114–0.316 | 1.076–5.049 | 12/0/0/0 | 12/0/0/0 | 0/1,200 | 0/0 |
| 1 | Python | 0.035–0.314 | 0.172–0.515 | 0.013–0.047 | 0.092–0.307 | 0.860–6.003 | 12/0/0/0 | 12/0/0/0 | 0/1,200 | 0/0 |
| 1 | Rust | 0.063–0.187 | 0.195–0.382 | 0.016–0.041 | 0.115–0.261 | 0.764–2.563 | 12/0/0/0 | 12/0/0/0 | 0/1,200 | 0/0 |
| 32 | Go | 0.053–0.331 | 0.219–1.090 | 0.030–0.138 | 0.224–0.738 | 0.415–2.623 | 11/0/1/0 | 12/0/0/0 | 0/1,536 | 0/0 |
| 32 | Python | 0.071–1.332 | 0.235–2.000 | 0.035–0.504 | 0.738–3.859 | 0.212–1.077 | 7/3/2/0 | 4/8/0/0 | 0/1,536 | 0/0 |
| 32 | Rust | 0.014–0.368 | 0.160–0.773 | 0.028–0.131 | 0.234–0.627 | 0.280–1.478 | 12/0/0/0 | 12/0/0/0 | 0/1,536 | 0/0 |
| 256 | Go | 0.266–2.053 | 0.593–4.603 | 0.011–0.726 | 0.544–3.791 | 0.296–1.644 | 5/3/4/0 | 5/4/3/0 | 0/6,144 | 0/0 |
| 256 | Python | 0.834–3.610 | 1.191–9.136 | 0.304–1.349 | 4.624–6.492 | 0.161–0.382 | 0/11/1/0 | 0/12/0/0 | 0/6,144 | 0/0 |
| 256 | Rust | 0.037–0.730 | 0.100–1.522 | 0.031–0.431 | 0.213–1.908 | 0.122–1.048 | 10/2/0/0 | 8/2/2/0 | 0/6,144 | 0/0 |
| 1,024 | Go | 0.616–6.279 | 2.178–16.111 | 0.007–2.325 | 1.980–13.559 | 0.291–1.318 | 0/12/0/0 | 0/12/0/0 | 0/24,576 | 0/0 |
| 1,024 | Python | 4.648–16.041 | 6.716–32.087 | 1.713–6.466 | 17.801–82.305 | 0.155–0.313 | 0/12/0/0 | 0/12/0/0 | 0/24,576 | 0/0 |
| 1,024 | Rust | 0.027–1.143 | 0.088–4.398 | 0.012–0.680 | 0.253–8.059 | 0.127–0.890 | 7/5/0/0 | 4/5/3/0 | 0/24,576 | 0/0 |
| 2,048 | Go | 1.647–9.357 | 4.503–15.162 | 0.012–3.680 | 6.253–16.970 | 0.379–1.114 | 0/12/0/0 | 0/12/0/0 | 0/49,152 | 0/0 |
| 2,048 | Python | 10.661–45.970 | 16.699–177.313 | 2.367–22.242 | 44.426–172.594 | 0.155–0.279 | 0/12/0/0 | 0/12/0/0 | 0/49,152 | 0/0 |
| 2,048 | Rust | 0.022–2.399 | 0.350–26.102 | 0.019–5.024 | 1.172–23.739 | 0.254–0.655 | 2/6/4/0 | 0/8/4/0 | 0/49,152 | 0/0 |
<!-- end table -->

**W/A/U/I** counts configurations within the band, above it, uncertain
or incomplete. Under the [preregistered rule](protocol.md), both rounds
must have p99 absolute error ≤1 ms for W. For A, the p99 distance outside
the possible reference interval must exceed 1 ms in both rounds. That
interval allows for the duration of each final write and ±0.1 ms for TTFT
clock conversion. Other complete cases count as U. Any failure gives I.
**T/P** counts detected request timeouts and attempts lost to process
timeouts, both included in failures.

For example, at 2,048 streams with a 5 ms target gap and whole 100-byte
events, Rust's pooled ITL error was **1.703 ms at p99**. The two rounds
gave 0.178 and 2.111 ms, so the result was uncertain. Under the same
workload, Go and Python had pooled ITL errors of 6.253 and 61.060 ms at
p99 and both exceeded the band in each round.

All [15 windows](summary/windows.csv) qualified. The [360 trials](summary/rounds.csv)
yielded 247,824 TTFT and 1,734,768 ITL samples with zero failures or
timeouts. The [180 paired rows](summary/cells.csv) also give signed errors,
percent errors, reference times and write durations. Run
`python -B report.py summary/cells.csv` here to regenerate the table.

## What the errors measure

A scripted HTTP/1.1 server on separate CPU cores sent eight content
events per stream over loopback. Each event carried one text delta.
We matched each observation by request ID and event order. The reference
for TTFT ran from the client's own start to the start of the final socket
write of the first event. ITL used the gap between consecutive final write
starts. Both used actual monotonic timestamps. The target gap only
controlled the workload. Each trial used fresh processes and one excluded
warmup request. The second round reversed client order.

## Limits and reproduction

- Open-loop waves released content after all response headers were ready.
  The discrepancies include transport, scheduling and parsing. They cannot
  isolate a parser defect or predict model latency. At widths 1 and 32,
  a round's TTFT p99 is the maximum.
- Go ITL came from a build-time observation hook. A transient wall clock
  step can escape the Go check. Python used `trust_env=False` to isolate
  proxy and credential lookup. Process CPU includes adapter work and
  applies only to these request paths.
- A rejected round charges every attempt to its rejection reason. T counts
  only timeouts reached by per-request classification.
- We retained the full planned matrix. See [setup and reproduction](environment.md)
  for versions, CPU placement and raw archive processing. The
  [upstream survey](upstream.md) covers the 87 shared stream cases and
  related changes.
