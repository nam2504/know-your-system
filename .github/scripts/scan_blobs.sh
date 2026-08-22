#!/usr/bin/env bash
# Shared blob-scanning core for leak-check.yml's two jobs (full-history-grep and self-test).
# S2 (review round 2): the two jobs used to run two hand-copied loops with different skip-lists
# and different hit-file names — a future edit to one (e.g. adding `*.yml` to the skip-list so the
# real job stops reading its own workflow files) would silently drift from the other, and the
# self-test would keep passing for a scanner that no longer catches what it claims to. Both jobs
# now call exactly this file, so there is only one loop to keep correct.
#
# Usage: scan_blobs.sh <deny-list-regex>
# Scans every blob reachable from any ref in the CURRENT directory's git repo (run it from the
# repo root, or `cd` into one first — see leak-check.yml).
#
# Exit 0 — scanned >0 blobs, successfully read every one of them, found no match.
# Exit 1 — found a match, OR scanned 0 blobs, OR failed to read one or more of the blobs it
#          enumerated (S1, review round 2): a partial/filtered clone (`actions/checkout` with
#          `filter: blob:none`, for instance) can enumerate an object it never actually fetched.
#          Silently skipping unreadable blobs would make that look identical to "read it, it was
#          clean" — the same false-green shape as the zero-blob case, one layer down. Both are
#          treated as "the scan did not actually run", not as evidence of a clean history.

set -euo pipefail
PATTERN="${1:?usage: scan_blobs.sh <deny-list-regex>}"

# GitHub turns every `::error::` line into a repository-level annotation on the run. That is
# right for the real gate and WRONG for the self-test, which calls this script against a scratch
# repo it deliberately poisoned: the canary produced a red "leak in blob ... secret.txt"
# annotation on a run where every job passed. A leak-check whose green runs are decorated with
# fake leak alerts is worse than one that says nothing — the day a REAL leak lands, its
# annotation is indistinguishable from the canary's, and by then everyone has learned to ignore
# the red text. So the annotation prefix is opt-out via LEAK_SCAN_ANNOTATE=0.
#
# The wording of the messages themselves does NOT change: the self-test asserts on the substring
# "leak in blob" to prove this script failed for the right reason (review round 3, N4''), and
# only the ::error:: prefix is conditional. Opting out cannot weaken the gate either — it changes
# no exit code, so a job that set this by mistake still goes red, it just loses the annotation.
emit_error() {
  if [ "${LEAK_SCAN_ANNOTATE:-1}" = "1" ]; then
    printf '::error::%s\n' "$1"
  else
    printf 'leak-scan ERROR: %s\n' "$1"
  fi
}

list_file="$(mktemp)"
trap 'rm -f "$list_file"' EXIT

# One pass over every DISTINCT blob ever committed, not one `git grep` per commit: a repo with N
# commits touching the same file K times would otherwise grep the same content up to N times.
# `git rev-list --objects --all` enumerates every reachable object with the path it had at the
# time it was that path; `cat-file --batch-check` filters the stream to blobs only.
git rev-list --objects --all |
  git cat-file --batch-check='%(objecttype) %(objectname) %(rest)' |
  grep '^blob ' > "$list_file" || true

blob_count=$(wc -l < "$list_file")
read_count=0
hit=0

while read -r _type oid path; do
  # Binary/generated content is not a leak vector worth grepping (and can be huge) — but it is
  # still counted as "handled", not silently dropped, so blob_count and read_count stay comparable.
  case "$path" in
    *.png|*.jpg|*.jpeg|*.gif|*.pdf|*.ico)
      read_count=$((read_count + 1))
      continue
      ;;
  esac

  content=""
  if content="$(git cat-file -p "$oid" 2>&1)"; then
    read_count=$((read_count + 1))
  else
    emit_error "could not read blob $oid (path at some point in history: $path) — treating as unread, not clean"
    continue
  fi

  match="$(printf '%s\n' "$content" | grep -inE "$PATTERN" || true)"
  if [ -n "$match" ]; then
    emit_error "leak in blob $oid (path at some point in history: $path)"
    printf '%s\n' "$match" | sed 's/^/    /'
    hit=1
  fi
done < "$list_file"

echo "scanned $blob_count blob(s), successfully read $read_count of them"

if [ "$blob_count" -eq 0 ]; then
  emit_error "scan_blobs.sh enumerated 0 blobs — this means the scan did not actually run (shallow/empty checkout?), not that history is clean."
  exit 1
fi
if [ "$read_count" -ne "$blob_count" ]; then
  emit_error "scan_blobs.sh could not read $((blob_count - read_count)) of $blob_count blob(s) — a partial/filtered clone can enumerate objects it never fetched. Not evidence of a clean history."
  exit 1
fi
if [ "$hit" -eq 1 ]; then
  echo "scan_blobs.sh: FAILED — see the error lines above"
  exit 1
fi
echo "scan_blobs.sh: ok — no deny-listed term in any of the $blob_count scanned blobs"
