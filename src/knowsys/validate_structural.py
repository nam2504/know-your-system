#!/usr/bin/env python3
"""
Structural validation layer (STAGE: Validate/structural).
Loads every *.yaml under an example/entities dir (recursively), dispatches to the
entity schema by `type`, validates with JSON Schema Draft 2020-12. This is layer 1
of 2 — semantic rules (ref existence, cycles, uid uniqueness) are validate_semantic.py.

Structural validation intentionally runs on authored YAML fields only; Normalizer-
derived fields (edges, lifted step.* entities) are out of scope.

Why we flatten allOf ourselves:
  The type schemas are `allOf: [{$ref baseEntity}, {type-specific, closure:false}]`.
  Property closure across an allOf branch + $ref needs annotation collection
  (`unevaluatedProperties`), which the pinned jsonschema (4.10.3, no `referencing`)
  does not implement. So we merge the allOf branches into ONE effective object schema
  (base props ∪ branch props, unioned `required`, closure if any branch closed it) and
  validate against that. Nested `$ref`s inside property subschemas (canonicalId,
  codeRef, entityType) still resolve at validate time via RefResolver. This makes the
  schemas — authored as spec-correct `unevaluatedProperties: false` — enforceable here.

Output contract: text mode is for humans; `--json` emits stable records
{file, path, validator, message}. CI asserts file/path/validator, never the message.

Usage: python3 tools/validate_structural.py <dir> [--json]   (default: entities/)
Exit 0 if all valid, 1 otherwise.
"""
import sys, glob, json, os
import yaml
from importlib import resources
from jsonschema import Draft202012Validator, RefResolver

SCHEMA_DIR = str(resources.files("knowsys") / "schema")


def load_store(clustered_kinds=None):
    """Map every schema by bare filename (and by $id) so relative $refs resolve."""
    store = {}
    for p in glob.glob(os.path.join(SCHEMA_DIR, "*.json")):
        with open(p) as f:
            doc = json.load(f)
        store[os.path.basename(p)] = doc
        if "$id" in doc:
            store[doc["$id"]] = doc
    _apply_model_parameters(store, clustered_kinds)
    return store


def declared_clustered_kinds():
    """`kb.yaml -> model.storage_clustered_kinds` for the KB in context, or [] (SPEC §5.4).

    Soft on purpose, like validate_semantic.get_repo_root(): the base's own pytest suite
    has no KB at all, and "no KB in context" means "nothing declared", which is exactly
    the fail-CLOSED state — an empty list forbids `cluster` on every storage. It never
    means "skip the conditional". The KB in context is the one `cli._kb_env()` pinned to
    $KB_ROOT, so this resolves the same KB the command was pointed at (SPEC §2.1).
    """
    try:
        from knowsys.discover import resolve_kb, CliError
        from knowsys.config import load_kb_yaml
        kb_root = resolve_kb()
        model = load_kb_yaml(kb_root).get("model") or {}
    except CliError:
        return []
    kinds = model.get("storage_clustered_kinds")
    return list(kinds) if isinstance(kinds, list) else []


def _apply_model_parameters(store, clustered_kinds=None):
    """Write the KB's declared clustered kinds into the one parameterised point of the
    shipped schemas (SPEC §5.4). Shipped empty; filled here per KB.

    S2 fix: the caller passes the list explicitly, so `load_store()` is a pure function of
    its argument and two runs in the same process cannot disagree because of an ambient
    $KB_ROOT. The implicit resolve is only the fallback for callers that have not been
    threaded through yet (`validate_structural.main()`, and `cli._do_structural` until the
    owner of cli.py passes `cfg.model.get("storage_clustered_kinds")`).
    """
    doc = store.get("storage.schema.json")
    if doc:
        kinds = declared_clustered_kinds() if clustered_kinds is None else list(clustered_kinds)
        doc["definitions"]["clusteredKinds"]["enum"] = kinds
    return store


def deref(node, store):
    """Resolve a {'$ref': 'file.json#/a/b'} node to its target dict."""
    ref = node["$ref"]
    base, _, ptr = ref.partition("#")
    doc = store[base] if base else node
    target = doc
    for part in ptr.split("/"):
        if part:
            target = target[part]
    return target


def effective_schema(schema, store):
    """
    Flatten allOf (resolving top-level $ref branches) into one closed object schema.

    Conditional branches (if/then/else) are NOT flattenable: they carry no properties to merge,
    only rules that depend on the instance. This function used to drop them on the floor, so a
    schema could declare a conditional rule that was never enforced while the harness still
    reported green. They are now preserved verbatim as an allOf on the effective schema, which
    Draft202012Validator applies natively. A conditional branch must therefore constrain only
    `required` — introducing properties inside one would collide with the additionalProperties
    closure below, which does not see inside allOf.
    """
    branches = schema.get("allOf", [schema])
    props, required, closed = {}, [], False
    conditionals = []
    for br in branches:
        b = deref(br, store) if "$ref" in br else br
        if "if" in b:
            conditionals.append(b)
            continue
        for k, v in b.get("properties", {}).items():
            props[k] = v  # later (type-specific) branch overrides base, e.g. type const
        required.extend(b.get("required", []))
        if b.get("additionalProperties") is False or b.get("unevaluatedProperties") is False:
            closed = True
    eff = {"type": "object", "properties": props, "required": sorted(set(required))}
    if closed:
        eff["additionalProperties"] = False
    if conditionals:
        eff["allOf"] = conditionals
    return eff


def collect(target_dir, store):
    """Validate every *.yaml under target_dir (recursive); return (records, all_ok)."""
    files = sorted(glob.glob(os.path.join(target_dir, "**", "*.yaml"), recursive=True))
    if not files:
        files = sorted(glob.glob(os.path.join(target_dir, "*.yaml")))
    records, all_ok = [], True
    if not files:
        return [{"file": target_dir, "path": "(root)", "validator": "no-input",
                 "message": f"no yaml in {target_dir}"}], False
    for fp in files:
        with open(fp) as f:
            data = yaml.safe_load(f)
        name = os.path.relpath(fp, target_dir)
        etype = (data or {}).get("type")
        if not etype:
            records.append({"file": name, "path": "(root)",
                            "validator": "type", "message": "missing 'type'"})
            all_ok = False
            continue
        schema_file = f"{etype}.schema.json"
        if schema_file not in store:
            records.append({"file": name, "path": "(root)", "validator": "schema",
                            "message": f"no schema for type '{etype}'"})
            all_ok = False
            continue
        eff = effective_schema(store[schema_file], store)
        resolver = RefResolver("", eff, store=store)
        validator = Draft202012Validator(eff, resolver=resolver)
        errors = sorted(validator.iter_errors(data), key=lambda e: list(e.path))
        if errors:
            all_ok = False
            for e in errors:
                loc = "/".join(map(str, e.path)) or "(root)"
                records.append({"file": name, "path": loc,
                                "validator": e.validator, "message": e.message})
        else:
            records.append({"file": name, "path": "", "validator": "ok",
                            "message": f"({etype})"})
    return records, all_ok


def main(argv):
    as_json = "--json" in argv
    positional = [a for a in argv if not a.startswith("--")]
    target = positional[0] if positional else "entities"
    store = load_store()
    records, all_ok = collect(target, store)
    if as_json:
        failures = [r for r in records if r["validator"] != "ok"]
        print(json.dumps(failures, indent=2))
    else:
        ok_n = sum(1 for r in records if r["validator"] == "ok")
        for r in records:
            if r["validator"] == "ok":
                continue
            print(f"FAIL {r['file']}")
            print(f"  path      : {r['path']}")
            print(f"  validator : {r['validator']}")
            print(f"  message   : {r['message']}")
        print(f"structural: {ok_n} ok, {len(records) - ok_n} failing")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
