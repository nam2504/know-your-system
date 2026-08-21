## 2. Locating the KB

### 2.1 Resolution order

`resolve_kb()` is the single entry point. Every command uses it; **no module may derive the KB root
from `__file__`.** Once the base is installed into site-packages, `__file__` says where the *package*
is, which is unrelated to where the corpus is — that is the bug this rule exists to prevent.

Order, first hit wins:

1. `--kb <arg>` (§2.2)
2. `$KB_ROOT`
3. walk up from `$PWD` looking for `kb.yaml`
4. walk up from `$PWD` looking for `.kb-root` (§2.3), then resolve the entries it names
5. fail with exit 2, listing every location tried

Walking stops at the filesystem root, or at a `.git` directory containing neither marker — the error
names the boundary that stopped it, because "KB not found" without that is unactionable.

**Step 3 short-circuits step 4 by design.** Running from *inside* a KB always means that KB, even
when it belongs to a multi-KB workspace — so `kb query` does **not** fan out in that case. To query
across a workspace, run from outside any KB, or name one with `--kb`. This is a consequence worth
stating because §2.3 advertises fan-out and the two rules meet here.

### 2.2 `--kb` takes a path *or* a name, resolved in that order

1. If the argument resolves to an existing directory containing `kb.yaml` → use it. Done; no
   discovery runs.
2. If the argument **looks like a path** — contains `/`, or names an existing directory — but has no
   `kb.yaml` → exit **2** with `<path> exists but contains no kb.yaml`. It must not fall through to
   name resolution, which would report "no KB named ./some/dir" for the single most common beginner
   mistake.
3. Otherwise treat it as a **name**: run the `.kb-root` discovery of §2.1 step 4 from `$PWD`, load
   each candidate's `kb.yaml`, match on `name`.
4. No match → exit 2 listing the names that were found.

Stating the order this way removes the circularity in "step 1 is `--kb`" — a *name* cannot be
resolved before discovery, only a *path* can.

### 2.3 `.kb-root` — a workspace pointing at its KB(s)

Placed at a *workspace* root: a directory that is not itself a KB but contains or knows about one.
Lines are paths relative to the marker file, or absolute. `#` comments and blank lines ignored.
**More than one line is legal** — that is how one workspace exposes several KBs:

```
knowledge/platform-kb
knowledge/data-kb
```

| case | behaviour |
|---|---|
| entry points at a directory with no `kb.yaml` | **error**, exit 2, naming the entry — never skip silently |
| the same directory listed twice, or reachable twice | de-duplicate by resolved realpath; not an error |
| two KBs reachable from this `.kb-root` share a `name` | **error**, exit 2 — `--kb <name>` would be ambiguous forever. This is the scope in which §1.1's uniqueness rule applies; two KBs in unrelated workspaces may share a name freely |
| `.kb-root` files nested (workspace inside workspace) | the nearest one wins; outer ones are not merged |
| symlink loop while walking | error, exit 2 |

With multiple KBs and no `--kb`, a command needing exactly one KB fails and lists the names.
Read-only commands that can fan out (`kb query`) run across all of them and tag each hit with `kb:`.

**Fan-out `--json` shape is normative**, because the first implementation would otherwise freeze it by
accident: the result is a **flat array of hits**, ranked across all KBs together, each hit carrying a
`"kb": "<name>"` field. It is never a map keyed by KB, and the field is present **even when exactly
one KB was searched** — a consumer must not have to branch on how many KBs happened to be reachable.

**Cross-KB references are not supported at apiVersion 1.** An id in one KB may not point at an entity
in another; each KB is a closed id space. Federation is a query-time concern only.

### 2.4 Stage-level overrides

`KB_ENTITIES_DIR`, `KB_OUT_DIR`, `KB_GEN_DIR`, `KB_EVAL_OUT` redirect a stage's inputs/outputs
*after* `resolve_kb()` has run. They are how the base's own tests point the pipeline at fixtures.

`KB_WORKSPACE_ROOT` is **deprecated and removed at WP-6**. It encodes the workspace-root concept that
§3.1 deletes; keeping a variable that names a concept which no longer exists is how stale mental
models survive a refactor. The tests that used it map repos via `KB_REPO_*` instead.

---

