#!/usr/bin/env bash
# Run from the repository root. Profile passes never enter the sample.
set -euo pipefail
base=a281279eae3255d8837c1bd09905ab710c07262e
middle=5b35723de1a90a331300d6e91bcc842d84c6a7cb
candidate=915c10f4056ad898a1fa8636794098562be384dc
out=${1:-stream-results}
export GOMAXPROCS=6
mkdir "$out"
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
for rev in "$base" "$middle" "$candidate";do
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
# Balance time trends. Every arm occupies every position twice.
revs=("$base" "$middle" "$candidate")
for order in "0 1 2" "2 1 0" "1 2 0" "0 2 1" "2 0 1" "1 0 2"; do
  for mode in memory http large; do
    for index in $order; do
      rev=${revs[index]}
      "$temp/$rev/run" -mode "$mode" -sha "$rev" >>"$out/runs.jsonl"
    done
  done
done
python3 scripts/summarize-streams.py "$out/runs.jsonl"
bash scripts/compare-streams.sh "$candidate"
