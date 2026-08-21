## 1. Configuration

Both config files are YAML and both use the `.yaml` extension. There is no `.yml` spelling anywhere
in this project.

### 1.1 `kb.yaml` — committed, describes the KB

Lives at the KB root. Its presence **is** the definition of "this directory is a KB".

```yaml
apiVersion: 1                     # required; see §1.4
name: my-kb                       # required; [a-z0-9-]+, unique among the KBs reachable
                                  #   from one .kb-root (§2.3)
knowsys: ">=0.1,<0.2"             # required; PEP 440 specifier the base checks itself against

repos:                            # see below — required once any entity carries a code ref
  api-monorepo:                   # LOGICAL slug, [a-z0-9-]+ — what code.repository points at
    remote: "https://github.com/acme/api"   # optional; only used by opt-in remote drift (§4.5)
    default_rev: v2.3.0                     # optional; SHOULD be immutable (§4.5)

vocabulary:                       # optional; absent dimension = unconstrained (§5.2)
  service_kind:   [http, grpc, worker]
  storage_kind:   [postgres, redis, s3]
  storage_cluster: [primary, analytics]
  topic_kind: [kafka, pubsub]
  alert_severity: [page, warning, info]
  deployment_cluster: [prod, staging]
  deployment_env: [dev, prod]
  deployment_site: [dc, cloud]
  deployment_variant: [canary]

model:                            # optional; modelling parameters, NOT vocabulary (§5.4)
  storage_clustered_kinds: [postgres]       # kinds for which `cluster` is required

eval:                             # optional; gates `kb eval`. Absent = eval skipped (§8.6 exc. (c))
  recall_at_k: 0.35
  recall_1hop: 0.75
  k: 8

spec_baseline:                    # optional; the authoring-spec drift check (§4.6)
  path: ../files                  # relative to KB root
  sha256: "b0fa90d3…"
```

**Unknown keys are an error at every level**, not just the top — `vocabluary:` and
`vocabulary.service_kinds:` (stray `s`) must both fail. A typo one level down would otherwise
silently make that dimension unconstrained, which is the same fail-open the whole spec exists to
prevent. Enforced by `additionalProperties: false` on every object of the config schema, including
`repos.<slug>`.

`vocabulary:` is itself a **closed key set** — exactly the nine dimensions listed in §5.2, no others.
A KB cannot invent a dimension, because the base has to know which field path a dimension constrains
before it can check anything, and that mapping is data inside the base (§5.2), not a naming
convention it can infer. "The KB owns vocabulary" means the KB owns the *values*; the base owns the
*dimensions*. Adding a dimension is an additive change to the base and does **not** bump `apiVersion`
(§1.4).

Because dimensions are additive, "unknown key" is the **wrong diagnosis** for a key under
`vocabulary:` that this base does not know: the usual cause is not a typo but a KB written against a
newer base. An unknown key **directly under `vocabulary:`** is still an error — silently ignoring it
would make that dimension unconstrained — but its message must name both possibilities and the pinned
version, e.g. `unknown vocabulary dimension 'queue_kind'; this knowsys (0.1.4) knows: service_kind, …
— check the spelling, or raise the knowsys: pin if this dimension was added in a newer release`.
Unknown keys elsewhere keep the plain message. This is fail-loud either way; the change is only that
the operator is told which of the two worlds they are in.

`spec_baseline.path` is relative to the KB root and **may use `../`**. That is the ordinary case: the
authoring spec usually lives beside the KB rather than inside it. The file is only ever read. This
does not conflict with §3.2, which forbids `../` in `code.file` — that path is resolved against a
repository root, and escaping it would place the reference outside the repository it claims to be in.
Absolute paths remain forbidden here, per rule §8.2.

`repos:` is required **once any entity carries a code ref**. That condition depends on corpus
content, so it cannot be expressed in the config schema: it is checked at the **semantic layer**,
alongside the code-ref rules of §3.2. Do not attempt to encode it in JSON Schema.

### 1.2 `kb.local.yaml` — gitignored, describes *this machine*

```yaml
repos:
  api-monorepo: /home/someone/work/api      # absolute path to a local checkout
```

This file is the **only** place an absolute path may appear, and it is never committed. `kb init`
writes it into `.gitignore`. The path need not be a git checkout (§4.2 defines what that costs).

### 1.3 Repo path precedence, and the `KB_` namespace

For repo `<slug>`, the checkout path resolves in this order, first hit wins:

1. `KB_REPO_<SLUG>` env var, where `<SLUG>` is the slug uppercased with `-` → `_`
   (`api-monorepo` → `KB_REPO_API_MONOREPO`)
2. `kb.local.yaml` → `repos.<slug>`
3. *(nothing)* → the repo is **unmapped**; see §4.3. A normal state, not an error.

Env wins over file so CI can map repos without writing files.

Repo slugs are constrained to `[a-z0-9-]+` (§1.1). This is what makes slug → env var **injective**:
without it, `api-monorepo` and `api_monorepo` would collide on one variable.

`KB_*` is a **reserved namespace** owned by the base. Currently defined: `KB_ROOT`, `KB_REPO_*`,
`KB_ENTITIES_DIR`, `KB_OUT_DIR`, `KB_GEN_DIR`, `KB_EVAL_OUT`, `KB_VERIFIED_BY`. A KB may not
introduce its own `KB_*` variables; `kb doctor` reports unrecognised ones as a machine-state warning
(§6.2), because a typo'd override is otherwise invisible.

### 1.4 `apiVersion` and compatibility

`apiVersion` describes the **config contract**, not the package version.

- Bump **only on a breaking change** — a key removed, renamed, or given different semantics.
  Additive changes (a new optional key, a new vocabulary dimension) do **not** bump it. Bumping on
  additive changes would break every existing KB for no reason.
- Reading an `apiVersion` **higher** than supported → exit **2**:
  `kb.yaml declares apiVersion N; this knowsys supports up to M — upgrade knowsys`. No best-effort
  parse: a config it does not understand is a setup error, not a corpus finding.
- Reading a **lower, previously released** `apiVersion` → **supported**. This is a deliberate
  commitment: old KBs keep working across major versions of the tool. A version may only be dropped
  after being marked deprecated in a release, and dropping it then produces the same exit-2 message
  shape. `apiVersion: 0` and any version never released are errors, not "old".
- A `knowsys:` specifier the running version does not satisfy → exit **2**.
- `apiVersion` covers the **config contract only**. Entity-schema semantics (§5) are versioned by the
  package version and constrained by the KB's `knowsys:` specifier, not by `apiVersion`; §5.4 gives
  the release ordering a breaking schema change must follow.

---

