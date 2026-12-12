# Streaming benchmark coverage as of 2026-12-12

The shared suite omits EOF inside a UTF-8 character and an SSE payload
crossing a size limit. Neither alone establishes
a client bug. Missing-terminal checks may already catch the first, and the
clients do not share a payload limit. The useful timing comparison is between
client observations and actual server writes under load. An existing Python
[read-boundary PR][read] already
addresses one source of client-side skew.

## Scope and evidence

The [vLLM snapshot](https://github.com/vllm-project/vllm/tree/926d5b192cb02c7aa6d46535c6791408bf7fca71)
contains [87 shared cases][cases] from [#67043][suite] for Python and Rust.
The backend counts are 29 completions, 44 chat and 14 Responses.
[Python][py-tests] and [Rust][rs-tests] compare success, errors and, for
successes, text, token counts, prompt length and **the number of intervals**.
The [RFC][rfc] excludes timestamp comparisons. A `known_gap` records an
expected discrepancy in a specific client. Of 87 distinct cases, 26 have
at least one such entry, with 22 Python and 12 Rust entries across seven PRs.
This is a source and issue survey. It reports no new runtime results.

Case numbers below are one-based positions in [the pinned file][cases].
For 1–25 the corresponding chat case is 25 positions later, with the same
suffix. The eight comparison rows group the six known discrepancy families
and two additional questions about bundled tokens and multiple choices.
Missing termination appears under both the local fault and its wider
upstream family. “Covered” describes a fixture or a documented rule, “in
progress” identifies an open change, and “no match” means the search below
found no dedicated open work for that exact input.

## Four VelaServe faults

The local [fault summary](../../../README.md) describes four injections.
The [parser tests](../../../internal/openai/measurement_test.go) check that
an observed first token and valid usage survive an error. The shared failure
checks do not require those partial observations.

| Fault | Shared cases and nearby tests | Status and implications |
| --- | --- | --- |
| EOF inside a multibyte character | 24/49 `unicode_split` supply the remaining bytes and decode successfully. The local invalid-byte unit case uses `0xff`. [Rust][rs-sse] separately tests lossy decoding of a complete invalid frame. | **No match** for a permanently missing UTF-8 suffix. [#64703][py-end] tests a broken HTTP body and splits characters across writes. Its missing-terminal rule and [#65301][rs-end] overlap if the stream also lacks `[DONE]`. |
| Oversized single event | The longest entire fixture is 6,087 bytes (87, `vllm/resp_length`). The [Go boundary test](../../../internal/openai/review_test.go) varies the limit by one byte at 65,536 and 100,000 bytes. | **No match** for a client-side event cap. [Go][go] defaults to 8 MiB of payload. Neither the [Python][py] nor [Rust][rs-sse] framing helper declares that contract. A large valid event alone is insufficient evidence of a defect. |
| EOF after output, without `[DONE]` | 2–3/27–28 `no_done` and `no_done_no_usage` require failure with and without usage. Responses uses its own terminal event (70). | **Covered, in progress** in [#64703][py-end] and [#65301][rs-end]. Both client gaps are explicit in all four completions/chat cases. |
| Cancel a read after observing output | No shared case triggers a caller cancellation. [Go's request test](../../../internal/bench/measurement_review_test.go) checks the cancelled child and retained token counts. | **In progress** for intentional Python cancellation in [#61143][cancel]. [#51030][timeout] handles stalled reads. Neither is a shared assertion about retaining TTFT and usage. |

## Eight stream scenarios

| Scenario | Shared evidence | Status on the snapshot |
| --- | --- | --- |
| Missing terminal or error object | 2–6/27–31 include `error_nested`, `error_flat` and `error_before_output`. Responses 70, 74–76 distinguish missing terminal, error, failed and incomplete. | **Covered, in progress**. Python [#64703][py-end] has six gap entries (missing terminal and flat errors). Rust [#65301][rs-end] has ten across the five pairs. |
| No space after `data:` | 19/44 `data_without_space` | **Covered, in progress** for Python [#64143][fields] and Rust [#67538][space]. |
| Zero prompt count | 21/46 `zero_prompt_tokens`, 81 `zero_input_tokens` require the client estimate to survive. | **Covered, in progress** for Python [#67537][zero]. Rust has no recorded gap. |
| Token and usage together | 20/45 `usage_with_last_token` omit a later usage-only event. Captures 83/86 also include continuous usage. | **Covered, in progress** for Python [#67618][inline]. Rust handles usage independently. |
| SSE metadata and comments | 9–10/34–35 `event_field`, `id_and_retry_fields`, 18/43 `comment_keepalive`. Responses 78/80 exercise absent or split event lines. | **Covered, in progress** for Python [#64143][fields] on metadata. The PR also covers multiline data, which the [Go test](../../../internal/openai/sse_test.go) exercises and none of the 87 fixtures use. |
| CRLF, CR and split separators | 11–14/36–39 exercise different read boundaries. 16/41 split a separator. 79 is Responses CRLF. | **Covered, in progress**. Python [#61534][framing] has five gaps on 12/14/37/39/79. The split-separator cases check counts and text only. |
| Multiple tokens in one output | 73, 77, 79 and 80 expect three output tokens and one ITL sample. No fixture specifies each output's token multiplicity. 17/42 `coalesced` put three distinct text events in one read and expect two intervals. | **Covered by the [metric definition][metric]**. Count one gap between consecutive outputs, with no inferred gaps inside a bundle. [#50677][peak] (merged) and [#62477][rs-peak] (open) address throughput. [#72756][read] addresses multiple events per read in Python. |
| Secondary choice abort with `n > 1` | No shared event has more than one choice. 58 `finish_chunk` does not exercise an abort. | **In progress**. [#64703][py-end] tests index 0 stopping and index 1 aborting before `[DONE]` on both completions and chat. [#73322][dup] identifies itself as a duplicate. The [RFC discussion][abort] separates the shared pair from the transport tests. [#65301][rs-end] covers terminal and error checks without that pair. |

The other controls are 1/26 (complete), 7–8/32–33 (no output), 15/40
(split JSON), 22–23/47–48 and 25/50 (absent or null usage and whitespace),
51–52 (empty text or missing choices), 53–57 and 59–68 (chat roles, empty
deltas, reasoning and tools), 69, 71–72 (Responses control, no token and
reasoning) and 82, 84–85, 87 (recorded length and usage variants). None
carries a `known_gap` entry.

## Timing implications and search limits

[Python timing tests][timing] check the decode-span identity and trailing
usage. [Python chat][py] and [Rust chat][rs-chat] both sample timestamps
inside their message loops. One socket read can finish several events,
and one event can take several reads. A server clock can establish the gap
between sends, but it cannot recover emission times inside a bundled output.
Use one nonempty content delta per scripted token. [Go][go] exposes TTFT
and total latency but no ITL series. Any Go interval series needs an explicit
observation point and should be labeled as instrumented.

On 2026-12-12 UTC, the inspection joined each fixture's chunks in order
(decoding `chunks_hex` first), checked event boundaries, choices, expected
results and client gaps, and compared the [Python][py-end] and [Rust][rs-end]
terminal PR diffs. GitHub issue and PR searches used
`repo:vllm-project/vllm is:open` plus these groups of terms, one group per
search in titles and bodies.

| Topic | Query groups | Relevant results |
| --- | --- | --- |
| Frame limits and truncation | `"UTF-8" "SSE"`, `"truncated" "bench" "stream"`, `"SSE" "EOF" "bench"`, `"oversized" "SSE"`, `"event size" "SSE"`, `"SSE" "size limit"`, `"StreamedResponseHandler"` | [#61534][framing], [#64703][py-end], [#67538][space]. No dedicated match for the first two faults. |
| Interrupted requests | `"bench serve" "cancellation"`, `"bench" "secondary choice"` | [#61143][cancel], [#64703][py-end], [#73322][dup] |
| Bundles and timing | `"ITL" "multiple tokens"`, `"ITL" "vllm-bench" "streamed"`, `"vllm-bench" "coalesced"` | [#62477][rs-peak], [#72756][read] |

These searches can miss differently worded issues. Recheck ownership after
reproducing any independent failure and before proposing upstream work.

[go]: ../../../internal/openai/sse.go
[cases]: https://github.com/vllm-project/vllm/blob/926d5b192cb02c7aa6d46535c6791408bf7fca71/tests/benchmarks/stream_cases.json
[py-tests]: https://github.com/vllm-project/vllm/blob/926d5b192cb02c7aa6d46535c6791408bf7fca71/tests/benchmarks/test_stream_conformance.py
[rs-tests]: https://github.com/vllm-project/vllm/blob/926d5b192cb02c7aa6d46535c6791408bf7fca71/rust/src/bench/src/backends/mod.rs#L423-L448
[timing]: https://github.com/vllm-project/vllm/blob/926d5b192cb02c7aa6d46535c6791408bf7fca71/tests/benchmarks/test_endpoint_request_func_timing.py
[py]: https://github.com/vllm-project/vllm/blob/926d5b192cb02c7aa6d46535c6791408bf7fca71/vllm/benchmarks/lib/endpoint_request_func.py
[rs-sse]: https://github.com/vllm-project/vllm/blob/926d5b192cb02c7aa6d46535c6791408bf7fca71/rust/src/bench/src/backends/streaming.rs
[rs-chat]: https://github.com/vllm-project/vllm/blob/926d5b192cb02c7aa6d46535c6791408bf7fca71/rust/src/bench/src/backends/openai_chat.rs#L92-L150
[metric]: https://github.com/vllm-project/vllm/blob/926d5b192cb02c7aa6d46535c6791408bf7fca71/docs/benchmarking/cli.md#understanding-the-latency-metrics
[rfc]: https://github.com/vllm-project/vllm/issues/66974
[abort]: https://github.com/vllm-project/vllm/issues/66974#issuecomment-7120848269
[suite]: https://github.com/vllm-project/vllm/pull/67043
[py-end]: https://github.com/vllm-project/vllm/pull/64703
[rs-end]: https://github.com/vllm-project/vllm/pull/65301
[fields]: https://github.com/vllm-project/vllm/pull/64143
[cancel]: https://github.com/vllm-project/vllm/pull/61143
[timeout]: https://github.com/vllm-project/vllm/pull/51030
[space]: https://github.com/vllm-project/vllm/pull/67538
[zero]: https://github.com/vllm-project/vllm/pull/67537
[inline]: https://github.com/vllm-project/vllm/pull/67618
[framing]: https://github.com/vllm-project/vllm/pull/61534
[peak]: https://github.com/vllm-project/vllm/pull/50677
[rs-peak]: https://github.com/vllm-project/vllm/pull/62477
[read]: https://github.com/vllm-project/vllm/pull/72756
[dup]: https://github.com/vllm-project/vllm/pull/73322
