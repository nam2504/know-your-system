# `know-your-system` — Claude Code plugin

Three skills and one hook that make an agent **query the knowledge base before re-reading
source**, trust what it finds only as far as the code-drift status allows, and **author**
new KB content on the CLI's own harness instead of hand-rolling one.

The plugin holds no knowledge and no paths. Everything it knows about *which* KB is in
scope comes from `kb doctor --json`, so the plugin and the CLI can never disagree about it.
The KB-location contract is `docs/SPEC-multiuser.md` §2; the exit-code contract is §6.1.

## Requires

- `knowsys` installed, i.e. `kb` on `PATH` (`pip install knowsys`).
- `python3` **or** `jq` for JSON handling. With neither, the hook stays silent.

Nothing here writes to a KB, and nothing here touches the network.

## Install

```
/plugin marketplace add <this repo>
/plugin install know-your-system
```

Or, for local development, point Claude Code at this directory as a plugin root.

## What is in it

| path | what |
|---|---|
| `skills/kb-first/SKILL.md` | the policy: query first, read the drift status, verify before acting |
| `skills/query-kb/SKILL.md` | the mechanics: flags, scoping, answer style |
| `skills/kb-author/SKILL.md` | build or extend a KB: `kb init` → author entities → `kb check` → `kb freeze` |
| `hooks/kb_first_hook.sh` | `UserPromptSubmit` — when a KB is in scope and the prompt is code-ish, injects a one-line reminder with the resolved KB path |
| `scripts/locate_kb.sh` | asks `kb doctor --json` which KB applies; the only place discovery happens |
| `tests/test_plugin.sh` | case matrix — builds throwaway KBs with `kb init` |

## `locate_kb.sh` exit codes

These are a contract, not a detail. "No KB here" and "a KB with a broken corpus" demand
opposite responses, and a caller that collapses them into one boolean will eventually
report a broken KB as an absent one.

| exit | meaning | stdout |
|---|---|---|
| 0 | KB resolved, no findings | the KB path |
| 1 | KB resolved, corpus has findings | the KB path (stderr says what is wrong) |
| 2 | setup error: no KB reachable, or the config is broken | empty |
| 3 | several KBs reachable, none named — pass `--kb <name>` | empty |
| 127 | `kb` is not installed | empty |

`locate_kb.sh` wraps `kb doctor`, which needs exactly one KB — this table is about
commands with that requirement. `kb query` is the one exception (SPEC §2.3): with no
`--kb` it fans out across every reachable KB instead of erroring, and tags each hit
`kb:<name>`.

`kb` itself uses only 0/1/2 (SPEC §6.1). 3 and 127 are this script's own refinements of
"could not give you a KB", and both are reported, never guessed around.

## The hook never breaks a turn

Every path exits 0: `kb` missing, no KB, several KBs, a broken corpus, malformed stdin, a
`kb doctor` that hangs (killed by `timeout`). A reminder is not worth costing someone their
prompt.

- `KB_FIRST_HOOK_DISABLE=1` — turn the hook off without uninstalling.
- `KB_FIRST_HOOK_DEBUG=1` — print on stderr why it stayed silent.
- `KB_FIRST_HOOK_TIMEOUT=<seconds>` — discovery budget, default 5.

`kb doctor` validates the whole corpus, which costs over a second on a few hundred
entities — per prompt, and a hook that slow gets uninstalled. So the result is cached per
working directory, expiring after `KB_FIRST_HOOK_CACHE_TTL` seconds (default 60) **and**
whenever the KB's `kb.yaml` changes — detected by its content checksum plus a sub-second
mtime, so an edit made in the same second as the cached run still invalidates it. It cannot see a corpus edit that flips
clean↔findings within the TTL; set `KB_FIRST_HOOK_NO_CACHE=1` if that matters more than the
latency, or `KB_FIRST_HOOK_CACHE_DIR` to move the cache (default `$TMPDIR/kb-first-cache-<uid>`).
When `kb` is not installed the hook stays silent regardless of what is cached.

## Tests

```
plugin/tests/test_plugin.sh      # needs `kb` on PATH
```

The suite asserts a **red** case for every green one — that the locator fails where it
should, not only that it succeeds where it should. A locator that always printed the same
path would pass a green-only suite.
