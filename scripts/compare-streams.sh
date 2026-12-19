#!/usr/bin/env bash
set -euo pipefail
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
reference=
for rev in a281279eae3255d8837c1bd09905ab710c07262e 5b35723de1a90a331300d6e91bcc842d84c6a7cb "${1:-HEAD}";do
  rev=$(git rev-parse "$rev^{commit}")
  mkdir "$temp/$rev"
  git archive "$rev" go.mod go.sum internal/openai | tar -xf - -C "$temp/$rev"
  cp internal/openai/corpus_test.go "$temp/$rev/internal/openai/"
  output=$(cd "$temp/$rev" && STREAM_CORPUS=1 go test -count=1 -v -run '^TestStreamCorpus$' ./internal/openai | grep '^CORPUS 2048 ')
  echo "$rev $output"
  if [[ -n $reference && $reference != "$output" ]];then echo 'stream result mismatch' >&2; exit 1;fi
  reference=$output
done
