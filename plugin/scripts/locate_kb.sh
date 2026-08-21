#!/usr/bin/env bash
# locate_kb.sh — print the absolute path of the KB that applies to a directory.
#
# It does NOT walk the filesystem itself. Discovery is the base's job: this script asks
# `kb doctor --json` and reports what it answers. Guessing a layout here (the old
# `knowledgeBase/knowledge/` convention) meant the plugin and the CLI could disagree about
# which KB is in scope, and only one of them is normative — SPEC-multiuser.md §2 is.
#
# Usage:
#   locate_kb.sh [-C <dir>] [--kb <path|name>] [-- <extra args passed to kb doctor>]
#
# Exit codes are a CONTRACT. "Found nothing" and "found a KB that has findings" are
# different states and callers must be able to tell them apart; collapsing them into one
# boolean is how a caller ends up treating a broken corpus as an absent one.
#
#   0    KB resolved, `kb doctor` reported no errors.
#        stdout: the KB path.
#   1    KB resolved, but `kb doctor` reported corpus findings (SPEC §6.1 exit 1).
#        stdout: the KB path — the KB is usable, just not clean.
#        stderr: doctor's error lines.
#   2    Setup error (SPEC §6.1 exit 2): no KB reachable, unparseable/invalid kb.yaml,
#        version mismatch. stdout: empty. stderr: doctor's message, which names what was
#        tried.
#   3    Several KBs are reachable and none was named (SPEC §2.3). stdout: empty.
#        stderr: doctor's message, which lists the names. This is a sub-case of doctor's
#        exit 2, split out here because the caller's next move differs: pass `--kb <name>`
#        rather than conclude there is no KB.
#   127  `kb` is not on PATH. stdout: empty. stderr: an install hint.
#
# Nothing here writes to the KB, and nothing here reaches the network.

set -u

start_dir=""
doctor_args=()

while [ $# -gt 0 ]; do
  case "$1" in
    -C)
      start_dir="${2:-}"
      shift 2 || exit 2
      ;;
    --)
      shift
      doctor_args+=("$@")
      break
      ;;
    *)
      doctor_args+=("$1")
      shift
      ;;
  esac
done

if ! command -v kb >/dev/null 2>&1; then
  echo "locate_kb: 'kb' is not on PATH — install the base with: pip install knowsys" >&2
  exit 127
fi

if [ -n "$start_dir" ]; then
  cd "$start_dir" 2>/dev/null || {
    echo "locate_kb: cannot enter start directory: $start_dir" >&2
    exit 2
  }
fi

err_file="$(mktemp 2>/dev/null || echo "${TMPDIR:-/tmp}/locate_kb.$$")"
# shellcheck disable=SC2064
trap "rm -f '$err_file'" EXIT

out="$(kb doctor --json "${doctor_args[@]}" 2>"$err_file")"
rc=$?
err="$(cat "$err_file" 2>/dev/null)"

# Defensive slice: take stdout from the first `{` on rather than assuming it is pure JSON.
# The base does emit pure JSON under --json today. It did not always — progress lines used
# to precede the object — and the failure mode when that regresses is a parse error that
# looks exactly like "no KB here". Four lines of awk buy immunity to it.
json="$(printf '%s\n' "$out" | awk '
  /^[[:space:]]*\{/ { started = 1 }
  started            { buf = buf $0 "\n" }
  END                { printf "%s", buf }
')"

kb_path=""
if [ -n "$json" ]; then
  if command -v python3 >/dev/null 2>&1; then
    kb_path="$(printf '%s' "$json" | python3 -c '
import json, sys
try:
    print(json.load(sys.stdin).get("kb") or "")
except Exception:
    pass
' 2>/dev/null)"
  elif command -v jq >/dev/null 2>&1; then
    kb_path="$(printf '%s' "$json" | jq -r '.kb // empty' 2>/dev/null)"
  else
    # Last resort: the field is emitted one-per-line by json.dumps(indent=2).
    kb_path="$(printf '%s' "$json" | sed -n 's/^[[:space:]]*"kb"[[:space:]]*:[[:space:]]*"\(.*\)".*$/\1/p' | head -n1)"
  fi
fi

case "$rc" in
  0)
    if [ -z "$kb_path" ]; then
      echo "locate_kb: kb doctor exited 0 but printed no KB path — refusing to guess" >&2
      exit 2
    fi
    printf '%s\n' "$kb_path"
    exit 0
    ;;
  1)
    # Corpus findings. The KB exists and is usable; say so on stdout, and let the caller
    # see why it is not clean on stderr.
    if [ -z "$kb_path" ]; then
      echo "locate_kb: kb doctor reported findings but printed no KB path" >&2
      [ -n "$err" ] && printf '%s\n' "$err" >&2
      exit 2
    fi
    printf '%s\n' "$kb_path"
    printf '%s\n' "${err:-locate_kb: kb doctor reported corpus findings}" >&2
    exit 1
    ;;
  2)
    [ -n "$err" ] && printf '%s\n' "$err" >&2
    # Split the ambiguous case out of the generic setup error. This reads doctor's message
    # because the base exposes no machine-readable discovery output today; when it does,
    # switch to it. A missed match falls through to 2, which is the safe direction — a
    # caller that treats "ambiguous" as "absent" stays quiet, whereas the reverse would
    # have it print a KB path it never got.
    case "$err" in
      *"multiple KBs"*) exit 3 ;;
      *) exit 2 ;;
    esac
    ;;
  127)
    [ -n "$err" ] && printf '%s\n' "$err" >&2
    exit 127
    ;;
  *)
    echo "locate_kb: kb doctor exited $rc (unexpected)" >&2
    [ -n "$err" ] && printf '%s\n' "$err" >&2
    exit 2
    ;;
esac
