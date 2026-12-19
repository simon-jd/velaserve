#!/usr/bin/env bash
# Run from the repository root. Profile passes never enter the sample.
set -euo pipefail
base=a281279eae3255d8837c1bd09905ab710c07262e
candidate=${1:-$(git rev-parse HEAD)}
out=${2:-stream-results}
export GOMAXPROCS=6
mkdir "$out"
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
for rev in "$base" "$candidate";do
  git rev-parse --verify "$rev^{commit}" >/dev/null
  root="$temp/$rev"
  mkdir -p "$root/cmd"
  git archive "$rev" go.mod go.sum internal/openai | tar -xf - -C "$root"
  cp -R cmd/streamperf "$root/cmd"
  (cd "$root"; go build -trimpath -o "$root/run" ./cmd/streamperf)
  for mode in memory http large; do
    profile="$out/$rev-$mode.cpu"
    "$root/run" -mode "$mode" -cpu "$profile" -sha "$rev" >>"$out/profiles.jsonl"
    go tool pprof -top -cum -nodecount=40 "$root/run" "$profile" >"$profile.txt"
    go tool pprof -top -alloc_space -nodecount=40 "$root/run" "$profile.alloc" >"$profile.alloc.txt"
  done
done
for pair in {1..6}; do
  arms=("$base" "$candidate")
  if (( pair%2 == 0 )); then arms=("$candidate" "$base"); fi
  for mode in memory http large; do
    for rev in "${arms[@]}";do
      "$temp/$rev/run" -mode "$mode" -sha "$rev" >>"$out/runs.jsonl"
    done
  done
done
