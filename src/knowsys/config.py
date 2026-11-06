#!/usr/bin/env python3
"""
knowsys.config — `kb.yaml` (committed) + `kb.local.yaml` (gitignored, machine-local) +
the `KB_` environment namespace (SPEC-multiuser.md §1).
"""
import os
import re

import yaml

from knowsys.discover import CliError

try:
    from importlib.metadata import version as _pkg_version, PackageNotFoundError
except ImportError:  # pragma: no cover - py<3.8 fallback, not a supported target
    from importlib_metadata import version as _pkg_version, PackageNotFoundError

APIVERSION_SUPPORTED = {1}  # released, still-supported config apiVersions (§1.4)

SLUG_RE = re.compile(r"^[a-z0-9-]+$")

# The closed dimension set of §5.2 — a KB may only constrain these nine, no others.
VOCAB_DIMENSIONS = {
    "service_kind", "storage_kind", "storage_cluster", "topic_kind",
    "alert_severity", "deployment_cluster", "deployment_env",
    "deployment_site", "deployment_variant",
}

KB_YAML_TOP_KEYS = {
    "apiVersion", "name", "knowsys", "repos", "vocabulary", "model", "eval", "spec_baseline",
}
REPO_KEYS = {"remote", "default_rev"}
EVAL_KEYS = {"recall_at_k", "recall_1hop", "k"}
SPEC_BASELINE_KEYS = {"path", "sha256"}
# SPEC §5.4: modelling parameters, not vocabulary — currently just the one.
MODEL_KEYS = {"storage_clustered_kinds"}

# Reserved KB_* namespace (§1.3). KB_REPO_<SLUG> is a family, not a single name.
KNOWN_KB_ENV_VARS = {
    "KB_ROOT", "KB_ENTITIES_DIR", "KB_OUT_DIR", "KB_GEN_DIR", "KB_EVAL_OUT", "KB_VERIFIED_BY",
}


def running_version():
    try:
        return _pkg_version("knowsys")
    except PackageNotFoundError:
        return "0.0.0+unknown"


def _fail(msg):
    raise CliError(msg, code=2)


def _check_unknown(d, allowed, where):
    if not isinstance(d, dict):
        _fail(f"{where}: expected a mapping, got {type(d).__name__}")
    extra = set(d) - allowed
    if extra:
        _fail(f"{where}: unknown key(s) {sorted(extra)}; allowed: {sorted(allowed)}")


def _parse_version_tuple(v):
    parts = []
    for p in v.split(".")[:3]:
        m = re.match(r"\d+", p)
        parts.append(int(m.group()) if m else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def check_knowsys_pin(specifier, running=None):
    """
    Minimal PEP-440-ish comma-separated specifier check (`>=0.1,<0.2`), enough for the
    `knowsys:` pin without pulling in the `packaging` dependency. Raises CliError(2) on
    a specifier the running version does not satisfy (§1.4).
    """
    running = running or running_version()
    run_t = _parse_version_tuple(running)
    ops = {
        ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b,
        "==": lambda a, b: a == b, "!=": lambda a, b: a != b,
        ">": lambda a, b: a > b, "<": lambda a, b: a < b,
    }
    for clause in specifier.split(","):
        clause = clause.strip()
        if not clause:
            continue
        m = re.match(r"(>=|<=|==|!=|>|<)\s*([0-9][0-9.]*)", clause)
        if not m:
            _fail(f"kb.yaml: 'knowsys' specifier '{specifier}' is not understood")
        op, ver = m.group(1), m.group(2)
        if not ops[op](run_t, _parse_version_tuple(ver)):
            _fail(
                f"kb.yaml declares knowsys: \"{specifier}\"; running knowsys is {running}, "
                f"which does not satisfy it — upgrade or pin a compatible knowsys"
            )


def load_kb_yaml(kb_root):
    """Load, and fully validate, `<kb_root>/kb.yaml` (SPEC §1.1). Raises CliError(2) on
    any structural or unknown-key problem. Returns the raw dict (repos/vocabulary/model/
    eval/spec_baseline kept as authored, uninterpreted beyond shape)."""
    path = os.path.join(kb_root, "kb.yaml")
    if not os.path.isfile(path):
        _fail(f"{kb_root}: no kb.yaml found")
    with open(path) as f:
        try:
            data = yaml.safe_load(f)
        except yaml.YAMLError as e:
            _fail(f"{path}: invalid YAML — {e}")
    if data is None:
        data = {}
    _check_unknown(data, KB_YAML_TOP_KEYS, "kb.yaml")

    if "apiVersion" not in data:
        _fail("kb.yaml: missing required key 'apiVersion'")
    api_version = data["apiVersion"]
    if not isinstance(api_version, int) or api_version < 1:
        _fail(f"kb.yaml: apiVersion {api_version!r} is not a valid released version")
    if api_version not in APIVERSION_SUPPORTED:
        highest = max(APIVERSION_SUPPORTED)
        _fail(
            f"kb.yaml declares apiVersion {api_version}; this knowsys supports up to "
            f"{highest} — upgrade knowsys"
        )

    name = data.get("name")
    if not isinstance(name, str) or not SLUG_RE.match(name):
        _fail("kb.yaml: 'name' is required and must match [a-z0-9-]+")

    knowsys_pin = data.get("knowsys")
    if not isinstance(knowsys_pin, str) or not knowsys_pin:
        _fail("kb.yaml: 'knowsys' (a PEP 440-ish specifier) is required")
    check_knowsys_pin(knowsys_pin)

    repos = data.get("repos") or {}
    if not isinstance(repos, dict):
        _fail("kb.yaml: 'repos' must be a mapping")
    for slug, spec in repos.items():
        if not SLUG_RE.match(slug):
            _fail(f"kb.yaml: repos.'{slug}' — slug must match [a-z0-9-]+")
        _check_unknown(spec or {}, REPO_KEYS, f"kb.yaml: repos.{slug}")

    vocabulary = data.get("vocabulary") or {}
    if not isinstance(vocabulary, dict):
        _fail("kb.yaml: 'vocabulary' must be a mapping")
    unknown_dims = set(vocabulary) - VOCAB_DIMENSIONS
    if unknown_dims:
        _fail(
            f"unknown vocabulary dimension {sorted(unknown_dims)}; this knowsys "
            f"({running_version()}) knows: {', '.join(sorted(VOCAB_DIMENSIONS))} — check the "
            f"spelling, or raise the knowsys: pin ({knowsys_pin}) if this dimension was added "
            f"in a newer release"
        )

    model = data.get("model")
    if model is not None:
        # §1.1: unknown keys are a hard error at every level, not just the top. Without
        # this, `model.storage_clustered_kind` (missing the trailing 's') silently reads
        # as "no clustered kinds declared" -> §5.4 fail-closed on every storage entity,
        # and the author sees an unrelated cluster-forbidden error instead of the typo.
        _check_unknown(model, MODEL_KEYS, "kb.yaml: model")
        kinds = model.get("storage_clustered_kinds")
        if kinds is not None and (
            not isinstance(kinds, list) or not all(isinstance(k, str) for k in kinds)
        ):
            _fail("kb.yaml: model.storage_clustered_kinds must be a list of strings")

    ev = data.get("eval")
    if ev is not None:
        _check_unknown(ev, EVAL_KEYS, "kb.yaml: eval")

    sb = data.get("spec_baseline")
    if sb is not None:
        _check_unknown(sb, SPEC_BASELINE_KEYS, "kb.yaml: spec_baseline")
        if os.path.isabs(sb.get("path", "")):
            _fail("kb.yaml: spec_baseline.path must not be absolute")

    return data


def load_kb_local_yaml(kb_root):
    """`<kb_root>/kb.local.yaml` — gitignored, machine-local, the only place an absolute
    path may appear (SPEC §1.2). Absent is normal; returns {}."""
    path = os.path.join(kb_root, "kb.local.yaml")
    if not os.path.isfile(path):
        return {}
    with open(path) as f:
        try:
            data = yaml.safe_load(f)
        except yaml.YAMLError as e:
            _fail(f"{path}: invalid YAML — {e}")
    data = data or {}
    _check_unknown(data, {"repos"}, "kb.local.yaml")
    repos = data.get("repos") or {}
    if not isinstance(repos, dict):
        _fail("kb.local.yaml: 'repos' must be a mapping")
    for slug, val in repos.items():
        # A repo value is a checkout path string (unchanged), or a mapping
        # `{path, rev}` that also pins the git revision drift/freeze read code at.
        if isinstance(val, dict):
            _check_unknown(val, LOCAL_REPO_KEYS, f"kb.local.yaml: repos.{slug}")
            if not isinstance(val.get("path"), str) or not val.get("path"):
                _fail(f"kb.local.yaml: repos.{slug}.path must be a non-empty string")
            rev = val.get("rev")
            if rev is not None and (not isinstance(rev, str) or not rev.strip()):
                _fail(f"kb.local.yaml: repos.{slug}.rev must be a non-empty string")
    return data


LOCAL_REPO_KEYS = {"path", "rev"}


def slug_to_env(slug):
    """`api-monorepo` -> `KB_REPO_API_MONOREPO` (SPEC §1.3; injective because slugs are
    constrained to [a-z0-9-]+)."""
    return "KB_REPO_" + slug.upper().replace("-", "_")


def slug_of(code):
    """Repo slug of a ref's `code.repository` (`repository.<slug>` -> `<slug>`)."""
    repo = (code or {}).get("repository") or ""
    return repo.split(".", 1)[1] if "." in repo else repo


def repo_rev(config, slug):
    """`config.resolve_repo_rev(slug)`, tolerating Config stand-ins that predate it."""
    fn = getattr(config, "resolve_repo_rev", None)
    return fn(slug) if callable(fn) else None


class Config:
    """Merged view of kb.yaml + kb.local.yaml + the KB_ environment, for one resolved
    KB root."""

    def __init__(self, kb_root, kb_yaml, kb_local_yaml):
        self.kb_root = kb_root
        self.raw = kb_yaml
        self.local_raw = kb_local_yaml
        self.name = kb_yaml.get("name")
        self.api_version = kb_yaml.get("apiVersion")
        self.knowsys_pin = kb_yaml.get("knowsys")
        self.repos = kb_yaml.get("repos") or {}
        self.vocabulary = kb_yaml.get("vocabulary") or {}
        self.model = kb_yaml.get("model") or {}
        self.eval = kb_yaml.get("eval")  # None => eval skipped (§8.6 exc. c)
        self.spec_baseline = kb_yaml.get("spec_baseline")  # None => skipped (exc. b)
        self._local_repos = kb_local_yaml.get("repos") or {}
        self._check_env_names()

    def _check_env_names(self):
        """Two slugs that normalise to the same `KB_REPO_<SLUG>` env name would silently
        share one path/rev override — refuse instead."""
        seen = {}
        for slug in sorted(set(self.repos) | set(self._local_repos)):
            name = slug_to_env(slug)
            if name in seen:
                _fail(f"repos '{seen[name]}' and '{slug}' both map to env var {name} "
                      f"(KB_REPO_<SLUG>[_REV]) — rename one slug")
            seen[name] = slug

    def resolve_repo_path(self, slug):
        """Checkout path for `slug`, or None if unmapped (SPEC §1.3 — a normal state,
        not an error). First hit wins: env, then kb.local.yaml."""
        env_val = os.environ.get(slug_to_env(slug))
        if env_val:
            return env_val
        val = self._local_repos.get(slug)
        if isinstance(val, dict):
            return val.get("path")
        return val

    def resolve_repo_rev(self, slug):
        """Git revision to read `slug`'s code at, or None (= read the working tree, the
        pre-rev behaviour). First hit wins: env `KB_REPO_<SLUG>_REV`, then the
        `rev` of a `{path, rev}` mapping in kb.local.yaml."""
        env_val = os.environ.get(slug_to_env(slug) + "_REV")
        if env_val:
            return env_val
        val = self._local_repos.get(slug)
        if isinstance(val, dict):
            return val.get("rev")
        return None

    def unmapped_repos(self):
        return sorted(s for s in self.repos if self.resolve_repo_path(s) is None)


def load_config(kb_root):
    """Load + validate both config files for a resolved KB root. Raises CliError(2)."""
    kb_yaml = load_kb_yaml(kb_root)
    kb_local_yaml = load_kb_local_yaml(kb_root)
    return Config(kb_root, kb_yaml, kb_local_yaml)


def unrecognised_kb_env_vars():
    """Environment variables in the reserved `KB_` namespace that this base does not
    define — a typo'd override is otherwise invisible (§1.3, doctor machine-state warning)."""
    out = []
    for k in os.environ:
        if not k.startswith("KB_"):
            continue
        if k in KNOWN_KB_ENV_VARS or k.startswith("KB_REPO_"):
            continue
        out.append(k)
    return sorted(out)
