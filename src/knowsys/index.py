#!/usr/bin/env python3
"""
Index builder: loads all YAML from entities/, normalizes, validates, and outputs
canonical JSON artifacts for retrieval and validation.

Output artifacts:
  - generated/registry.json       — flat id→entity map
  - generated/graph.json          — adjacency list (forward + computed backlinks)
  - generated/backlinks.json      — reverse edges by entity id
  - generated/entities.json       — full entity objects with provenance
  - generated/validation.json     — {errors: [], warnings: []}

Exit 0 if validation.errors is empty, 1 otherwise.
"""

import sys
import os
import re
import json
import glob
import yaml
from pathlib import Path
from collections import defaultdict
from datetime import datetime

# Tokens that carry no retrieval signal (mirrors eval/eval_retrieval.py).
STOPWORDS = {
    "how", "does", "do", "what", "which", "where", "when", "why", "who",
    "the", "a", "an", "is", "are", "was", "were", "be", "of", "to", "for",
    "in", "on", "by", "and", "or", "with", "use", "uses", "used", "using",
    "work", "works", "working", "this", "that", "these", "those", "it",
    "its", "from", "into", "as", "at", "we", "you",
}

def tokenize(text):
    """Lowercase, split on non-alphanumeric, drop stopwords and 1-char tokens."""
    toks = re.split(r"[^a-z0-9]+", (text or "").lower())
    return {t for t in toks if len(t) > 1 and t not in STOPWORDS}

def build_search_index(entities):
    """
    Build a retrieval index consumed by tools/query.py: per-entity token *fields* over
    id-slug + title + tags + description, plus an inverted postings map token→[ids] and
    a document-frequency table.
    Structural data (promql, topic names, etc.) is intentionally NOT tokenized — the
    index is for *finding* entities; the entity JSON holds the authoritative values.

    Tokens are kept per field (`strong` = id+title+tags, `weak` = description) instead of
    one flat set, because a token in the title is far stronger evidence than the same token
    buried in a prose description. `df` + `n` let the consumer weight by IDF: in this corpus
    "segment" appears in 76% of entities and must not score like a rare, discriminative term.
    `tokens` (the union) stays for backward compatibility with older consumers.
    """
    docs = {}
    postings = defaultdict(set)
    for e in entities:
        eid = e.get('id')
        if not eid:
            continue
        strong = tokenize(eid.replace('.', ' ').replace('-', ' '))
        strong |= tokenize(e.get('title', ''))
        for tag in e.get('tags', []) or []:
            strong |= tokenize(tag)
        weak = tokenize(e.get('description', '')) - strong
        toks = strong | weak
        docs[eid] = {
            'type': e.get('type'),
            'title': e.get('title'),
            'tags': e.get('tags', []),
            'strong': sorted(strong),
            'weak': sorted(weak),
            'tokens': sorted(toks),
        }
        for t in toks:
            postings[t].add(eid)
    return {
        'n': len(docs),
        'docs': docs,
        'df': {t: len(ids) for t, ids in sorted(postings.items())},
        'postings': {t: sorted(ids) for t, ids in postings.items()},
    }

def get_repo_root():
    """Return the path to the knowledge base root. SPEC §2.1: resolve_kb() is the single
    entry point; no module here may derive the KB root from `__file__`."""
    from knowsys.discover import resolve_kb
    return resolve_kb()

def entities_dir():
    """Entities source dir; overridable via KB_ENTITIES_DIR (used by broken-fixture tests)."""
    return os.environ.get("KB_ENTITIES_DIR") or os.path.join(get_repo_root(), "entities")

def out_dir():
    """Generated-artifacts dir; overridable via KB_OUT_DIR (used by broken-fixture tests)."""
    return os.environ.get("KB_OUT_DIR") or os.path.join(get_repo_root(), "generated")

def load_all_entities():
    """Load all YAML files from entities/ folder and return list of dicts."""
    entities_root = entities_dir()
    entities = []

    # Find all .yaml files recursively
    yaml_files = glob.glob(os.path.join(entities_root, "**/*.yaml"), recursive=True)

    for yaml_file in sorted(yaml_files):
        try:
            with open(yaml_file) as f:
                data = yaml.safe_load(f)
            if data:
                data['_source_file'] = yaml_file
                entities.append(data)
        except Exception as e:
            return None, f"Failed to load {yaml_file}: {e}"

    return entities, None

def lift_steps(entities):
    """
    Lift each flow's inline steps into first-class `step.<flowslug>.<sid>` entities
    (canonical-model.ts: "lift inline flow-steps into their own step entities").

    Each lifted step inherits owner/tags/status from its flow and carries its own
    ref fields (uses/reads/writes/emits/consumes/code) plus a fully-qualified `next`.
    Marked `_derived` so it is excluded from authored counts but appears in the
    registry/graph as a retrievable node. Edge emission stays single-sourced: the
    step's outgoing edges are emitted here (via normalize_entity on the step), and
    the flow emits only `contains` edges to its steps.
    """
    steps = []
    for e in entities:
        if e.get('type') == 'flow' and isinstance(e.get('steps'), list):
            flow_slug = e['id'].split('.', 1)[1]
            for st in e['steps']:
                sid = f"step.{flow_slug}.{st['id']}"
                se = {
                    'id': sid,
                    'type': 'step',
                    'title': st.get('title', sid),
                    'owner': e.get('owner'),
                    'tags': e.get('tags', []),
                    'status': e.get('status', 'active'),
                    '_source_file': e.get('_source_file'),
                    '_derived': True,
                }
                for f in ('uses', 'reads', 'writes', 'emits', 'consumes', 'code'):
                    if f in st:
                        se[f] = st[f]
                if 'next' in st:
                    se['next'] = f"step.{flow_slug}.{st['next']}"
                    if st.get('loop'):
                        se['loop'] = st['loop']
                steps.append(se)
    return steps

# Top-level fields whose value is a canonicalId (or a list of them) → forward edge.
# MUST stay in sync with the schema: any property typed `canonicalId` that is missing here
# emits no edge, so its target never gets dangling-ref checked and the entity is orphaned
# in the graph. tools/validate_semantic.py::check_edge_field_coverage enforces that sync.
REFERENCE_FIELDS = {
    'service': 'belongs-to',
    'entryPoint': 'references',
    'references': 'references',
    'dependsOn': 'depends-on',
    'reads': 'reads',
    'writes': 'writes',
    'emits': 'emits',
    'consumes': 'consumes',
    'uses': 'uses',
    'metric': 'monitors',
    'metrics': 'monitors',
    'monitors': 'monitors',
    'runbook': 'references',
    'flow': 'references',
    'contains': 'contains',
    'storage': 'belongs-to',
}

# field → (key inside each list item, edgeRel). For ids nested in objects.
NESTED_REFERENCE_FIELDS = {
    'checkpoints': ('step', 'references'),
}


def normalize_entity(entity):
    """
    Normalize a raw entity into forward edges:
    1. flow → `contains` edge to each lifted step (makes steps reachable by traversal)
    2. step → `next` edge to the following step (ref fields handled by the generic loop)
    3. generic forward reference edges from reference fields (works for every type)
    4. nested reference fields (runbook checkpoints → step)
    """
    edges = []
    etype = entity.get('type')
    eid = entity.get('id')

    # flow: emit containment edges to its lifted steps
    if etype == 'flow' and isinstance(entity.get('steps'), list):
        flow_slug = eid.split('.', 1)[1]
        for step in entity['steps']:
            edges.append({'rel': 'contains', 'from': eid,
                          'to': f"step.{flow_slug}.{step['id']}"})

    # step: emit its step-to-step next edge (already fully-qualified by lift_steps)
    if etype == 'step' and entity.get('next'):
        edges.append({'rel': 'next', 'from': eid, 'to': entity['next'],
                      'loop': entity.get('loop', False)})

    # Add forward reference edges from entity fields
    for field, rel in REFERENCE_FIELDS.items():
        if field in entity:
            targets = entity[field]
            if not isinstance(targets, list):
                targets = [targets]
            for target in targets:
                if target:
                    edges.append({'rel': rel, 'from': eid, 'to': target})

    # Nested ref fields: ids that live inside a list of objects rather than at top level.
    # These carry canonicalIds too, so they must become edges — otherwise they escape the
    # dangling-ref check entirely and the entity is invisible to graph traversal.
    for field, (key, rel) in NESTED_REFERENCE_FIELDS.items():
        for item in entity.get(field) or []:
            if isinstance(item, dict) and item.get(key):
                edges.append({'rel': rel, 'from': eid, 'to': item[key]})

    return edges

def build_graph(entities):
    """
    Build forward and backward adjacency lists from all edges.
    Returns (graph_fwd, graph_back) where:
      graph_fwd[id] = [{'rel': rel, 'to': id}, ...]
      graph_back[id] = [{'rel': rel, 'from': id}, ...]
    """
    graph_fwd = defaultdict(list)
    graph_back = defaultdict(list)

    for entity in entities:
        eid = entity.get('id')
        edges = normalize_entity(entity)

        for edge in edges:
            # Forward edge
            graph_fwd[edge['from']].append({
                'rel': edge['rel'],
                'to': edge['to'],
                'loop': edge.get('loop', False)
            })
            # Backward edge
            graph_back[edge['to']].append({
                'rel': edge['rel'],
                'from': edge['from'],
                'loop': edge.get('loop', False)
            })

    # Clean up loop=False from output
    for eid in graph_fwd:
        for edge in graph_fwd[eid]:
            if not edge.get('loop'):
                del edge['loop']

    for eid in graph_back:
        for edge in graph_back[eid]:
            if not edge.get('loop'):
                del edge['loop']

    return dict(graph_fwd), dict(graph_back)

def build_registry(entities):
    """Build flat id→entity map (without edges, for compact output)."""
    registry = {}
    for entity in entities:
        eid = entity.get('id')
        if eid:
            registry[eid] = {
                'id': eid,
                'type': entity.get('type'),
                'title': entity.get('title'),
                'status': entity.get('status', 'active'),
                'tags': entity.get('tags', [])
            }
    return registry

def check_duplicate_ids(entities):
    """
    Two entities claiming the same id is data loss, not a style issue: the registry is a
    dict keyed by id, so the last one loaded silently overwrites every earlier one and the
    KB quietly ships with one fewer entity than it has files. Nothing downstream can detect
    that after the fact, so it has to be an error here.

    Also catches an authored entity colliding with a lifted `step.<flow>.<sid>` id.
    """
    errors = []
    seen = {}
    for e in entities:
        eid = e.get('id')
        if not eid:
            continue
        src = e.get('_source_file', 'unknown')
        if e.get('_derived'):
            src = f"{src} (lifted step)"
        if eid in seen:
            errors.append(f"{src}: duplicate id '{eid}' — already defined by {seen[eid]}")
        else:
            seen[eid] = src
    return errors


def validate_entities(entities):
    """Basic validation: check for missing id, type, title, duplicate ids and dangling refs."""
    errors = []
    warnings = []
    all_ids = set(e.get('id') for e in entities if e.get('id'))

    errors.extend(check_duplicate_ids(entities))

    # Build lifted step ids: step.flowslug.s1, etc.
    lifted_step_ids = set()
    for entity in entities:
        if entity.get('type') == 'flow' and 'steps' in entity:
            flow_slug = entity.get('id', '').split('.')[1]
            for step in entity.get('steps', []):
                step_id = f"step.{flow_slug}.{step['id']}"
                lifted_step_ids.add(step_id)

    for entity in entities:
        source = entity.get('_source_file', 'unknown')
        eid = entity.get('id')
        etype = entity.get('type')

        # Required fields
        if not eid:
            errors.append(f"{source}: missing 'id'")
        if not etype:
            errors.append(f"{source}: missing 'type'")
        if not entity.get('title'):
            errors.append(f"{source}: missing 'title'")

        # Check for unexpected 'edges' key (should not be authored)
        if 'edges' in entity:
            errors.append(f"{source}: unexpected 'edges' key (backlinks are generated)")

        # Validate references (skip step.*.sN refs which are lifted)
        edges = normalize_entity(entity)
        for edge in edges:
            target_id = edge['to']
            if target_id not in all_ids and target_id not in lifted_step_ids:
                errors.append(f"{source}: dangling reference to '{target_id}'")

        # Check for step cycles without loop marker
        if etype == 'flow' and 'steps' in entity:
            step_ids = {s['id']: i for i, s in enumerate(entity['steps'])}
            for step in entity['steps']:
                if 'next' in step:
                    next_id = step['next']
                    if next_id in step_ids and step_ids[next_id] < step_ids[step['id']]:
                        if not step.get('loop'):
                            warnings.append(f"{source}: step {step['id']} has backward next ({next_id}) without loop: true")

    return errors, warnings

def main():
    # Load entities
    entities, err = load_all_entities()
    if err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1

    if not entities:
        print("ERROR: no YAML entities found", file=sys.stderr)
        return 1

    # Lift inline flow steps into first-class step entities, then work on the union
    authored = entities
    steps = lift_steps(authored)
    all_entities = authored + steps

    # Validate (over the union, so step ref fields are covered too)
    errors, warnings = validate_entities(all_entities)

    # Build outputs
    registry = build_registry(all_entities)
    graph_fwd, graph_back = build_graph(all_entities)

    # Prepare output directory
    gen_dir = out_dir()
    os.makedirs(gen_dir, exist_ok=True)

    # Write registry.json
    with open(os.path.join(gen_dir, "registry.json"), 'w') as f:
        json.dump(registry, f, indent=2, sort_keys=True)

    # Write graph.json (forward edges)
    with open(os.path.join(gen_dir, "graph.json"), 'w') as f:
        json.dump(graph_fwd, f, indent=2, sort_keys=True)

    # Write backlinks.json (reverse edges)
    with open(os.path.join(gen_dir, "backlinks.json"), 'w') as f:
        json.dump(graph_back, f, indent=2, sort_keys=True)

    # Write entities.json (full entities with provenance)
    entities_out = {}
    for entity in all_entities:
        eid = entity.get('id')
        if eid:
            # Clean up internal fields
            clean = {k: v for k, v in entity.items() if not k.startswith('_')}
            clean['edges'] = normalize_entity(entity)
            entities_out[eid] = clean

    with open(os.path.join(gen_dir, "entities.json"), 'w') as f:
        json.dump(entities_out, f, indent=2, sort_keys=True)

    # Write search-index.json (token sets + inverted postings for tools/query.py)
    search_index = build_search_index(all_entities)
    with open(os.path.join(gen_dir, "search-index.json"), 'w') as f:
        json.dump(search_index, f, indent=2, sort_keys=True)

    # Write validation.json
    validation = {
        'timestamp': datetime.now().isoformat(),
        'entity_count': len(authored),
        'lifted_step_count': len(steps),
        'registry_node_count': len(registry),
        'errors': errors,
        'warnings': warnings
    }

    with open(os.path.join(gen_dir, "validation.json"), 'w') as f:
        json.dump(validation, f, indent=2)

    # Print summary
    print(f"Built {len(authored)} authored entities + {len(steps)} lifted steps")
    print(f"Registry: {len(registry)} ids")
    print(f"Graph edges: {sum(len(v) for v in graph_fwd.values())}")
    print(f"Validation errors: {len(errors)}")
    print(f"Validation warnings: {len(warnings)}")

    if errors:
        print("\nErrors:", file=sys.stderr)
        for err in errors:
            print(f"  {err}", file=sys.stderr)

    if warnings:
        print("\nWarnings:")
        for warn in warnings:
            print(f"  {warn}")

    return 1 if errors else 0

if __name__ == "__main__":
    sys.exit(main())
