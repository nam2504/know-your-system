#!/usr/bin/env python3
"""
knowsys.cli — the `kb` console-script entry point (SPEC-multiuser.md §6).

Implements the full CLI surface: init, doctor, build, validate, query, drift, freeze,
eval, check. Every command accepts `--kb <path|name>` (resolved via
knowsys.discover.resolve_kb, §2) and most accept `--json`.
"""
import contextlib
import glob
import io
import json
import os
import re
import shutil
import sys

from knowsys.discover import CliError, resolve_kb, find_kb_yaml_upwards
from knowsys import config as config_mod


# ---------------------------------------------------------------------------
# argv helpers
# ---------------------------------------------------------------------------

def _extract_kb_flag(argv):
    """Pull `--kb <value>` out of argv (it may appear anywhere); return (value, rest)."""
    rest = []
    kb_val = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--kb":
            if i + 1 >= len(argv):
                raise CliError("--kb requires a value", code=2)
            kb_val = argv[i + 1]
            i += 2
            continue
        if a.startswith("--kb="):
            kb_val = a.split("=", 1)[1]
            i += 1
            continue
        rest.append(a)
        i += 1
    return kb_val, rest


def _has_flag(argv, name):
    return name in argv


def _strip_flags(argv, names):
    return [a for a in argv if a not in names]


@contextlib.contextmanager
def _kb_env(kb_root):
    """Temporarily pin $KB_ROOT so delegated single-purpose modules (query, drift, ...),
    which each call resolve_kb() themselves, resolve to the same KB this command already
    picked via --kb / discovery."""
    prev = os.environ.get("KB_ROOT")
    os.environ["KB_ROOT"] = kb_root
    try:
        yield
    finally:
        if prev is None:
            os.environ.pop("KB_ROOT", None)
        else:
            os.environ["KB_ROOT"] = prev


# ---------------------------------------------------------------------------
# init
# ---------------------------------------------------------------------------

def cmd_init(argv):
    kb_arg, rest = _extract_kb_flag(argv)  # --kb is meaningless here but accepted uniformly
    positional = [a for a in rest if not a.startswith("--")]
    if not positional:
        print("usage: kb init <dir>", file=sys.stderr)
        return 2
    target = os.path.abspath(positional[0])

    if os.path.isdir(target) and os.listdir(target):
        raise CliError(f"kb init: {target} already exists and is not empty", code=2)

    # A KB inside a KB makes resolve_kb() permanently ambiguous (§6). S2 fix: check by
    # walking up for kb.yaml only — the full resolve_kb() also honours $KB_ROOT and
    # .kb-root, which describe *this operator's current context*, not whether `target`
    # sits inside a KB. That made `KB_ROOT=<some-other-kb> kb init /new/place` refuse to
    # scaffold an unrelated, non-nested directory, and made a second KB inside a
    # perfectly legal §2.3 multi-KB workspace exit 2 by accident.
    nesting = find_kb_yaml_upwards(os.path.dirname(target))
    if nesting:
        raise CliError(
            f"kb init: {target} would be nested inside an existing KB at {nesting}", code=2
        )

    from importlib import resources
    tmpl_dir = resources.files("knowsys") / "templates"

    # B5 fix: a failure partway through scaffolding (e.g. templates/ missing from the
    # installed package — the exact bug the reviewer found: `docs/entities/` created,
    # then a bare FileNotFoundError, rc=1 instead of 2, leaving a half-built tree that
    # then trips the "already exists and is not empty" guard on retry) must not leave
    # anything behind. `target` is empty at this point (checked above), so on any
    # failure the whole thing is simply removed again.
    pre_existed = os.path.isdir(target)
    try:
        os.makedirs(target, exist_ok=True)
        for d in ("entities", "docs"):
            os.makedirs(os.path.join(target, d), exist_ok=True)

        name = os.path.basename(target.rstrip("/")) or "my-kb"
        name = re.sub(r"[^a-z0-9-]", "-", name.lower()).strip("-") or "my-kb"

        kb_yaml_tmpl = (tmpl_dir / "kb.yaml").read_text()
        with open(os.path.join(target, "kb.yaml"), "w") as f:
            f.write(kb_yaml_tmpl.replace("__KB_NAME__", name))

        shutil.copy(str(tmpl_dir / "kb.local.yaml"), os.path.join(target, "kb.local.yaml"))
        shutil.copy(str(tmpl_dir / "gitignore"), os.path.join(target, ".gitignore"))

        # provenance/ is committed KB content (§4.1) — kb init must not gitignore it.
        os.makedirs(os.path.join(target, "provenance"), exist_ok=True)
        open(os.path.join(target, "provenance", ".gitkeep"), "a").close()
    except Exception as e:
        if pre_existed:
            for entry in os.listdir(target):
                p = os.path.join(target, entry)
                shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        else:
            shutil.rmtree(target, ignore_errors=True)
        raise CliError(f"kb init: failed to scaffold {target}: {e}", code=2)

    print(f"initialised KB '{name}' at {target}")
    return 0


# ---------------------------------------------------------------------------
# build (index + manifest). Reimplemented here (not delegated to index.main()) because
# index.main() hard-errors on zero authored entities, which a freshly `kb init`-ed KB
# always has — see the WP-2 report for why that call was made explicitly, not silently.
# ---------------------------------------------------------------------------

def _do_build(quiet=False, skip_manifest=False):
    from knowsys import index as index_mod, manifest as manifest_mod

    entities, err = index_mod.load_all_entities()
    if err:
        if not quiet:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1, [err], []

    authored = entities or []
    steps = index_mod.lift_steps(authored)
    all_entities = authored + steps
    errors, warnings = index_mod.validate_entities(all_entities)

    registry = index_mod.build_registry(all_entities)
    graph_fwd, graph_back = index_mod.build_graph(all_entities)

    gen_dir = index_mod.out_dir()
    os.makedirs(gen_dir, exist_ok=True)

    with open(os.path.join(gen_dir, "registry.json"), "w") as f:
        json.dump(registry, f, indent=2, sort_keys=True)
    with open(os.path.join(gen_dir, "graph.json"), "w") as f:
        json.dump(graph_fwd, f, indent=2, sort_keys=True)
    with open(os.path.join(gen_dir, "backlinks.json"), "w") as f:
        json.dump(graph_back, f, indent=2, sort_keys=True)

    entities_out = {}
    for entity in all_entities:
        eid = entity.get("id")
        if eid:
            clean = {k: v for k, v in entity.items() if not k.startswith("_")}
            clean["edges"] = index_mod.normalize_entity(entity)
            entities_out[eid] = clean
    with open(os.path.join(gen_dir, "entities.json"), "w") as f:
        json.dump(entities_out, f, indent=2, sort_keys=True)

    search_index = index_mod.build_search_index(all_entities)
    with open(os.path.join(gen_dir, "search-index.json"), "w") as f:
        json.dump(search_index, f, indent=2, sort_keys=True)

    validation = {
        "entity_count": len(authored),
        "lifted_step_count": len(steps),
        "registry_node_count": len(registry),
        "errors": errors,
        "warnings": warnings,
    }
    with open(os.path.join(gen_dir, "validation.json"), "w") as f:
        json.dump(validation, f, indent=2)

    if not quiet:
        print(f"build: {len(authored)} authored entities + {len(steps)} lifted steps, "
              f"{len(registry)} registry ids, {len(errors)} errors, {len(warnings)} warnings")
        for e in errors:
            print(f"  {e}", file=sys.stderr)

    if not skip_manifest:
        manifest_mod.main()  # writes manifest.json; never itself a failure signal
        # manifest.main() prints a fresh buildId/artifactHash on every call, which would
        # make `kb doctor`/`kb validate`'s internal refresh-artifacts step nondeterministic
        # output — those callers pass skip_manifest=True instead.

    return (1 if errors else 0), errors, warnings


def cmd_build(argv):
    kb_arg, rest = _extract_kb_flag(argv)
    kb_root = resolve_kb(kb_arg)
    config_mod.load_config(kb_root)  # fail fast on a broken kb.yaml before touching disk
    _require_entities_dir(kb_root)   # B1: missing dir is exit 2, before generated/ is touched
    with _kb_env(kb_root):
        rc, errors, warnings = _do_build()
    return rc


# ---------------------------------------------------------------------------
# validate (structural + semantic)
# ---------------------------------------------------------------------------

def _entities_dir(kb_root):
    return os.environ.get("KB_ENTITIES_DIR") or os.path.join(kb_root, "entities")


def _require_entities_dir(kb_root):
    """B1 fix: a missing entities directory (corpus lost, or a typo'd KB_ENTITIES_DIR)
    must be a setup error (exit 2, SPEC §6.1), never silently treated as "0 entities,
    0 findings, pass" — that made a lost corpus indistinguishable from an empty one and
    overwrote generated/ with an empty artifact set on top of it. An *existing but
    empty* entities/ (what `kb init` actually produces) is the one case that stays 0/0."""
    target = _entities_dir(kb_root)
    if not os.path.isdir(target):
        raise CliError(f"entities directory not found: {target}", code=2)
    return target


def _do_structural(kb_root, cfg):
    from knowsys import validate_structural as vs

    target = _require_entities_dir(kb_root)
    n_yaml = len(glob.glob(os.path.join(target, "**", "*.yaml"), recursive=True))
    if n_yaml == 0:
        # A freshly `kb init`-ed KB has zero entities. validate_structural.collect()
        # treats an empty target as a "no-input" failure — correct when pointed at a
        # typo'd or missing directory (now caught above, before this point), wrong for
        # a genuinely empty, freshly-scaffolded KB. Short-circuited here rather than
        # changed in validate_structural.py, which WP-2 does not own.
        print(f"entities: 0 found under {target}")
        print("structural: 0 ok, 0 failing (no entities)")
        return 0, []

    # SPEC §5.4: `model.storage_clustered_kinds` is what turns the storage
    # if/then/else conditional from "fail closed on every storage" into "cluster
    # required only for these kinds". load_store()'s no-arg fallback resolves this
    # itself from $KB_ROOT — exactly the __file__-shaped implicit-root path this WP
    # exists to remove — so the resolved `cfg` (already loaded by the caller from the
    # same kb_root) must be threaded through explicitly instead.
    store = vs.load_store(cfg.model.get("storage_clustered_kinds"))
    records, all_ok = vs.collect(target, store)
    ok_n = sum(1 for r in records if r["validator"] == "ok")
    print(f"structural: {ok_n} ok, {len(records) - ok_n} failing")
    for r in records:
        if r["validator"] != "ok":
            print(f"  FAIL {r['file']}  path={r['path']}  validator={r['validator']}  "
                  f"message={r['message']}")
    return (0 if all_ok else 1), records


def _do_semantic():
    from knowsys import validate_semantic as vsem

    registry, entities, err = vsem.load_artifacts()
    if err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1, [err], []
    errors, warnings = vsem.validate_semantic(registry or {}, entities or {})
    print(f"semantic: {len(errors)} errors, {len(warnings)} warnings")
    for e in errors:
        print(f"  {e['entity_id']}: {e['message']}", file=sys.stderr)
    for w in warnings:
        print(f"  {w['entity_id']}: {w['message']}")
    return (1 if errors else 0), errors, warnings


def cmd_validate(argv):
    kb_arg, rest = _extract_kb_flag(argv)
    kb_root = resolve_kb(kb_arg)
    cfg = config_mod.load_config(kb_root)
    with _kb_env(kb_root):
        s_rc, _ = _do_structural(kb_root, cfg)
        b_rc, _, _ = _do_build(quiet=True, skip_manifest=True)  # semantic needs fresh generated/
        m_rc, _, _ = _do_semantic()
    return 1 if (s_rc or b_rc or m_rc) else 0


# ---------------------------------------------------------------------------
# eval
# ---------------------------------------------------------------------------

def cmd_eval(argv):
    kb_arg, rest = _extract_kb_flag(argv)
    kb_root = resolve_kb(kb_arg)
    cfg = config_mod.load_config(kb_root)
    if cfg.eval is None:
        print("eval: skipped (no eval: block in kb.yaml)")
        return 0
    with _kb_env(kb_root):
        from knowsys import eval as eval_mod
        return eval_mod.main(min_recall_at_k=cfg.eval.get("recall_at_k"),
                              min_recall_1hop=cfg.eval.get("recall_1hop"),
                              top_k=cfg.eval.get("k"))


# ---------------------------------------------------------------------------
# freeze
# ---------------------------------------------------------------------------

def cmd_freeze(argv):
    kb_arg, rest = _extract_kb_flag(argv)
    ids = [a for a in rest if not a.startswith("--")]
    if not ids:
        # SPEC §6, §6.1: `kb freeze` with no argument is exit 2, not a bulk refreeze.
        # provenance.main() run with no ids currently DOES refreeze everything — that
        # bulk-refreeze behaviour must never be reachable through `kb freeze` (§4.4 note).
        print("kb freeze: at least one <id> is required (bulk refreeze is not exposed here)",
              file=sys.stderr)
        return 2
    kb_root = resolve_kb(kb_arg)
    config_mod.load_config(kb_root)
    with _kb_env(kb_root):
        from knowsys import provenance as prov_mod
        rc = prov_mod.main(rest)
    return rc


# ---------------------------------------------------------------------------
# drift — never gates `kb check` (SPEC §6)
# ---------------------------------------------------------------------------

def cmd_drift(argv):
    kb_arg, rest = _extract_kb_flag(argv)
    if "--remote" in rest:
        print("kb drift: --remote (SPEC §4.5) is not implemented yet", file=sys.stderr)
        rest = [a for a in rest if a != "--remote"]
    kb_root = resolve_kb(kb_arg)
    config_mod.load_config(kb_root)
    with _kb_env(kb_root):
        from knowsys import drift as drift_mod
        return drift_mod.main(["scan"] + rest)


def cmd_edges(argv):
    """Lint topic consumes/emits edges against code (advisory; see knowsys.edges)."""
    kb_arg, rest = _extract_kb_flag(argv)
    kb_root = resolve_kb(kb_arg)
    cfg = config_mod.load_config(kb_root)
    with _kb_env(kb_root):
        from knowsys import edges as edges_mod
        return edges_mod.main(rest, kb_root=kb_root, cfg=cfg)


def _edges_summary(kb_root, cfg):
    from knowsys import edges as edges_mod
    try:
        edges_mod.main(["--summary"], kb_root=kb_root, cfg=cfg)
    except Exception as e:  # advisory: a lint crash must not change `kb check`
        print(f"edges: skipped ({e})")


# ---------------------------------------------------------------------------
# check = build + validate + eval, prints the drift summary. Drift NEVER gates the exit
# code (SPEC §6): stale/orphaned/unknown/mismatched are printed only.
# ---------------------------------------------------------------------------

def cmd_check(argv):
    kb_arg, rest = _extract_kb_flag(argv)
    # SPEC §7: base CI runs `kb check examples/demo-kb` — a positional path, not
    # `--kb examples/demo-kb`. `check` is the one verb with no other use for a bare
    # positional (unlike query's question, freeze's ids, init's <dir>), so this is
    # scoped to check only rather than folded into _extract_kb_flag generically.
    positional = [a for a in rest if not a.startswith("--")]
    if positional:
        if kb_arg:
            raise CliError("kb check: pass either --kb or a positional path, not both", code=2)
        kb_arg = positional[0]
    kb_root = resolve_kb(kb_arg)
    cfg = config_mod.load_config(kb_root)

    with _kb_env(kb_root):
        s_rc, _ = _do_structural(kb_root, cfg)
        b_rc, b_errors, _ = _do_build()
        m_rc, _, _ = _do_semantic()

        if cfg.eval is None:
            print("eval: skipped (no eval: block in kb.yaml)")
            e_rc = 0
        else:
            from knowsys import eval as eval_mod
            e_rc = eval_mod.main(min_recall_at_k=cfg.eval.get("recall_at_k"),
                                  min_recall_1hop=cfg.eval.get("recall_1hop"),
                                  top_k=cfg.eval.get("k"))

        if cfg.spec_baseline is None:
            print("spec drift: skipped (no spec_baseline in kb.yaml)")
            sd_rc = 0
        else:
            # Spec drift is not code drift: §6 only exempts *code* drift from gating
            # kb check, and §6.1 says exit 1 == findings. Spec drift reports "the
            # authoring spec this KB was written against has changed" — a corpus
            # finding, not the world moving under a correct corpus. Its rc must count.
            from knowsys import spec_drift as spec_drift_mod
            sd_rc = spec_drift_mod.main([])

        # S1 fix: §6 / §9 "coverage block lists every skip" — a KB that declared zero
        # vocabulary dimensions must not look identical to one this base cannot see the
        # constraint state of at all.
        print(f"vocabulary: {len(cfg.vocabulary)}/{len(config_mod.VOCAB_DIMENSIONS)} "
              f"dimensions constrained")

        print()
        from knowsys import drift as drift_mod
        drift_mod.main(["scan"])  # prints the coverage summary; exit code ignored (§6)
        _edges_summary(kb_root, cfg)  # advisory like drift: never gates the exit code

    ok = not (s_rc or b_rc or m_rc or e_rc or sd_rc)
    return 0 if ok else 1


# ---------------------------------------------------------------------------
# doctor — config + corpus health (SPEC §6.2)
# ---------------------------------------------------------------------------

_MUTABLE_REV_NAMES = {"main", "master", "develop", "trunk", "HEAD"}
_IMMUTABLE_REV_RE = re.compile(r"^[0-9a-fA-F]{7,40}$|^v?\d+(\.\d+)*$")


def cmd_doctor(argv):
    kb_arg, rest = _extract_kb_flag(argv)
    strict = _has_flag(rest, "--strict")
    json_flag = _has_flag(rest, "--json")

    try:
        kb_root = resolve_kb(kb_arg)
        cfg = config_mod.load_config(kb_root)
    except CliError as e:
        # "KB cannot be resolved" must be a loud error, never a silent green "nothing to
        # check" — the failure mode this WP was warned against.
        print(f"doctor: error: {e}", file=sys.stderr)
        return e.code

    errors = []
    corpus_warnings = []
    machine_warnings = []

    for var in config_mod.unrecognised_kb_env_vars():
        machine_warnings.append(f"unrecognised KB_* variable in the environment: {var}")

    for slug in cfg.unmapped_repos():
        machine_warnings.append(f"repo '{slug}' declared in repos: but unmapped on this machine")

    for slug, spec in cfg.repos.items():
        rev = (spec or {}).get("default_rev")
        if not rev:
            continue
        if rev in _MUTABLE_REV_NAMES:
            corpus_warnings.append(f"repos.{slug}.default_rev '{rev}' names a mutable branch")
        # else: matches the immutable heuristic, or is unrecognised shape -> left alone
        # (SPEC §6.2: partial by design, offline-only).

    # --json means stdout is a machine contract: nothing but the final JSON object may
    # reach it. The scan below (_do_structural / _do_build / _do_semantic) prints
    # human-progress lines unconditionally for the text mode; under --json those are
    # captured into a throwaway buffer instead of being emitted, rather than teaching
    # each of those shared helpers a --json mode of its own.
    sink = io.StringIO() if json_flag else sys.stdout
    with _kb_env(kb_root), contextlib.redirect_stdout(sink):
        s_rc, s_records = _do_structural(kb_root, cfg)
        for r in s_records:
            if r.get("validator") not in (None, "ok"):
                errors.append(f"structural: {r.get('file')} {r.get('path')}: {r.get('message')}")

        b_rc, b_errors, _ = _do_build(quiet=True, skip_manifest=True)
        for e in b_errors:
            if "duplicate id" in e:
                errors.append(f"corpus: duplicate entity id — {e}")
            else:
                errors.append(f"corpus: {e}")

        m_rc, m_errors, m_warnings = _do_semantic()
        for e in m_errors:
            rule = e.get("rule")
            if rule == "ref_existence":
                errors.append(f"dangling reference: {e['entity_id']}: {e['message']}")
            elif rule == "code_repository_ref":
                errors.append(f"code.repository: {e['entity_id']}: {e['message']}")
            else:
                errors.append(f"corpus: {e['entity_id']}: {e['message']}")

        # repos: entry with no repository.* entity -> corpus warning
        from knowsys import index as index_mod
        try:
            with open(os.path.join(index_mod.out_dir(), "registry.json")) as f:
                registry = json.load(f)
        except OSError:
            registry = {}
        repo_entity_slugs = {
            eid.split(".", 1)[1] for eid, e in registry.items()
            if e.get("type") == "repository" and "." in eid
        }
        for slug in cfg.repos:
            if slug not in repo_entity_slugs:
                corpus_warnings.append(f"repos.{slug} has no repository.{slug} entity")

        # WP-9: refs with no provenance row at all (`unknown`, §6.2 "references with no
        # provenance row") and refs whose row names a different file (`mismatched`,
        # counted separately from `unknown` per §6.2 — the two demand opposite actions).
        # Both are CORPUS warnings, never errors: an unverified ref is not proof the
        # corpus is wrong, only that nobody has attested to it yet (§4.3). `unmapped` is
        # deliberately excluded here — that is machine-state (§6.2), already reported
        # above via cfg.unmapped_repos().
        #
        # S2 fix (review round 1): read provenance the same way `kb freeze` writes it —
        # `provenance.load_all()` over the sharded `provenance/<type>.yaml` (§4.2, §7).
        # The earlier version read a hardcoded `provenance.json`, a third copy of the
        # same bug `drift.py`/`query.py` were just fixed for elsewhere: once every real
        # KB has migrated to shards, that file is permanently absent, `load_json(..., {})`
        # silently returns `{}`, and every ref reports `unknown` — with `strict-doctor:
        # true` the kb-pr.yml default, every downstream PR goes red at once.
        from knowsys import drift as drift_mod
        from knowsys import provenance as provenance_mod
        # B3 fix (review round 2): the coverage line itself is NOT a §6.2 table entry —
        # it is the "print your coverage" obligation of §6/§8.8, informational even on a
        # perfectly clean corpus (0/0 still prints). It must never land in
        # `corpus_warnings`: that list is exactly the §6.2 table, and `--strict`
        # promotes every entry in it to an error — a clean KB with zero code refs was
        # going red under `kb doctor --strict` purely because this line existed, which
        # is exactly the "kb-pr.yml defaults to strict-doctor: true" blast radius the
        # review flagged. `provenance_coverage` is reported separately, in both output
        # modes, and never touches `exit_code`.
        entities_json = os.path.join(kb_root, "generated", "entities.json")
        provenance_coverage = None
        if not os.path.exists(entities_json):
            # S3 fix: a silently-skippable check must print that it skipped (§6/§8.8) —
            # drift.py:217 already does this for the identical missing-artifact case.
            provenance_coverage = (
                "provenance: skipped (no generated/entities.json — run `kb build` first)"
            )
        else:
            code_refs = drift_mod.entity_code_refs(kb_root)
            prov = provenance_mod.load_all(kb_root)
            targets = sorted(i for i, c in code_refs.items() if c and c.get("file"))
            # B1 fix (wave D review): unknown/mismatched must be read via
            # drift_mod.provenance_status(), NOT drift_mod.status_for() — status_for()'s
            # step 1 (`unmapped`) short-circuits before step 3 (`unknown`), so on a
            # machine with zero repos mapped (exactly kb-pr.yml's runner, §4.1:
            # kb.local.yaml is gitignored) every ref reported `unmapped` and the coverage
            # line below printed "739/739 refs have a matching provenance row" — a false
            # all-clear that made `strict-doctor: true` (WP-9's kb-pr.yml default) never
            # fire. provenance_status() only looks at the row and the ref's own
            # repository/file spelling (§4.3 steps 3, 4a, 4b — "decidable without
            # checkout"), so it gives the SAME unknown/mismatched counts whether or not
            # any repo is mapped on this machine.
            prov_results = [
                drift_mod.provenance_status(i, code_refs.get(i), prov.get(i))
                for i in targets
            ]
            unknown_refs = [r for r in prov_results if r and r["status"] == "unknown"]
            mismatched_refs = [r for r in prov_results if r and r["status"] == "mismatched"]
            # "how many refs were actually evaluated" (checkout-dependent statuses —
            # fresh/stale/moved/orphaned/4c-mismatched — all need a mapped repo, unlike
            # the provenance count above) is a SEPARATE number, printed alongside so a
            # reader doesn't mistake "has a provenance row" for "was checked against the
            # source on this machine".
            mapped_count = 0
            for i in targets:
                code = code_refs.get(i) or {}
                repo = code.get("repository") or ""
                slug = repo.split(".", 1)[1] if "." in repo else repo
                if cfg.resolve_repo_path(slug) is not None:
                    mapped_count += 1
            provenance_coverage = (
                f"provenance: {len(targets) - len(unknown_refs) - len(mismatched_refs)}"
                f"/{len(targets)} refs have a matching provenance row "
                f"(checkout-independent; repos mapped on this machine for "
                f"{mapped_count}/{len(targets)} refs)"
            )
            if unknown_refs:
                corpus_warnings.append(
                    f"{len(unknown_refs)} reference(s) with no provenance row"
                )
                for r in unknown_refs:
                    corpus_warnings.append(f"  unknown: {r['id']} <- {r['file']}")
            if mismatched_refs:
                corpus_warnings.append(
                    f"{len(mismatched_refs)} reference(s) whose provenance row "
                    f"describes another file (mismatched)"
                )
                for r in mismatched_refs:
                    corpus_warnings.append(f"  mismatched: {r['id']} <- {r['file']}")

    # B2 fix: corpus findings (dangling ref, duplicate id, undeclared repository slug, ...)
    # are exit 1 per SPEC §6.2 — exit 2 is reserved for "KB cannot be resolved / kb.yaml
    # invalid / version mismatch" and other setup errors, already handled above via the
    # CliError catch. Conflating the two meant CI could not tell "your config is broken"
    # from "your corpus has a finding".
    if errors:
        exit_code = 1
    elif strict and corpus_warnings:
        exit_code = 1
    else:
        exit_code = 0

    if _has_flag(rest, "--json"):
        print(json.dumps({
            "kb": kb_root, "errors": errors,
            "corpus_warnings": corpus_warnings, "machine_warnings": machine_warnings,
            "coverage": {"provenance": provenance_coverage},
        }, indent=2, sort_keys=True))
    else:
        print(f"doctor: {kb_root}")
        print(f"  errors: {len(errors)}")
        for e in errors:
            print(f"    {e}")
        print(f"  corpus warnings: {len(corpus_warnings)}")
        for w in corpus_warnings:
            print(f"    {w}")
        print(f"  machine-state warnings: {len(machine_warnings)}")
        for w in machine_warnings:
            print(f"    {w}")
        # B3: informational coverage, printed unconditionally (§6/§8.8), never a
        # corpus_warnings entry — see the comment where provenance_coverage is set.
        print(f"  {provenance_coverage}")

    return exit_code


# ---------------------------------------------------------------------------
# query — delegate straight to knowsys.query, pinning $KB_ROOT so it resolves the same
# KB this dispatcher already picked.
# ---------------------------------------------------------------------------

def cmd_query(argv):
    # WP-8 (S5/N3 fix): `query` is the one command SPEC §2.3 lets fan out across every
    # KB reachable from a `.kb-root` workspace, so resolution can't be the single-KB
    # eager `resolve_kb(kb_arg)` every other command uses — and duplicating a second,
    # narrower resolve here (one more than one KB, one exactly one) was a second source
    # of truth for the same decision, silently out of sync with the `python -m
    # knowsys.query` entry point. `query.main()` now does its own `resolve_kb_multi()`
    # plus the config-validity check (former "B3 fix") itself, on the full argv — `--kb`
    # is parsed there, not stripped here — so this is a straight delegate.
    from knowsys import query as query_mod
    return query_mod.main(argv)


COMMANDS = {
    "init": cmd_init,
    "doctor": cmd_doctor,
    "build": cmd_build,
    "validate": cmd_validate,
    "query": cmd_query,
    "drift": cmd_drift,
    "edges": cmd_edges,
    "freeze": cmd_freeze,
    "eval": cmd_eval,
    "check": cmd_check,
}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help"):
        print("usage: kb <command> [args...]")
        print()
        print("commands:")
        for name in COMMANDS:
            print(f"  {name}")
        return 0 if argv and argv[0] in ("-h", "--help") else 2
    cmd, rest = argv[0], argv[1:]
    handler = COMMANDS.get(cmd)
    if handler is None:
        print(f"kb: unknown command '{cmd}'", file=sys.stderr)
        return 2
    try:
        return handler(rest)
    except CliError as e:
        print(f"kb {cmd}: error: {e}", file=sys.stderr)
        return e.code


if __name__ == "__main__":
    sys.exit(main())
