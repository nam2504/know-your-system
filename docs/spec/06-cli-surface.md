## 6. CLI surface

`kb` is the only entry point. Every command accepts `--kb <path|name>` and `--json`.

| command | does | non-zero on corpus findings? |
|---|---|---|
| `kb init <dir>` | scaffold an empty KB (`kb.yaml`, dirs, `.gitignore`, `kb.local.yaml`) | n/a |
| `kb doctor` | config + corpus health (§6.2) | yes, per §6.2 |
| `kb build` | entities → `generated/` + manifest hashes | yes (1) |
| `kb validate` | structural + semantic (refs, ids, vocabulary, model, cycles, edge ownership) | yes (1) |
| `kb query <q>` | ranked retrieval; `--type --tag --expand --full --fields --drift -n` | **no** — zero hits is a valid answer |
| `kb drift` | code-drift sweep; `--remote` for §4.5, `--strict` below | **no** by default — drift is a report, not a verdict |
| `kb freeze <id>…` | (re)freeze provenance after human verification; `--by <id>` | yes (1) for an unknown id; **2** with no argument, and **2** when the ref's repo is unmapped |
| `kb eval` | retrieval eval against `eval/questions.yaml` and the `eval` gate | yes (1), below gate |
| `kb check` | `build` + `validate` + `eval`, prints the drift summary | yes (1) — **never for drift**, see below |

**Freezing a ref whose repo is unmapped is exit 2, not a row.** There is no file to hash and no human
who could have read it; writing a row anyway would fabricate an attestation, which is worse than
refusing.

**Drift never gates `kb check`.** `stale`, `orphaned`, `unknown` and `mismatched` are printed in the
summary and do not affect the exit code, because drift measures the world moving under a correct
corpus, not a defect in the corpus. This is a deliberate behaviour change: today
`check_code_drift.py scan --strict` exits 1 on `stale`/`orphaned`/`unknown`, and that capability
survives as **`kb drift --strict`**, which a KB's CI may opt into as a separate step.

**`--strict` names two different flags. They are not the same check, and neither is a superset of the
other:**

| flag | what it promotes | exit |
|---|---|---|
| `kb doctor --strict` | **corpus warnings** of the §6.2 table (`repos:` entry with no entity, `default_rev` on a branch, …) | 1 |
| `kb drift --strict` | drift **statuses** `stale`, `orphaned`, `unknown`, `mismatched` | 1 |

Neither promotes machine-state warnings, and neither promotes `unmapped` (§4.3, §6.2) — a reader who
has not cloned a repo must not fail somebody's build. The two are kept under one name because they
mean the same thing to a user ("treat what you would have tolerated as an error"); everything else
about them differs, so a KB's CI must name the command it wants and never assume one implies the
other.

**Who `kb drift --strict` is for.** A KB whose corpus is fully frozen and wants to keep it that way,
typically in CI on a mature KB. It is **not** usable immediately after WP-7: §4.2 deliberately leaves
every nested ref at `unknown`, so it fails corpus-wide until humans freeze them one by one. That is
the designed cost of the migration, not a defect, and it must not be "fixed" by the bulk freeze §4.4
forbids — doing so would mark as verified several hundred references nobody has read.

**Every silently-skippable check prints its coverage.** §3.3 requires this for the migration and the
identical blind spot exists in daily use, so `kb drift` and `kb check` always print, as numbers:

```
refs:       412 mapped / 480 total
step 4:     37 refs unverifiable (legacy rows without repository)   # §4.3 4a
vocabulary: 3/9 dimensions constrained
eval:       skipped (no eval: block in kb.yaml)
spec drift: skipped (no spec_baseline in kb.yaml)
```

The last three are the point of rule §8.8's generalisation: exceptions (a), (b) and (c) of rule §8.6
are *more* invisible than the unmapped-repo case, not less. A KB that misspells its eval file, or has
declared no dimension at all, currently sees a green `kb check` with nothing to indicate how much was
skipped. A number the operator can read is the whole defence; "skipped" printed as a word is enough,
a count where a count exists is better, and silence is what rule 8 forbids.

`kb init` fails when the target exists and is non-empty, **and also when the target would be nested
inside an existing KB** — a KB inside a KB makes `resolve_kb()` permanently ambiguous.

`kb check` is the **corpus** gate — what a KB's own CI runs. It is not the base's self-test: proving
the validators reject bad input lives in the base's `pytest` suite and never ships to a user's KB.

### 6.1 Exit codes

| code | meaning |
|---|---|
| 0 | ok |
| 1 | findings in the corpus |
| 2 | setup/config error **or usage error**: KB not found, unparseable or invalid `kb.yaml`, `apiVersion`/`knowsys` mismatch, ambiguous `--kb`, migration precondition unmet, a command invoked without a required argument |

**Exit 2 applies to every command, including those marked "no" above.** "Never non-zero" in that
table means *never for corpus findings*; a `kb query` run against a broken config must still exit 2
rather than print "no results", which would be a wrong answer dressed as a valid one.

### 6.2 `kb doctor` findings, classified

| finding | class | exit |
|---|---|---|
| KB cannot be resolved / `kb.yaml` invalid / version mismatch | error | **2** |
| two reachable KBs share a `name` | error | **2** |
| duplicate entity id | error (corpus) | **1** |
| dangling reference | error (corpus) | **1** |
| `code.repository` slug not declared in `repos:` | error (corpus) | **1** |
| `repos:` entry with no `repository.*` entity | warning — **corpus** | 0 |
| references with no provenance row (`unknown`) | warning — **corpus** | 0 |
| references whose row describes another file (`mismatched`, §4.3 step 4) | warning — **corpus**, counted and listed separately from `unknown` | 0 |
| `default_rev` names a mutable branch | warning — **corpus** | 0 |
| repo declared in `repos:` but unmapped on this machine | warning — **machine-state** | 0 |
| unrecognised `KB_*` variable in the environment | warning — **machine-state** | 0 |

`--strict` promotes **corpus warnings** to errors (exit 1). It never promotes **machine-state**
warnings: those describe the machine the command happens to be running on, not the KB. Promoting
`unmapped` would turn "I have not cloned repo B" into a build failure and destroy the property §4.3
exists to provide — that a reader can use 80% of a KB without cloning the other 20%.

**`default_rev` names a branch — decided offline.** §4.5 forbids network access outside `--remote`,
and telling a tag from a branch from a sha generally requires asking the remote. This check is
therefore an explicit **heuristic**: a value matching a 7–40 character hex sha, or matching a
version-tag shape (`v?\d+(\.\d+)*`), is treated as immutable; a value in `{main, master, develop,
trunk, HEAD}` is warned about; anything else is left alone. It will miss a branch called `release-3`.
That is accepted — the alternative is either silent egress from `kb doctor` or dropping the check,
and both are worse than a check that is honest about being partial.

`kb doctor --strict` promotes the corpus warnings **in this table only**. It is not `kb drift
--strict`, which promotes drift statuses; §6 tabulates the difference. `mismatched` is listed apart
from `unknown` here for the reason §4.3 gives: the two demand opposite actions, and a single "N refs
unverified" line lets a binding bug hide inside a young corpus.

---

