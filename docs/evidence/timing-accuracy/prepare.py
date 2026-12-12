"""Assemble the timing-only builds from the local Go tree and a pinned Git tree."""

import json
import os
import shutil
import subprocess
from pathlib import Path

SNAPSHOT = "926d5b192cb02c7aa6d46535c6791408bf7fca71"
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DATA = Path(os.environ["TIMING_DATA"]).resolve()
CHAT = DATA / "chat"
BACKENDS = CHAT / "src/backends"


def upstream(path):
    return subprocess.check_output(
        ["git", "-C", DATA / "vllm", "show", f"{SNAPSHOT}:{path}"]
    ).decode()


def once(src, old, new):
    if src.count(old) != 1:
        raise ValueError(f"missing or ambiguous source anchor {old!r}")
    return src.replace(old, new)


def build_go():
    # Only the evidence binary receives these fields. Reuse eventAt verbatim.
    files = {}
    edits = {
        "openai/sse.go": [
            ("type StreamOptions struct {", "type StreamOptions struct {\nObserve func(time.Time, string)"),
            ("if semanticDelta && result.FirstTokenAt == nil {",
             "if semanticDelta && options.Observe != nil { options.Observe(eventAt, frame.Choices[0].Delta.Content) }\n"
             "if semanticDelta && result.FirstTokenAt == nil {"),
        ],
        "bench/client.go": [
            ("type Client struct {", "type Client struct {\nObserve func(time.Time, string)"),
            ("DiscardText:   true,", "DiscardText:   true, Observe: client.Observe,"),
        ],
    }
    for name, replacements in edits.items():
        original = ROOT / "internal" / name
        target = CHAT / original.name
        src = original.read_text()
        for old, new in replacements:
            src = once(src, old, new)
        target.write_text(src)
        files[str(original)] = str(target)
    overlay = CHAT / "overlay.json"
    overlay.write_text(json.dumps({"Replace": files}))
    subprocess.run(["go", "build", "-overlay", overlay, "-o", DATA / "go-client",
                    "./testdata/goclient"], cwd=HERE, check=True)
    subprocess.run(["go", "build", "-o", DATA / "fixture", "./server"], cwd=HERE, check=True)


def build_rust():
    def read(name):
        return upstream("rust/src/bench/src/backends/" + name + ".rs")

    # Keep chat types, payload generation, headers and SSE reader. Remove the
    # dispatch table that links unrelated backends and the CLI into the crate.
    src = read("mod")
    src = src[:src.index("/// Enum dispatch")] + src[src.index("/// Cached API key"):src.index("#[cfg(test)]")]
    for line in ("pub mod openai_completions;", "pub mod openai_responses;", "pub mod pooling;",
                 "use crate::cli::BackendKind;", "use crate::error::Result;"):
        src = once(src, line, "")
    (BACKENDS / "mod.rs").write_text(src)
    (BACKENDS / "streaming.rs").write_text(read("streaming"))
    # Export the original Instant after the request without retiming the loop.
    src = once(read("openai_chat"), "        Ok(output)",
               "        output.start_time = crate::monotonic_ns(st) as f64 / 1e9;\n        Ok(output)")
    (BACKENDS / "openai_chat.rs").write_text(src)
    shutil.copyfile(HERE / "rust_client.rs", CHAT / "src/main.rs")
    shutil.copyfile(HERE / "Cargo.toml", CHAT / "Cargo.toml")
    (CHAT / "Cargo.lock").write_text(upstream("rust/Cargo.lock"))
    subprocess.run(["cargo", "build", "--release"], cwd=CHAT, check=True)


if __name__ == "__main__":
    BACKENDS.mkdir(parents=True, exist_ok=True)
    (CHAT / "endpoint_request_func.py").write_text(upstream("vllm/benchmarks/lib/endpoint_request_func.py"))
    build_go()
    build_rust()
