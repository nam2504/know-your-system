#!/usr/bin/env bash
# Case matrix for locate_kb.sh and kb_first_hook.sh.
#
# Both a GREEN case and a RED case for every behaviour: a locator that always printed the
# same path would pass a green-only suite, and so would a hook that always stayed silent.
#
# Builds its own throwaway KBs with `kb init` in a temp dir. It never touches a real corpus
# and never writes inside the KBs it creates.
#
# Usage: plugin/tests/test_plugin.sh      (needs `kb` on PATH)

set -u

PLUGIN_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOCATE="$PLUGIN_ROOT/scripts/locate_kb.sh"
HOOK="$PLUGIN_ROOT/hooks/kb_first_hook.sh"

pass=0
fail=0

ok()  { pass=$((pass + 1)); printf 'PASS  %s\n' "$1"; }
bad() { fail=$((fail + 1)); printf 'FAIL  %s\n      %s\n' "$1" "$2"; }

expect_rc() { # name expected actual
  if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "expected exit $2, got $3"; fi
}

expect_eq() { # name expected actual
  if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "expected [$2], got [$3]"; fi
}

expect_contains() { # name needle haystack
  case "$3" in
    *"$2"*) ok "$1" ;;
    *) bad "$1" "expected to contain [$2], got [$3]" ;;
  esac
}

expect_empty() { # name actual
  if [ -z "$2" ]; then ok "$1"; else bad "$1" "expected empty output, got [$2]"; fi
}

expect_not_contains() { # name needle haystack
  case "$3" in
    *"$2"*) bad "$1" "expected NOT to contain [$2], got [$3]" ;;
    *) ok "$1" ;;
  esac
}

if ! command -v kb >/dev/null 2>&1; then
  echo "SKIP: 'kb' not on PATH — install the base first (pip install -e .)" >&2
  exit 2
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
# Keep the hook's discovery cache inside the throwaway dir, so a test run neither reads nor
# leaves state in the user's real cache.
export KB_FIRST_HOOK_CACHE_DIR="$TMP/cache"

# --- fixtures -------------------------------------------------------------------------
mkdir -p "$TMP/solo" "$TMP/ws" "$TMP/empty/deep/nested"
(cd "$TMP/solo" && kb init demo-kb >/dev/null) || { echo "kb init failed" >&2; exit 2; }
(cd "$TMP/ws" && kb init kb-a >/dev/null && kb init kb-b >/dev/null) || exit 2
printf 'kb-a\nkb-b\n' > "$TMP/ws/.kb-root"
mkdir -p "$TMP/ws/sub"
KB_SOLO="$(cd "$TMP/solo/demo-kb" && pwd -P)"

# A KB that resolves but whose corpus has a finding — the state that must NOT look like
# "no KB here".
(cd "$TMP" && kb init dirty-kb >/dev/null) || exit 2
cat > "$TMP/dirty-kb/entities/owner.yaml" <<'YAML'
id: owner.example-team
type: owner
title: Example team
description: Fixture owner.
status: active
tags: [example]
YAML
cat > "$TMP/dirty-kb/entities/service.yaml" <<'YAML'
id: service.caller
type: service
title: Service with a dangling dependency
description: Fixture whose dependsOn points at an id that does not exist.
owner: owner.example-team
status: active
kind: worker
serviceName: caller
dependsOn:
  - service.ghost
tags: [example]
YAML
KB_DIRTY="$(cd "$TMP/dirty-kb" && pwd -P)"

hook_input() { # cwd prompt-file -> hook JSON on stdout
  # The prompt comes from a FILE, not an env var: the large-paste case below is 200KB,
  # past the environment size limit, and passing it as `PROMPT=` silently produced an
  # empty prompt — a test that measured nothing while printing PASS.
  CWD="$1" PROMPT_FILE="$2" python3 -c '
import json, os, sys
with open(os.environ["PROMPT_FILE"]) as f:
    prompt = f.read()
json.dump({"cwd": os.environ["CWD"], "prompt": prompt}, sys.stdout)
'
}

prompt_file() { # text -> path
  local f
  f="$(mktemp "$TMP/prompt.XXXXXX")"
  printf '%s' "$1" > "$f"
  printf '%s' "$f"
}

P_CODE="$(prompt_file 'how does the payment flow work')"
P_CHAT="$(prompt_file 'thanks!')"

# --- locate_kb.sh ---------------------------------------------------------------------
out="$(cd "$TMP/solo/demo-kb" && bash "$LOCATE" 2>/dev/null)"; rc=$?
expect_rc  "locate: inside a KB exits 0" 0 "$rc"
expect_eq  "locate: inside a KB prints its path" "$KB_SOLO" "$out"

out="$(cd / && bash "$LOCATE" -C "$TMP/solo/demo-kb" 2>/dev/null)"; rc=$?
expect_rc  "locate: -C from an unrelated cwd exits 0" 0 "$rc"
expect_eq  "locate: -C resolves the named directory" "$KB_SOLO" "$out"

out="$(cd "$TMP/empty/deep/nested" && bash "$LOCATE" 2>/dev/null)"; rc=$?
err="$(cd "$TMP/empty/deep/nested" && bash "$LOCATE" 2>&1 >/dev/null)"
expect_rc  "locate: outside any KB exits 2" 2 "$rc"
expect_empty "locate: outside any KB prints no path" "$out"
expect_contains "locate: outside any KB explains what was tried" "no KB found" "$err"

out="$(cd "$TMP/ws/sub" && bash "$LOCATE" 2>/dev/null)"; rc=$?
err="$(cd "$TMP/ws/sub" && bash "$LOCATE" 2>&1 >/dev/null)"
expect_rc  "locate: several KBs and none named exits 3, not 2" 3 "$rc"
expect_empty "locate: ambiguous prints no path" "$out"
expect_contains "locate: ambiguous names the candidates" "kb-a" "$err"

out="$(cd "$TMP/ws/sub" && bash "$LOCATE" --kb kb-b 2>/dev/null)"; rc=$?
expect_rc  "locate: --kb <name> disambiguates" 0 "$rc"
expect_contains "locate: --kb <name> picks that KB" "kb-b" "$out"

out="$(cd "$TMP/dirty-kb" && bash "$LOCATE" 2>/dev/null)"; rc=$?
err="$(cd "$TMP/dirty-kb" && bash "$LOCATE" 2>&1 >/dev/null)"
expect_rc  "locate: KB with corpus findings exits 1, not 2" 1 "$rc"
expect_eq  "locate: KB with findings still prints its path" "$KB_DIRTY" "$out"
expect_contains "locate: KB with findings reports what is wrong" "service.ghost" "$err"

out="$(cd "$TMP/solo/demo-kb" && env PATH=/usr/bin:/bin bash "$LOCATE" 2>/dev/null)"; rc=$?
err="$(cd "$TMP/solo/demo-kb" && env PATH=/usr/bin:/bin bash "$LOCATE" 2>&1 >/dev/null)"
expect_rc  "locate: kb missing from PATH exits 127" 127 "$rc"
expect_empty "locate: kb missing from PATH prints no path" "$out"
expect_contains "locate: kb missing from PATH says how to install" "pip install knowsys" "$err"

# --- kb_first_hook.sh -----------------------------------------------------------------
out="$(hook_input "$TMP/solo/demo-kb" "$P_CODE" | \
       env CLAUDE_PLUGIN_ROOT="$PLUGIN_ROOT" bash "$HOOK" 2>/dev/null)"; rc=$?
expect_rc  "hook: fires inside a KB, exit 0" 0 "$rc"
expect_contains "hook: names the KB it found" "$KB_SOLO" "$out"
expect_contains "hook: emits the right hook event" "UserPromptSubmit" "$out"

out="$(hook_input "$TMP/solo/demo-kb" "$P_CHAT" | \
       env CLAUDE_PLUGIN_ROOT="$PLUGIN_ROOT" bash "$HOOK" 2>/dev/null)"; rc=$?
expect_rc  "hook: non-code prompt exits 0" 0 "$rc"
expect_empty "hook: non-code prompt stays silent" "$out"

out="$(hook_input "$TMP/empty/deep/nested" "$P_CODE" | \
       env CLAUDE_PLUGIN_ROOT="$PLUGIN_ROOT" bash "$HOOK" 2>/dev/null)"; rc=$?
expect_rc  "hook: outside any KB exits 0 (no crash)" 0 "$rc"
expect_empty "hook: outside any KB stays silent" "$out"

out="$(hook_input "$TMP/dirty-kb" "$P_CODE" | \
       env CLAUDE_PLUGIN_ROOT="$PLUGIN_ROOT" bash "$HOOK" 2>/dev/null)"; rc=$?
expect_rc  "hook: KB with findings exits 0" 0 "$rc"
expect_contains "hook: KB with findings still names the KB" "$KB_DIRTY" "$out"
expect_contains "hook: KB with findings warns the corpus is not clean" "findings" "$out"

out="$(hook_input "$TMP/ws/sub" "$P_CODE" | \
       env CLAUDE_PLUGIN_ROOT="$PLUGIN_ROOT" bash "$HOOK" 2>/dev/null)"; rc=$?
expect_rc  "hook: several KBs exits 0" 0 "$rc"
# Needle must distinguish the ambiguous branch from the ordinary reminder: the ordinary
# reminder ALSO contains `--kb "${kb}"`, so matching on "--kb" alone passes even when the
# hook wrongly falls through to the single-KB reminder with an empty kb path.
expect_contains "hook: several KBs says so instead of picking one" "none was selected" "$out"
expect_not_contains "hook: several KBs does not emit the single-KB reminder" "is in scope at" "$out"

out="$(hook_input "$TMP/solo/demo-kb" "$P_CODE" | \
       env CLAUDE_PLUGIN_ROOT="$PLUGIN_ROOT" PATH=/usr/bin:/bin bash "$HOOK" 2>/dev/null)"; rc=$?
expect_rc  "hook: kb not installed exits 0 (no crash)" 0 "$rc"
# Deliberately runs AFTER the same cwd was cached above: a cached answer must not outlive
# the uninstall of the tool the reminder tells you to run.
expect_empty "hook: kb not installed stays silent even with a warm cache" "$out"

out="$(printf 'not json at all' | env CLAUDE_PLUGIN_ROOT="$PLUGIN_ROOT" bash "$HOOK" 2>/dev/null)"; rc=$?
expect_rc  "hook: malformed stdin exits 0 (no crash)" 0 "$rc"
expect_empty "hook: malformed stdin stays silent" "$out"

out="$(hook_input "$TMP/ws/sub" "$P_CHAT" | \
       env CLAUDE_PLUGIN_ROOT="$PLUGIN_ROOT" bash "$HOOK" 2>/dev/null)"; rc=$?
expect_rc  "hook: several KBs + non-code prompt exits 0" 0 "$rc"
expect_empty "hook: several KBs + non-code prompt stays silent" "$out"

# --- discovery cost -------------------------------------------------------------------
# On a real corpus `kb doctor` validates every entity, and the hook pays that on EVERY
# prompt. Measuring this on an empty `kb init` KB measures the regexes and nothing else,
# so build a KB with a realistic entity count.
BIG="$TMP/big-kb"
(cd "$TMP" && kb init big-kb >/dev/null) || exit 2
python3 - "$BIG/entities" <<'PY'
import os, sys
d = sys.argv[1]
for i in range(320):
    with open(os.path.join(d, f"owner-{i:04d}.yaml"), "w") as f:
        f.write(
            f"id: owner.team-{i:04d}\n"
            "type: owner\n"
            f"title: Team {i:04d}\n"
            "description: Generated fixture for the discovery-cost test.\n"
            "status: active\n"
            "tags: [example]\n"
        )
PY
n_entities="$(ls "$BIG/entities" | wc -l)"
if [ "$n_entities" -ge 300 ]; then ok "cost: fixture has $n_entities entities"
else bad "cost: fixture has >=300 entities" "only $n_entities"; fi

CACHE="$TMP/cache"
ms_now() { python3 -c 'import time; print(int(time.time()*1000))'; }

t0="$(ms_now)"
out="$(hook_input "$BIG" "$P_CODE" | env CLAUDE_PLUGIN_ROOT="$PLUGIN_ROOT" \
       KB_FIRST_HOOK_CACHE_DIR="$CACHE" bash "$HOOK" 2>/dev/null)"; rc=$?
cold=$(( $(ms_now) - t0 ))
expect_rc "cost: cold run exits 0" 0 "$rc"
expect_contains "cost: cold run fires on the big KB" "big-kb" "$out"

# The 400ms threshold below is only INDIRECT evidence of caching: on a fast runner a
# no-cache-write or no-cache-read mutation can still finish a cold `kb doctor` under
# 400ms, so the timing assert alone would not go red. Assert the direct mechanism too:
# a cache file must exist after the cold run, and a warm run must announce a cache hit.
cache_files_after_cold="$(find "$CACHE" -type f 2>/dev/null | wc -l | tr -d ' ')"
if [ "$cache_files_after_cold" -ge 1 ]; then ok "cost: cold run wrote a cache file"
else bad "cost: cold run wrote a cache file" "found $cache_files_after_cold files under $CACHE"; fi

t0="$(ms_now)"
out="$(hook_input "$BIG" "$P_CODE" | env CLAUDE_PLUGIN_ROOT="$PLUGIN_ROOT" \
       KB_FIRST_HOOK_CACHE_DIR="$CACHE" bash "$HOOK" 2>/dev/null)"; rc=$?
warm=$(( $(ms_now) - t0 ))
expect_rc "cost: warm run exits 0" 0 "$rc"
expect_contains "cost: warm run still fires" "big-kb" "$out"
# Threshold, not a ratio: a ratio passes when both runs are slow.
if [ "$warm" -le 400 ]; then ok "cost: warm run <=400ms (cold ${cold}ms, warm ${warm}ms)"
else bad "cost: warm run <=400ms" "cold ${cold}ms, warm ${warm}ms"; fi

debug_err="$(hook_input "$BIG" "$P_CODE" | env CLAUDE_PLUGIN_ROOT="$PLUGIN_ROOT" \
       KB_FIRST_HOOK_CACHE_DIR="$CACHE" KB_FIRST_HOOK_DEBUG=1 bash "$HOOK" 2>&1 >/dev/null)"
expect_contains "cost: warm run reports a cache hit on stderr" "cache hit" "$debug_err"

# The cache must not survive a change to the KB it describes. Break the corpus AND touch
# kb.yaml: a cache that ignored the signature would keep reporting the clean answer.
cat > "$BIG/entities/broken.yaml" <<'YAML'
id: service.caller
type: service
title: Service with a dangling dependency
description: Fixture whose dependsOn points at an id that does not exist.
owner: owner.team-0000
status: active
kind: worker
serviceName: caller
dependsOn:
  - service.ghost
tags: [example]
YAML
touch "$BIG/kb.yaml"
out="$(hook_input "$BIG" "$P_CODE" | env CLAUDE_PLUGIN_ROOT="$PLUGIN_ROOT" \
       KB_FIRST_HOOK_CACHE_DIR="$CACHE" bash "$HOOK" 2>/dev/null)"; rc=$?
expect_rc "cost: run after kb.yaml changed exits 0" 0 "$rc"
expect_contains "cost: cache invalidated by kb.yaml mtime (sees the new findings)" "findings" "$out"

# ...and it must not survive a change the CLOCK cannot see. An mtime taken at whole-second
# resolution is blind to an edit made inside the same second as the cached one, which is
# exactly what a fast CI runner does: the answer went stale silently and stayed stale for
# the whole TTL. Here the timestamp is pinned back to its previous value with `touch -r`,
# so the signature has nothing but the file's CONTENT left to notice the change by.
cp -p "$BIG/kb.yaml" "$TMP/kb.yaml.stamp"
rm -f "$BIG/entities/broken.yaml"           # corpus is clean again -> doctor must go quiet
printf '\n# edited within the same clock tick\n' >> "$BIG/kb.yaml"
touch -r "$TMP/kb.yaml.stamp" "$BIG/kb.yaml"
out="$(hook_input "$BIG" "$P_CODE" | env CLAUDE_PLUGIN_ROOT="$PLUGIN_ROOT" \
       KB_FIRST_HOOK_CACHE_DIR="$CACHE" bash "$HOOK" 2>/dev/null)"; rc=$?
expect_rc "cost: run after same-second kb.yaml edit exits 0" 0 "$rc"
expect_contains "cost: same-second edit still fires" "big-kb" "$out"
expect_not_contains "cost: cache invalidated by kb.yaml content, not just its clock" "findings" "$out"

# A 200KB paste must not blow the hook's time budget (bounded quantifiers in re_path).
# It has to run INSIDE a KB: outside one the hook exits before the regexes ever run, so
# the same test in an empty directory measures nothing.
python3 -c 'print("abcdefghij" * 20000)' > "$TMP/prompt.big"
start=$SECONDS
out="$(hook_input "$TMP/solo/demo-kb" "$TMP/prompt.big" | \
       env CLAUDE_PLUGIN_ROOT="$PLUGIN_ROOT" bash "$HOOK" 2>/dev/null)"; rc=$?
elapsed=$((SECONDS - start))
expect_rc "hook: 200KB prompt exits 0" 0 "$rc"
if [ "$elapsed" -le 5 ]; then ok "hook: 200KB prompt stays under 5s (${elapsed}s)"
else bad "hook: 200KB prompt stays under 5s" "took ${elapsed}s"; fi

printf '\n%d passed, %d failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
