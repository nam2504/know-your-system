#!/usr/bin/env python3
"""
Semantic validator: validates the normalized Canonical Model against semantic rules.

Rules (errors):
- Ref existence: every id in edges[] (to/from) exists in registry
- Code repository: every code.repository (entity + inline steps) exists, is a repository,
  and agrees with the first path segment of code.file (paths are workspace-relative)
- UID uniqueness: no two dashboards share a `uid`
- Alert→runbook: every alert must have exactly one runbook reference
- Edge-field coverage: every canonicalId-typed schema property is wired into the
  normalizer, so no declared reference can silently emit no edge and escape ref checking

Rules (warnings):
- Cycles: a `next` edge forming a backward loop without `loop: true`
- Service cycles: dependencies forming a cycle (reported with the full path)
- Manifest phantom ids: MANIFEST.md names an id absent from the registry
- Step order: if a flow has steps, forward references are OK; backward refs need loop:true

Input: generated/entities.json (full normalized entities with edges) + generated/registry.json
Output: generated/validation-semantic.json with {errors: [], warnings: []}

Exit 0 if errors is empty, 1 otherwise.
"""

import sys
import os
import re
import glob
import json
from pathlib import Path
from collections import defaultdict, deque

from knowsys.index import REFERENCE_FIELDS, NESTED_REFERENCE_FIELDS

# canonicalId-typed schema properties that deliberately do NOT become edges.
# `id` is the entity's own identity; `owner` is metadata on CanonicalEntity (ADR: owner is a
# field, not an edge); `repository` lives inside codeRef and is checked by check_code_repository.
NON_EDGE_CANONICAL_FIELDS = {"id", "owner", "repository"}

def get_repo_root():
    """Return the path to the knowledge base root, or None if none can be resolved.

    SPEC §2.1: resolve_kb() is the single entry point; no module here may derive the KB
    root from `__file__`. This function is soft on purpose: it backs two auxiliary,
    best-effort checks below (MANIFEST.md phantom ids, edge-field schema coverage) that
    must not hard-fail a caller (e.g. the base's own pytest suite) that has no KB context
    at all — an unresolvable root just means "nothing to check", not a setup error. Any
    check that treats a missing KB root as a hard error belongs in cli.py, which calls
    resolve_kb() directly instead of through this function.
    """
    from knowsys.discover import resolve_kb, CliError
    try:
        return resolve_kb()
    except CliError:
        return None

def gen_dir():
    """Generated-artifacts dir; overridable via KB_GEN_DIR (used by broken-fixture tests).

    N1 fix: unlike get_repo_root() above (soft, backs two best-effort auxiliary checks),
    this one needs a real KB — there is no meaningful "generated/" without one — so it
    calls resolve_kb() directly and lets CliError propagate instead of routing through
    get_repo_root() and TypeError-ing on os.path.join(None, ...).
    """
    if os.environ.get("KB_GEN_DIR"):
        return os.environ["KB_GEN_DIR"]
    from knowsys.discover import resolve_kb
    return os.path.join(resolve_kb(), "generated")

def load_artifacts():
    """Load registry.json and entities.json."""
    gen = gen_dir()

    registry_path = os.path.join(gen, "registry.json")
    entities_path = os.path.join(gen, "entities.json")

    try:
        with open(registry_path) as f:
            registry = json.load(f)
    except Exception as e:
        return None, None, f"Failed to load registry.json: {e}"

    try:
        with open(entities_path) as f:
            entities = json.load(f)
    except Exception as e:
        return None, None, f"Failed to load entities.json: {e}"

    return registry, entities, None

def check_ref_existence(entities, registry):
    """
    Validate that every id in edges[] exists in registry.
    Account for lifted steps (step.<flow>.<id>).
    """
    errors = []
    all_ids = set(registry.keys())

    # Build set of all lifted step ids
    lifted_step_ids = set()
    for eid, entity in entities.items():
        if entity.get('type') == 'flow':
            flow_slug = eid.split('.')[1]
            if 'steps' in entity:
                for step in entity['steps']:
                    step_id = f"step.{flow_slug}.{step.get('id')}"
                    lifted_step_ids.add(step_id)

    all_valid_ids = all_ids | lifted_step_ids

    # Check all edges
    for eid, entity in entities.items():
        edges = entity.get('edges', [])
        for edge in edges:
            from_id = edge.get('from')
            to_id = edge.get('to')

            if from_id and from_id not in all_valid_ids:
                errors.append({
                    'entity_id': eid,
                    'rule': 'ref_existence',
                    'message': f"Edge from '{from_id}' (does not exist in registry or lifted steps)",
                    'severity': 'error'
                })

            if to_id and to_id not in all_valid_ids:
                errors.append({
                    'entity_id': eid,
                    'rule': 'ref_existence',
                    'message': f"Edge to '{to_id}' (does not exist in registry or lifted steps)",
                    'severity': 'error'
                })

    return errors

def _walk_nested_code_refs(node, pointer, visit):
    """Call `visit(pointer, code_dict)` for every `code:` mapping found under `node` at
    any depth (steps, panels, or anything a future schema adds) — S5 fix: this used to
    check only `type == 'flow'` -> `steps[]`, which the WP-6 migration's own
    `scripts/migrate_coderefs.py` does NOT restrict itself to (it rewrites every nested
    `code:` it finds, keyed by JSON pointer, per §4.2). A `dashboard.panels[].code` was
    being rewritten without ever being validated. `pointer` accumulates the JSON-pointer
    path from the entity root, matching §4.2's provenance-key shape."""
    if isinstance(node, dict):
        for k, v in node.items():
            child = f"{pointer}/{k}"
            if k == 'code':
                visit(child, v)
            else:
                _walk_nested_code_refs(v, child, visit)
    elif isinstance(node, list):
        for i, item in enumerate(node):
            _walk_nested_code_refs(item, f"{pointer}/{i}", visit)


def check_code_repository(entities, registry, config=None):
    """
    Validate every code: ref — entity-level, plus every `code:` nested anywhere else in
    the entity's document (steps, panels, ...) — against SPEC-multiuser.md §3.2's
    repository-identity table (WP-6: the pre-WP-6 workspace-relative rule below is gone —
    `file` is now repo-relative and must NOT start with the repo's slug):

      1. code.repository names an entity that exists, and it is of type 'repository'.
      2. code.repository's slug is a key of kb.yaml -> repos                    (error)
      3. code.file is not absolute, does not contain a '..' path segment, and
         does not start with '<slug>/' (that would be a relapse into the
         deleted workspace-relative form)                                     (error)
      4. a slug declared under kb.yaml -> repos with no matching repository.*
         entity is legal (e.g. declared ahead of authoring)                    (warning)

    `config` carries kb.yaml's `repos:` map (§3.2); resolved lazily via
    load_config_for_vocabulary() when not supplied, same pattern as check_vocabulary.
    """
    if config is None:
        config = load_config_for_vocabulary()
    repo_slugs = set(config.repos or {})

    errors = []
    warnings = []

    def check_one(owner_id, where, code):
        if not isinstance(code, dict):
            return
        repo = code.get('repository')
        file = code.get('file')
        # Presence/shape is the structural schema's job; only validate what is there.
        if not repo or not isinstance(file, str) or not file:
            return

        target = registry.get(repo)
        if target is None:
            errors.append({
                'entity_id': owner_id,
                'rule': 'code_repository_ref',
                'message': f"{where} code.repository '{repo}' does not exist in registry",
                'severity': 'error'
            })
        elif target.get('type') != 'repository':
            errors.append({
                'entity_id': owner_id,
                'rule': 'code_repository_ref',
                'message': f"{where} code.repository '{repo}' is type '{target.get('type')}', expected 'repository'",
                'severity': 'error'
            })

        if '.' not in repo:
            return  # malformed canonicalId; nothing further is decidable from the string
        slug = repo.split('.', 1)[1]

        if slug not in repo_slugs:
            errors.append({
                'entity_id': owner_id,
                'rule': 'code_repository_ref',
                'message': (
                    f"{where} code.repository '{repo}' slug '{slug}' is not a key of "
                    f"kb.yaml -> repos"
                ),
                'severity': 'error'
            })

        # N2 fix: '..' is a path SEGMENT, not just a literal leading substring — a
        # literal `file.startswith('../')` check misses `sub/../../other-repo/x`, which
        # escapes the repo root exactly as much as a leading '../' does.
        # N3 fix: §3.2 forbids `file` starting with `<slug>/` — `file == slug` (no
        # trailing path at all, e.g. `file: myrepo`) is not that shape and must not error.
        escapes_root = '..' in file.split('/')
        if os.path.isabs(file) or escapes_root or file.startswith(slug + '/'):
            errors.append({
                'entity_id': owner_id,
                'rule': 'code_repository_ref',
                'message': (
                    f"{where} code.file '{file}' must be repo-relative: not absolute, "
                    f"not containing a '..' path segment, and not starting with the "
                    f"repo slug '{slug}/' (the workspace-relative form is no longer valid)"
                ),
                'severity': 'error'
            })

    for eid, entity in entities.items():
        check_one(eid, 'entity', entity.get('code'))
        for k, v in entity.items():
            if k in ('id', 'code'):
                continue  # top-level `code:` already handled above
            _walk_nested_code_refs(
                v, f"/{k}",
                lambda ptr, code, _eid=eid: check_one(_eid, f"nested ref {ptr}", code)
            )

    existing_repo_ids = {eid for eid, e in registry.items() if e.get('type') == 'repository'}
    for slug in sorted(repo_slugs):
        rid = f"repository.{slug}"
        if rid not in existing_repo_ids:
            warnings.append({
                'entity_id': 'kb.yaml',
                'rule': 'code_repository_ref',
                'message': (
                    f"repos.{slug} is declared in kb.yaml but no '{rid}' entity exists "
                    f"(legal, e.g. declared ahead of authoring)"
                ),
                'severity': 'warning'
            })

    return errors, warnings

def _canonical_id_fields(node, out, key=None, depth=0):
    """Walk a schema and collect property names whose subschema mentions canonicalId."""
    if depth > 8 or not isinstance(node, (dict, list)):
        return
    if isinstance(node, list):
        for item in node:
            _canonical_id_fields(item, out, key, depth + 1)
        return
    ref = node.get("$ref")
    if isinstance(ref, str) and ref.endswith("#/definitions/canonicalId") and key:
        out.add(key)
    for k, v in node.items():
        if k == "properties" and isinstance(v, dict):
            for pname, pschema in v.items():
                _canonical_id_fields(pschema, out, pname, depth + 1)
        else:
            _canonical_id_fields(v, out, key, depth + 1)


def check_edge_field_coverage(schema_dir=None):
    """
    Every canonicalId-typed property in schema/ must be wired into the normalizer.

    This is the guard for a bug class that stayed invisible for the KB's whole life:
    `dashboard.metrics` was declared in the schema AND documented in AUTHORING.md's
    edge-ownership table, but was absent from build_index.REFERENCE_FIELDS. So it emitted no
    edges — all six dashboards sat isolated in the graph, and the ids inside `metrics:` were
    never dangling-ref checked. Nothing failed, because nothing compared the two lists.
    This does.
    """
    errors = []
    if schema_dir is None:
        # Schema ships inside the installed package, not the KB root — it needs no KB
        # context at all. (Pre-existing bug carried from the WP-1 move: this used to
        # glob get_repo_root()/schema, a directory that stopped existing once schema/
        # moved into the package, so this check silently covered zero files. Fixed here
        # as a direct consequence of no longer deriving the KB root from __file__.)
        from importlib import resources
        schema_dir = str(resources.files("knowsys") / "schema")
    known = set(REFERENCE_FIELDS) | set(NESTED_REFERENCE_FIELDS) | NON_EDGE_CANONICAL_FIELDS
    # keys nested inside NESTED_REFERENCE_FIELDS items (e.g. checkpoints[].step)
    known |= {key for key, _rel in NESTED_REFERENCE_FIELDS.values()}

    for path in sorted(glob.glob(os.path.join(schema_dir, "*.json"))):
        if os.path.basename(path) == "_common.schema.json":
            continue
        with open(path) as f:
            doc = json.load(f)
        fields = set()
        _canonical_id_fields(doc, fields)
        for field in sorted(fields - known):
            errors.append({
                'entity_id': os.path.basename(path),
                'rule': 'edge_field_coverage',
                'message': (
                    f"schema property '{field}' is typed canonicalId but is not in "
                    f"build_index.REFERENCE_FIELDS / NESTED_REFERENCE_FIELDS, so it emits no "
                    f"edge and its target is never dangling-ref checked. Wire it up, or add "
                    f"it to NON_EDGE_CANONICAL_FIELDS if it is intentionally not an edge."
                ),
                'severity': 'error'
            })
    return errors


# SPEC §5.2 — the config key -> field path map is DATA, written out explicitly, because
# it is not uniform: the four `deployment_*` rows constrain `deploymentRef.*` inside a
# service's `deployments:` list, not an entity type called `deployment`. An implementation
# deriving the path by rule ("<type>_<field>") would look for a `deployment` entity, find
# none, and pass while checking nothing.
VOCAB_ENTITY_FIELDS = {
    "service_kind": ("service", "kind"),
    "storage_kind": ("storage", "kind"),
    "storage_cluster": ("storage", "cluster"),
    "topic_kind": ("topic", "kind"),
    "alert_severity": ("alert", "severity"),
}
VOCAB_DEPLOYMENT_FIELDS = {
    "deployment_cluster": "cluster",
    "deployment_env": "env",
    "deployment_site": "site",
    "deployment_variant": "variant",
}


def load_config_for_vocabulary():
    """Config for the KB in context. **Raises** CliError if there is none.

    B1 fix: this used to swallow CliError and return None, and check_vocabulary() then
    returned zero errors — so "could not resolve the KB" and "every value is legal" were
    the same observable outcome, while `kb check` went on printing `vocabulary: 9/9
    dimensions constrained` from a *different* source (its own Config). Two numbers from
    two sources can never contradict each other, which is precisely the state SPEC §9
    question 2 asks about: passing without verifying anything. Failing loudly is the only
    honest option, because a KB whose vocabulary was not checked has not been checked.
    """
    from knowsys.discover import resolve_kb
    from knowsys.config import load_config
    return load_config(resolve_kb())


def check_vocabulary(entities, config=None):
    """Domain vocabulary lives in `kb.yaml`, not in the base schemas (SPEC §5.2).

    The structural layer types `kind`/`cluster`/`severity`/`deploymentRef.*` as free
    strings so the base ships generic; this is where a KB's declared lists are enforced.
    Two directions, and both have to hold or the check is worthless:

      - a dimension **absent** from `vocabulary:` is **unconstrained** — a new KB is not
        forced to enumerate its world before writing its first entity;
      - a dimension **present** is **closed** — a value outside the list is an error,
        exactly as strict as the enum it replaced. Moving vocabulary out of the base must
        not make any existing KB laxer.

    Also enforces the §5.4 consistency rule on `model.storage_clustered_kinds`: an element
    that is not a declared `storage_kind` can never match any entity, so it is certainly a
    typo and is reported rather than silently disabling the conditional for that kind.
    """
    errors = []
    if config is None:
        config = load_config_for_vocabulary()   # loud: raises CliError when no KB (B1)

    vocab = config.vocabulary or {}
    model = config.model or {}

    def allowed(dim):
        v = vocab.get(dim)
        return set(v) if isinstance(v, list) else None

    def report(eid, dim, where, value, permitted):
        errors.append({
            'entity_id': eid,
            'rule': 'vocabulary',
            'message': (
                f"{where} is '{value}', which is not in kb.yaml vocabulary.{dim} "
                f"({', '.join(sorted(permitted))})"
            ),
            'severity': 'error',
        })

    for dim, (etype, field) in sorted(VOCAB_ENTITY_FIELDS.items()):
        permitted = allowed(dim)
        if permitted is None:
            continue  # absent dimension = unconstrained
        for eid, entity in sorted(entities.items()):
            if entity.get('type') != etype:
                continue
            value = entity.get(field)
            if isinstance(value, str) and value not in permitted:
                report(eid, dim, f"{etype}.{field}", value, permitted)

    deployment_dims = {d: allowed(d) for d in VOCAB_DEPLOYMENT_FIELDS}
    if any(p is not None for p in deployment_dims.values()):
        for eid, entity in sorted(entities.items()):
            deployments = entity.get('deployments') or []
            if not isinstance(deployments, list):
                continue
            for i, dep in enumerate(deployments):
                if not isinstance(dep, dict):
                    continue
                for dim, field in sorted(VOCAB_DEPLOYMENT_FIELDS.items()):
                    permitted = deployment_dims[dim]
                    if permitted is None:
                        continue
                    value = dep.get(field)
                    if isinstance(value, str) and value not in permitted:
                        report(eid, dim, f"deployments[{i}].{field}", value, permitted)

    clustered = model.get("storage_clustered_kinds")
    if clustered is not None:
        if not isinstance(clustered, list) or not all(isinstance(k, str) for k in clustered):
            errors.append({
                'entity_id': 'kb.yaml',
                'rule': 'model_storage_clustered_kinds',
                'message': "model.storage_clustered_kinds must be a list of strings",
                'severity': 'error',
            })
        else:
            declared_kinds = allowed("storage_kind")
            if declared_kinds is not None:
                for kind in sorted(set(clustered) - declared_kinds):
                    errors.append({
                        'entity_id': 'kb.yaml',
                        'rule': 'model_storage_clustered_kinds',
                        'message': (
                            f"model.storage_clustered_kinds names '{kind}', which is not in "
                            f"vocabulary.storage_kind — it can never match a storage, so the "
                            f"cluster rule it was meant to switch on is silently off"
                        ),
                        'severity': 'error',
                    })
    return errors


def check_manifest_phantom_ids(registry, kb_root_dir=None):
    """
    Ids named in MANIFEST.md that no longer exist → warning (never an error).

    MANIFEST.md is a historical planning record, not the id list, so divergence is expected
    and must not fail the build. But it is still the first thing an author agent reads, so
    an id that was planned and never authored (or authored under a different type) is a live
    trap. Naming them on every run keeps the gap visible instead of silently widening.
    """
    warnings = []
    kb_root_dir = kb_root_dir or get_repo_root()
    if not kb_root_dir:
        return warnings
    path = os.path.join(kb_root_dir, "MANIFEST.md")
    if not os.path.exists(path):
        return warnings
    with open(path) as f:
        text = f.read()
    types = "|".join(sorted({"architecture", "service", "flow", "step", "runbook", "metric",
                             "alert", "dashboard", "topic", "table", "api", "storage",
                             "external", "repository", "owner"}))
    mentioned = set(re.findall(r"`((?:%s)\.[a-z0-9.-]+)`" % types, text))
    for eid in sorted(mentioned - set(registry)):
        warnings.append({
            'entity_id': 'MANIFEST.md',
            'rule': 'manifest_phantom_id',
            'message': f"names '{eid}', which does not exist in the registry "
                       f"(planned but never authored, renamed, or retyped)",
            'severity': 'warning'
        })
    return warnings


def check_cycles(entities):
    """
    Detect cycles:
    - Step cycles (next edges within a flow forming a backward loop without loop:true) → warning
    - Service dependency cycles → warning
    """
    warnings = []

    # Check step cycles within flows
    for eid, entity in entities.items():
        if entity.get('type') == 'flow' and 'steps' in entity:
            steps = entity['steps']
            step_ids = {s.get('id'): i for i, s in enumerate(steps)}

            for i, step in enumerate(steps):
                next_id = step.get('next')
                if next_id and next_id in step_ids:
                    next_idx = step_ids[next_id]
                    if next_idx < i:  # backward edge
                        if not step.get('loop'):
                            warnings.append({
                                'entity_id': eid,
                                'rule': 'step_cycle',
                                'message': f"Step {step.get('id')} has backward next ({next_id}) without loop: true",
                                'severity': 'warning'
                            })

    # Check service dependency cycles
    services_deps = defaultdict(set)
    for eid, entity in entities.items():
        if entity.get('type') == 'service':
            depends_on = entity.get('dependsOn', [])
            if not isinstance(depends_on, list):
                depends_on = [depends_on]
            for dep in depends_on:
                if dep and dep.startswith('service.'):
                    services_deps[eid].add(dep)

    # Detect cycles via DFS. The cycle PATH is the whole point of the warning — "service X
    # has a cyclic dependency" is unactionable without knowing through which services.
    def has_cycle_dfs(node, visited, rec_stack, path, found):
        visited.add(node)
        rec_stack.add(node)
        path.append(node)

        for neighbor in sorted(services_deps.get(node, [])):
            if neighbor not in visited:
                if has_cycle_dfs(neighbor, visited, rec_stack, path, found):
                    return True
            elif neighbor in rec_stack:
                found.extend(path[path.index(neighbor):] + [neighbor])
                return True

        rec_stack.remove(node)
        path.pop()
        return False

    visited = set()
    for service_id in sorted(services_deps):
        if service_id not in visited:
            cycle = []
            if has_cycle_dfs(service_id, visited, set(), [], cycle):
                warnings.append({
                    'entity_id': cycle[0] if cycle else service_id,
                    'rule': 'service_cycle',
                    'message': "Cyclic service dependency: " + " -> ".join(cycle),
                    'severity': 'warning'
                })

    return warnings

def check_uid_uniqueness(entities):
    """Validate that no two dashboards share a uid."""
    errors = []
    uid_map = {}

    for eid, entity in entities.items():
        if entity.get('type') == 'dashboard':
            uid = entity.get('uid')
            if uid:
                if uid in uid_map:
                    errors.append({
                        'entity_id': eid,
                        'rule': 'uid_uniqueness',
                        'message': f"Dashboard shares uid '{uid}' with {uid_map[uid]}",
                        'severity': 'error'
                    })
                else:
                    uid_map[uid] = eid

    return errors

def check_alert_runbook(entities):
    """Validate that every alert has exactly one runbook reference."""
    errors = []

    for eid, entity in entities.items():
        if entity.get('type') == 'alert':
            runbook = entity.get('runbook')
            if not runbook:
                errors.append({
                    'entity_id': eid,
                    'rule': 'alert_runbook',
                    'message': f"Alert missing required 'runbook' field",
                    'severity': 'error'
                })
            elif isinstance(runbook, list):
                if len(runbook) != 1:
                    errors.append({
                        'entity_id': eid,
                        'rule': 'alert_runbook',
                        'message': f"Alert must have exactly one runbook, found {len(runbook)}",
                        'severity': 'error'
                    })
            elif not isinstance(runbook, str):
                errors.append({
                    'entity_id': eid,
                    'rule': 'alert_runbook',
                    'message': f"Alert runbook must be string or list, got {type(runbook).__name__}",
                    'severity': 'error'
                })

    return errors

def validate_semantic(registry, entities, config=None):
    """Run all semantic validation checks.

    `config` is optional only so that callers written before the vocabulary layer existed
    keep working; when it is None the KB is resolved from context and a failure to resolve
    is raised, never swallowed (B1)."""
    errors = []
    warnings = []

    if config is None:
        config = load_config_for_vocabulary()   # loud: raises CliError when no KB (B1)

    errors.extend(check_ref_existence(entities, registry))
    code_repo_errors, code_repo_warnings = check_code_repository(entities, registry, config)
    errors.extend(code_repo_errors)
    warnings.extend(code_repo_warnings)
    errors.extend(check_uid_uniqueness(entities))
    errors.extend(check_alert_runbook(entities))
    errors.extend(check_edge_field_coverage())
    errors.extend(check_vocabulary(entities, config))

    warnings.extend(check_cycles(entities))
    warnings.extend(check_manifest_phantom_ids(registry))

    return errors, warnings

def main():
    registry, entities, err = load_artifacts()
    if err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1

    if not registry or not entities:
        print("ERROR: failed to load artifacts", file=sys.stderr)
        return 1

    errors, warnings = validate_semantic(registry, entities)

    # Prepare output
    out_file = os.path.join(gen_dir(), "validation-semantic.json")

    validation_result = {
        'errors': errors,
        'warnings': warnings,
        'summary': {
            'error_count': len(errors),
            'warning_count': len(warnings)
        }
    }

    with open(out_file, 'w') as f:
        json.dump(validation_result, f, indent=2)

    # Print summary
    print(f"Semantic validation: {len(errors)} errors, {len(warnings)} warnings")

    if errors:
        print("\nErrors:", file=sys.stderr)
        for err in errors:
            print(f"  {err['entity_id']}: {err['message']}", file=sys.stderr)

    if warnings:
        print("\nWarnings:")
        for warn in warnings:
            print(f"  {warn['entity_id']}: {warn['message']}")

    return 1 if errors else 0

if __name__ == "__main__":
    sys.exit(main())
