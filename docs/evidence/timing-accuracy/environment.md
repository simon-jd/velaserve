# CPU timing experiment setup

The [protocol](protocol.md) fixes the workload, request paths, clock
conversion and classification. The scripts target Linux on one host.

| Component | Preparation environment |
| --- | --- |
| Host | Intel Core i9-13900K, x86-64, Linux 7.0.0-48-generic |
| Client affinity | Logical CPUs 0–3 (two performance cores, both threads) and 16–19 (four efficiency cores) |
| Server affinity | Logical CPUs 4–7 (two other performance cores, both threads) and 20–23 (four other efficiency cores) |
| Transport | HTTP/1.1, IPv4 loopback, one fixture at a time on ports 27600–27699 |
| Go | 1.26.10, dependencies from the repository module |
| Python | CPython 3.14.9 via uv 0.13.5, [pinned packages](requirements.txt) |
| Rust | rustc and Cargo 1.99.0, release with thin LTO, upstream lockfile as seed, reqwest 0.12.28, Tokio 1.54.1, mimalloc 0.1.52 |
| vLLM | [926d5b1](https://github.com/vllm-project/vllm/tree/926d5b192cb02c7aa6d46535c6791408bf7fca71) for both clients |

All clients receive the same CPU set. Their runtimes choose how many
threads to use. The controller inherits the measurement set and is blocked
during requests. Child processes get a minimal environment. The measurement
launcher raises its soft file descriptor limit to at least 8,192.
Development checks use a separate CPU set. They produce no table inputs.
Do not compare these results with whole-host runs or model inference times.

## Build and validate

To reproduce the published measurements, use a checkout of
[`ac369c1`](https://github.com/simon-jd/velaserve/tree/ac369c1f20b32e1f44f3475db2c99e8aa3430d3a)
with Go 1.26.10. The repository updated its build dependencies after the
runs. The [summary tables](summary/) can be read with the current checkout.

Run from this directory. Set `TIMING_DATA` to an absolute path outside
the repository for this experiment, with an anonymous vLLM checkout at
`$TIMING_DATA/vllm` containing the pinned commit. For a fresh checkout
use the fetch commands below. Have the versions above on PATH. The
development launcher `LITE` and measurement launcher `GUARD` are paths
to host scheduling wrappers. Use an isolated development allocation for
builds and tests.

```sh
export TIMING_DATA LITE GUARD
export GOCACHE="$TIMING_DATA/go/build" GOMODCACHE="$TIMING_DATA/go/mod"
export UV_CACHE_DIR="$TIMING_DATA/uv-cache" TMPDIR="$TIMING_DATA/tmp"
export PYTHONDONTWRITEBYTECODE=1
"$LITE" mkdir -p "$TMPDIR"
"$LITE" git init "$TIMING_DATA/vllm"
"$LITE" git -C "$TIMING_DATA/vllm" fetch --depth 1 \
  https://github.com/vllm-project/vllm.git 926d5b192cb02c7aa6d46535c6791408bf7fca71
"$LITE" git -C "$TIMING_DATA/vllm" checkout --detach FETCH_HEAD
"$LITE" uv venv --python 3.14.9 "$TIMING_DATA/py"
PY="$TIMING_DATA/py/bin/python"
"$LITE" uv pip install --python "$PY" -r requirements.txt
"$LITE" "$PY" prepare.py
"$LITE" go test ./server
"$LITE" "$PY" -m unittest -v test_scoring
"$LITE" "$PY" experiment.py smoke
```

The smoke test exercises the real three adapters at width two with two
waves, for whole 100-byte and split 4,096-byte events. It checks structure,
content, usage, IDs, clock order and counts. It emits no timings. The
arithmetic tests use synthetic records exclusively.

## Record and resume

The host guard must serialize trials, pin the command to
`0-7,16-23`, and export `OP_MEASURE_CPUS` and
`OP_GUARD_UNIT=$OP_PROJECT/<name>`. The controller checks its actual
affinity before allowing a run. Set `WINDOWS` to the scheduler's window
log. A qualifying line has the form
`<timestamp> stop <project>/<name> exit=0 load=<load>` with no
`overlap=` field. The collector reads only this project's timing stops.

```sh
"$LITE" "$PY" collect.py "$WINDOWS" --pending
# Example for the first pending width and gap. Use a new suffix per attempt.
"$GUARD" --wait 60 timing-1-5-a "$PY" experiment.py run 1 5
"$LITE" "$PY" collect.py "$WINDOWS" --pending
# After every planned width and gap has one eligible measurement window
"$LITE" "$PY" collect.py "$WINDOWS"
```

Repeat the guarded command once per pending pair, substituting both
numbers in the name and arguments. Exit 75 means nothing ran. Exit 76 or
a stop with an overlap invalidates that window. Retain the directory and
repeat that pair. Never rerun a client merely because it failed.

Each `runs/<name>/` directory holds `meta.json` and 24 numbered gzip JSON
files. Each file contains the configuration, fixture writes, client records,
CPU time, and process faults for one trial. Keep the raw archives outside
Git. The collector writes `summary/windows.csv` for the window audit,
`summary/rounds.csv` for individual trials and `summary/cells.csv` for
the paired distributions and decisions. Preserve those three tables with
the conclusions. To regenerate them from the archives, use the final
collector command on the original window log and the same protocol revision.

For the concurrency view, run the following with the paired CSV. Each
range spans the available cell estimates at one width for one client.
The verdicts come directly from the two-round checks in the collector.

```sh
"$LITE" "$PY" -B report.py "$TIMING_DATA/summary/cells.csv"
```
