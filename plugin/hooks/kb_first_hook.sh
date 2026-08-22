#!/usr/bin/env bash
# kb-first enforcement hook (UserPromptSubmit).
#
# When the working directory resolves to a KB AND the prompt looks like a question about
# code, inject a short reminder to query the KB before grepping source. Otherwise stay
# silent.
#
# This hook runs on somebody else's machine, on every prompt. Its first duty is to never
# break the session:
#   * `kb` not installed          -> silent exit 0
#   * not inside any KB           -> silent exit 0
#   * several KBs, none named     -> a one-line note that says so and names the flag
#   * KB present but has findings -> still fires, and says the corpus is not clean
#   * `kb doctor` hangs           -> killed by `timeout`, silent exit 0
# Every path exits 0. A non-zero exit or a crash here costs the user their turn, and no
# reminder is worth that.
#
# Set KB_FIRST_HOOK_DEBUG=1 to see on stderr why the hook stayed silent.
# Set KB_FIRST_HOOK_DISABLE=1 to turn it off without uninstalling the plugin.

set -uo pipefail

debug() { [ "${KB_FIRST_HOOK_DEBUG:-0}" = "1" ] && printf '[kb-first] %s\n' "$*" >&2; return 0; }

[ "${KB_FIRST_HOOK_DISABLE:-0}" = "1" ] && { debug "disabled by KB_FIRST_HOOK_DISABLE"; exit 0; }

input="$(cat)"

# Parse the hook JSON. NEVER fall back to matching the RAW JSON: it embeds `cwd`, and a
# path matches re_path below — which silently turns this into a fire-on-EVERY-prompt hook
# whenever the parser is missing.
# jq -> python3 -> stay silent. python3 emits cwd on line 1, prompt on the rest.
if command -v jq >/dev/null 2>&1; then
  prompt="$(printf '%s' "$input" | jq -r '.prompt // ""')"
  cwd="$(printf '%s' "$input" | jq -r '.cwd // ""')"
elif command -v python3 >/dev/null 2>&1; then
  parsed="$(printf '%s' "$input" | python3 -c '
import json, sys
try: d = json.load(sys.stdin)
except Exception: d = {}
sys.stdout.write((d.get("cwd") or "").replace("\n", " ") + "\n" + (d.get("prompt") or ""))
')"
  cwd="${parsed%%$'\n'*}"
  prompt="${parsed#*$'\n'}"
else
  debug "neither jq nor python3 available"
  exit 0
fi
[ -z "$cwd" ] && cwd="$PWD"

# Locate the KB through the base's own discovery (SPEC §2). CLAUDE_PLUGIN_ROOT is set by
# Claude Code; the fallback keeps the hook runnable when invoked directly, e.g. in tests.
plugin_root="${CLAUDE_PLUGIN_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
locate="$plugin_root/scripts/locate_kb.sh"
[ -x "$locate" ] || locate=""
if [ -z "$locate" ]; then
  debug "locate_kb.sh not found under $plugin_root"
  exit 0
fi

# Bound the cost: discovery reads the corpus, and the user is waiting on their prompt.
if command -v timeout >/dev/null 2>&1; then
  run_locate() { timeout "${KB_FIRST_HOOK_TIMEOUT:-5}" bash "$locate" -C "$cwd" 2>/dev/null; }
else
  run_locate() { bash "$locate" -C "$cwd" 2>/dev/null; }
fi

# No `kb`, no reminder — checked BEFORE the cache is consulted. A cached answer would
# otherwise outlive the uninstall and tell the model to run a command that no longer
# exists, which is a worse failure than staying quiet.
if ! command -v kb >/dev/null 2>&1; then
  debug "kb not installed"
  exit 0
fi

# --- discovery cache -------------------------------------------------------------------
# `kb doctor` validates the whole corpus: ~1.6s on a few hundred entities, paid on EVERY
# prompt. A hook that slow is a hook people uninstall, and an uninstalled gate is worth
# zero — so the cost is the correctness problem here, not a nicety.
#
# The cache is keyed on cwd and invalidated two ways, because a wrong answer is worse than
# a slow one: it expires after TTL seconds, AND it is discarded the moment the KB's
# `kb.yaml` signature changes (a different KB, a re-init, an edited config). It cannot
# notice a corpus edit that flips clean<->findings; TTL is the only bound on that, which is
# why the default is short.
mtime_of() { stat -c %Y "$1" 2>/dev/null || stat -f %m "$1" 2>/dev/null; }

# The signature has two independent halves because each half alone is blind somewhere, and
# both blind spots fail SILENTLY (a stale answer served for the rest of the TTL):
#   - a whole-second mtime misses an edit made inside the same second as the cached run.
#     That is not a corner case: a CI runner does it every time, and it is what made this
#     hook serve a stale answer while its own test said the cache was invalidated.
#   - a content checksum misses a `touch`-only change (re-init rewriting the same bytes,
#     a different KB restored with identical content).
# Sub-second mtime is best-effort: where neither stat dialect offers it the half degrades
# to "?" and the checksum carries the signature on its own.
sig_of() {
  [ -f "$1" ] || return 1
  printf '%s/%s' \
    "$(stat -c %.9Y "$1" 2>/dev/null || stat -f %Fm "$1" 2>/dev/null || echo '?')" \
    "$(cksum < "$1" 2>/dev/null | tr -d ' \t')"
}

cache_ttl="${KB_FIRST_HOOK_CACHE_TTL:-60}"
cache_dir="${KB_FIRST_HOOK_CACHE_DIR:-${TMPDIR:-/tmp}/kb-first-cache-$(id -u 2>/dev/null || echo 0)}"
cache_file=""
if [ "${KB_FIRST_HOOK_NO_CACHE:-0}" != "1" ] && [ "$cache_ttl" -gt 0 ] 2>/dev/null; then
  if mkdir -p "$cache_dir" 2>/dev/null; then
    chmod 700 "$cache_dir" 2>/dev/null
    cache_file="$cache_dir/$(printf '%s' "$cwd" | cksum 2>/dev/null | tr -d ' \t' )"
  fi
fi

loc_rc=""
kb=""
if [ -n "$cache_file" ] && [ -f "$cache_file" ]; then
  # record: line 1 = locate exit code, line 2 = KB path (may be empty), line 3 = signature,
  # line 4 = the cwd the record was built for. The key is `cksum "$cwd"`, a CRC32 that can
  # collide across different directories; storing cwd lets a collision be caught here
  # instead of silently serving another directory's cached answer.
  c_rc="$(sed -n 1p "$cache_file" 2>/dev/null)"
  c_kb="$(sed -n 2p "$cache_file" 2>/dev/null)"
  c_sig="$(sed -n 3p "$cache_file" 2>/dev/null)"
  c_cwd="$(sed -n 4p "$cache_file" 2>/dev/null)"
  c_age=$(( $(date +%s) - $(mtime_of "$cache_file" 2>/dev/null || echo 0) ))
  now_sig="-"
  [ -n "$c_kb" ] && now_sig="$(sig_of "$c_kb/kb.yaml" 2>/dev/null || echo "?")"
  if [ -n "$c_rc" ] && [ "$c_age" -ge 0 ] && [ "$c_age" -lt "$cache_ttl" ] \
     && [ "$now_sig" = "$c_sig" ] && [ "$c_cwd" = "$cwd" ]; then
    loc_rc="$c_rc"
    kb="$c_kb"
    debug "cache hit (${c_age}s old): rc=$loc_rc kb=$kb"
  else
    debug "cache stale (age=${c_age}s sig=$c_sig now=$now_sig cwd_match=$([ "$c_cwd" = "$cwd" ] && echo yes || echo no))"
  fi
fi

if [ -z "$loc_rc" ]; then
  kb="$(run_locate)"
  loc_rc=$?
  kb="${kb%%$'\n'*}"
  if [ -n "$cache_file" ]; then
    sig="-"
    [ -n "$kb" ] && sig="$(sig_of "$kb/kb.yaml" 2>/dev/null || echo "?")"
    tmp_rec="$cache_file.$$"
    { printf '%s\n%s\n%s\n%s\n' "$loc_rc" "$kb" "$sig" "$cwd" > "$tmp_rec" && mv -f "$tmp_rec" "$cache_file"; } 2>/dev/null \
      || rm -f "$tmp_rec" 2>/dev/null
  fi
fi

# Exit codes are the contract (see locate_kb.sh header). Each state gets its own answer —
# "no KB here" and "the KB is broken" must not produce the same behaviour.
notice=""
ambiguous=0
case "$loc_rc" in
  0)  : ;;                                   # clean KB
  1)  notice=" Its \`kb doctor\` reports findings, so treat entries as unverified until you check them." ;;
  3)  # Several KBs reachable, none chosen. Nothing to point at, but silence would be
      # wrong: the user has KBs right here and the model would never learn of them.
      # It still has to pass the code-ish test below — the reminder is about code, and
      # firing it on "thanks!" made this a fire-on-every-prompt hook in any multi-KB
      # workspace.
      ambiguous=1
      ;;
  124) debug "locate_kb timed out"; exit 0 ;;
  127) debug "kb not installed"; exit 0 ;;
  *)   debug "no KB in scope (locate_kb exit $loc_rc)"; exit 0 ;;
esac

if [ "$ambiguous" -eq 0 ] && [ -z "$kb" ]; then
  debug "locate_kb exit $loc_rc but printed no path"
  exit 0
fi

# Only fire for code / how-style prompts (avoid injecting on every turn).
# NOTE: run the matches under LC_ALL=C so bracket ranges are byte/ASCII-based. Under a
# UTF-8 locale, [A-Z] collates accented letters into range, which false-matches the
# CamelCase test on ordinary non-English chit-chat.
re_words='how|what|where|why|which|explain|does|work|flow|handler|service|function|class|method|debug|fix|bug|trace|làm gì|thế nào|ở đâu|tại sao|là gì|cách|giải thích|hoạt động'
re_camel='[a-z][A-Z]'                       # ASCII CamelCase identifier
re_ext='\.(kt|java|scala|go|py|rb|rs|ts|js|proto)'
# A path-LOOKING slash, not any slash. Bare `*/*` false-fires on "24/7" and "y/n?".
# Require >=2 chars starting with a letter/underscore on BOTH sides.
# The quantifiers MUST stay bounded. With `+` on both sides this is O(n^2): every start
# position greedily eats the whole alnum run hunting for a `/`, then backtracks. A pasted
# log cost 6.2s at 64KB and 60s at 200KB — past the hook timeout, with a CPU core pinned
# and the prompt blocked. {1,40}/{0,40} caps the work per position.
re_path='[A-Za-z_][A-Za-z0-9_.-]{1,40}/[A-Za-z_][A-Za-z0-9_.-]{0,40}[A-Za-z0-9_]'
codeish=0
old_lc=${LC_ALL:-}
LC_ALL=C
# Words / file-extensions / paths: case-INsensitive.
shopt -s nocasematch
if [[ $prompt =~ $re_words ]] || [[ $prompt =~ $re_ext ]] || [[ $prompt =~ $re_path ]]; then
  codeish=1
fi
shopt -u nocasematch
# CamelCase: must stay case-SENSITIVE (nocasematch would make [A-Z] match a-z too,
# firing on any two ASCII letters).
if [ "$codeish" -eq 0 ] && [[ $prompt =~ $re_camel ]]; then
  codeish=1
fi
LC_ALL=$old_lc
[ "$codeish" -eq 0 ] && { debug "prompt is not code-ish"; exit 0; }

if [ "$ambiguous" -eq 1 ]; then
  reminder="[kb-first] Several knowledge bases are reachable from this directory and none was selected. \`kb query\` alone still works — it fans out across all of them and tags each hit kb:<name> (SPEC §2.3), no --kb needed. Every OTHER command (doctor, build, validate, freeze, ...) needs one: run \`kb doctor\` to list the names, then pass \`--kb <name>\`."
else
reminder="[kb-first] A knowledge base is in scope at ${kb}.${notice} Before any grep/read of source, query it in ONE call — kb query --kb \"${kb}\" --json -n 6 --drift \"<question>\" — the --drift flag already returns freshness per hit, so do NOT spend a second call on \`kb drift\`, and do NOT re-derive the KB path (it is above). Skip --full unless you truly need entity bodies. Then answer at OVERVIEW altitude first — do NOT chain-read handler->service->impl->dao for an overview. Read source only to verify an action or a load-bearing claim, or when a hit's drift status is anything other than fresh, or when the KB has a gap (then SAY it is a gap and offer to document it). Follow the kb-first skill."
fi

# Emit via a real JSON encoder (the reminder holds `"` and em-dashes). Reaching here means
# jq or python3 exists — the parse block above already exited if neither did.
if command -v jq >/dev/null 2>&1; then
  jq -n --arg ctx "$reminder" \
    '{hookSpecificOutput:{hookEventName:"UserPromptSubmit", additionalContext:$ctx}}'
else
  REMINDER="$reminder" python3 -c '
import json, os, sys
json.dump({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                  "additionalContext": os.environ["REMINDER"]}}, sys.stdout)
'
fi
exit 0
