#!/bin/sh
# Run from repository root; requires a previously built runtime image.
set -eu
mkdir -p output
result=$(mktemp -d output/.smoke-XXXXXX)
trap 'rm -rf "$result"' EXIT HUP INT TERM
before=$(cksum testdata/tasks/ready.md testdata/tasks/draft.md)
run() { docker compose run --rm -e FILE= -e TASKS_DIR=testdata/tasks task-helper "$@"; }
run check
run pdf-ready --out-dir "$result"
test -s "$result/ready.pdf"
test ! -e "$result/draft.pdf"
test "$(head -c 5 "$result/ready.pdf")" = '%PDF-'
if run pdf --file testdata/tasks/draft.md --out-dir "$result"; then
    echo 'ERROR: draft export succeeded' >&2
    exit 1
fi
test ! -e "$result/draft.pdf"
test "$before" = "$(cksum testdata/tasks/ready.md testdata/tasks/draft.md)"
echo 'Docker smoke tests passed: ready exported, draft rejected, sources unchanged.'
