#!/bin/sh
# Run from repository root; requires a previously built runtime image.
set -eu
before=$(cksum testdata/tasks/ready.md testdata/tasks/draft.md)
run() { docker compose run --rm -e FILE= -e TASKS_DIR=testdata/tasks task-helper "$@"; }
run check --file testdata/tasks/ready.md
batch=$(run check)
printf '%s\n' "$batch"
printf '%s\n' "$batch" | grep -Fq '/testdata/tasks/ready.md'
printf '%s\n' "$batch" | grep -Fq '/testdata/tasks/draft.md'
test "$before" = "$(cksum testdata/tasks/ready.md testdata/tasks/draft.md)"
echo 'Docker smoke tests passed: both Markdown fixtures validated.'
