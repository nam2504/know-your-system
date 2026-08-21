## 5. Vocabulary

### 5.1 What stays in the base schemas

Only enums the **base itself branches on**, or that are properties of the model rather than of an
organisation: `entityType` · `edgeRel` · `status` (draft/active/deprecated/archived) · HTTP `method`
· `vcs`.

That criterion — *does any code path key on this value?* — is the test to apply to any future enum,
and it is what moved `alert.severity` out (§5.2).

### 5.2 What moves to the KB

Free `string` at the structural layer, checked against `kb.yaml → vocabulary` at the semantic layer.
The mapping from config key to field path is **explicit**, because it is not uniform:

| `vocabulary:` key | field path |
|---|---|
| `service_kind` | `service.kind` |
| `storage_kind` | `storage.kind` |
| `storage_cluster` | `storage.cluster` |
| `topic_kind` | `topic.kind` |
| `alert_severity` | `alert.severity` |
| `deployment_cluster` | `deploymentRef.cluster` |
| `deployment_env` | `deploymentRef.env` |
| `deployment_site` | `deploymentRef.site` |
| `deployment_variant` | `deploymentRef.variant` |

The `deployment_*` rows are the reason this table exists: they map to `deploymentRef.*`, not to an
entity type called `deployment`. An implementation deriving the path by rule would look for the wrong
thing and find nothing — failing open, silently.

- A dimension **absent** from `vocabulary` is **unconstrained** — new users are not forced to
  enumerate their world before writing their first entity. (§8.6 exception (a), argued here: the
  alternative rejects every document until the user has written a complete taxonomy, which is a
  worse failure than a missing check on day one.)
- A dimension **present** is **closed**: a value outside the list is an error, exactly as strict as
  the enum it replaced. Moving vocabulary out must not make any existing KB laxer.

`alert.severity` moved here in revision 2. `page/warning/info` is one organisation's scale — others
use sev1–sev4 or critical/major/minor — and **nothing in the base keys on its value**: the
alert→runbook rule applies to every alert regardless of severity.

### 5.3 Conditional structure is model, not vocabulary — it stays

`storage.schema.json` requires `cluster` for clustered kinds and forbids it otherwise. That
if/then/else is a modelling rule — don't invent a cluster for a store that has none — and remains in
the base, parameterised by `model.storage_clustered_kinds` (§5.4).

The negative fixture asserting that a `not` validator fires on this branch must keep passing. It is
the only thing that detects `effective_schema()` flattening conditionals away, and a flattened
conditional **fails open**: it accepts everything, quietly.

### 5.4 `model:` is not `vocabulary:`

`model.storage_clustered_kinds` lives under `model:`, not `vocabulary:`, because it is not a list of
permitted values for a field — it is a parameter that changes which *structural rule* applies. Mixing
the two kinds of thing in one map was how revision 1 left it dangling and undefined.

| condition | behaviour |
|---|---|
| `model.storage_clustered_kinds` **absent** | `cluster` is **forbidden on every storage** — fail **closed**. A KB that needs clusters declares them. |
| present | `cluster` required for those kinds, forbidden for all others |
| an element not in `vocabulary.storage_kind` (when that is declared) | **error** — it can never match, so it is certainly a typo |
| `vocabulary.storage_kind` absent but `storage_clustered_kinds` present | legal; kinds are unconstrained, the conditional still applies to the listed ones |

Failing closed matters: the alternative — "no parameter, so skip the conditional" — accepts every
document and reports success, the exact fail-open §5.3 exists to prevent.

**This is a deliberate breaking change for existing corpora.** A KB that today has storages carrying
`cluster` becomes invalid the moment the parameterised schema lands, until it declares
`model.storage_clustered_kinds`. That is the intended direction (§5.2 forbids becoming *laxer*; it
does not forbid becoming stricter), but it is not free — and the obvious mitigation does not exist.
The schema ships from the **base** repository and the declaration lives in the **KB** repository, so
there is no single change that can contain both. `apiVersion` does not help either: §1.4 scopes it to
the config contract, and this is entity-schema semantics.

The ordering that does work is the one the `knowsys:` pin (§1.1) exists for:

1. The base releases the parameterised schema under a new package version.
2. Each KB, in **one** commit on its own side, bumps its `knowsys:` specifier **and** adds
   `model.storage_clustered_kinds`.

The reverse order is impossible, not merely inadvisable: §1.1 makes unknown keys a hard error, so a KB
cannot declare `model:` before the base understands it. WP-10 owns step 1 and the matching commit in
the private KB.

**What the pin actually buys, stated exactly.** It does **not** select a base version. `kb` is one CLI
installed once on a machine; `knowsys:` is a specifier the running base checks *itself* against, and
failing it is exit **2** (§1.4). So a KB that has not bumped its pin does not "keep resolving the older
base" — there is no resolver to do that. What happens is:

> the operator upgrades `knowsys`; the un-bumped KB's next `kb check` **refuses to run**, exit 2,
> `kb.yaml pins knowsys ">=0.1,<0.2"; this is 0.2.0 — raise the pin (and add model.storage_clustered_kinds), or install 0.1.x`.

That is the guarantee, and it is worth having: the corpus is never validated against a schema it has
not declared, so the failure is a **setup error naming its own fix**, not a pile of corpus errors
blaming the author for entities that were correct yesterday. Fail loud, not fail open — and never a
promise that the old KB keeps working untouched, which is the reading a WP would otherwise take from
this section.

**Who sequences it, given one installation per machine.** Because the upgrade is machine-wide, the KB
must move first from the KB owner's point of view: bump `knowsys:` **and** add `model:` in one commit,
land it, and only then upgrade the package. A reader who upgrades ahead of the KB gets the exit-2
message above and can either raise the pin or pin the package back. Anyone who cannot coordinate that
— a machine carrying several KBs on different pins is the ordinary case — installs `knowsys` per
project in a virtualenv, which is the only configuration in which two pins can be satisfied at once.
This is a real operational cost of a breaking schema change, and it belongs in the release notes WP-10
writes, not in a footnote.

---

