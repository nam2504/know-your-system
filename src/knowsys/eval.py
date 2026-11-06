#!/usr/bin/env python3
"""
Retrieval evaluator: does the KB let a consumer FIND the right entities from a question?

Moved from eval/eval_retrieval.py (WP-2, mechanical move — logic unchanged). The only
functional fix is import wiring: this used to dynamically load tools/query.py by path,
which WP-1 deleted; it now imports knowsys.query directly, and the KB root comes from
resolve_kb() (SPEC §2.1) instead of a path computed from this file's own location.

The consumer is knowsys.query. This evaluator imports its *actual* scorer and measures
the two paths a consumer really uses:

  path A  `kb query -n K`            -> the ranked list, no graph expansion  (recall@K)
  path B  `kb query -n K --expand`   -> ranked list + ONE hop               (recall@1hop)

Why this matters — an earlier evaluator scored neither. It seeded from its own private
copy of the tokenizer, then BFS-expanded to depth 2, which on the corpus this was
measured against reached over half the graph. Every query "passed" with recall 1.0 at a
tiny precision: a gate that cannot fail. Meanwhile the path consumers actually take
scored far lower. The eval was measuring the graph's density, not retrieval.

Two structural fixes keep that from coming back:
  1. Scoring is IMPORTED from knowsys.query, never reimplemented here. If the consumer's
     ranking changes, this number moves with it.
  2. Expansion is ONE hop, matching `--expand`, and the retrieved-set size is itself gated
     (SPREAD_MAX) so recall can no longer be bought by dragging in half the KB.

Gates (all must hold):
  - mean recall@K      >= MIN_MEAN_RECALL_AT_K
  - mean recall@1hop   >= MIN_MEAN_RECALL_1HOP
  - every query        >= MIN_PER_QUERY_RECALL_1HOP   (catches a single broken area)
  - mean 1-hop spread  <= SPREAD_MAX of the corpus    (anti-"retrieve everything")

Input:  <kb_root>/eval/questions.yaml + generated/{registry,graph,backlinks,entities,
        search-index}.json
Output: <kb_root>/eval/eval_results.json (KB_EVAL_OUT overrides the path)
Exit 0 iff every gate holds.
"""

import sys
import os
import json
import re
import yaml

from knowsys import query as qm
from knowsys.tokens import TOKENIZER_VERSION, index_version
from knowsys.discover import resolve_kb

TOP_K = 8                        # must match knowsys.query's default -n
MIN_MEAN_RECALL_AT_K = 0.30      # path A: ranked list alone
MIN_MEAN_RECALL_1HOP = 0.75      # path B: ranked list + 1 hop
MIN_PER_QUERY_RECALL_1HOP = 0.20 # no single question may collapse
SPREAD_MAX = 0.25                # mean 1-hop reach, as a fraction of the corpus


def kb_dirs():
    """KB root, eval dir, generated dir. KB_GEN_DIR overrides the last one — a caller
    that wants to point the eval at a deliberately degraded index (proving this gate can
    still fail at all) uses that."""
    kb_root = resolve_kb()
    gen = os.environ.get("KB_GEN_DIR") or os.path.join(kb_root, "generated")
    return kb_root, os.path.join(kb_root, "eval"), gen


def load_json(path):
    # N1 fix (same family as S5): a missing generated/ artifact (never built, or a
    # deliberately-degraded index pointed at by KB_GEN_DIR) must be a clean setup error,
    # not a bare traceback with an accidental rc from the interpreter. This is the single
    # load path every generated/*.json read in this module goes through (registry,
    # graph, backlinks, search-index) so fixing it here closes all of them at once,
    # rather than patching each call site the way questions.yaml was patched alone.
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        from knowsys.discover import CliError
        raise CliError(f"kb eval: missing generated artifact: {path} — run `kb build` first",
                        code=2)


def expand_expected(expected_list, valid_ids):
    """
    Resolve expected patterns against valid_ids. A '*' glob expands to matching ids.
    An expected id matching nothing is an authoring error and counts as a MISS (it lands
    in the denominator), so a typo'd expectation lowers the score instead of vanishing.
    """
    resolved, unresolved = set(), []
    for pat in expected_list:
        if "*" in pat:
            rx = re.compile("^" + re.escape(pat).replace(r"\*", "[a-z0-9_.-]*") + "$")
            hits = {i for i in valid_ids if rx.match(i)}
            if hits:
                resolved |= hits
            else:
                unresolved.append(pat)
        elif pat in valid_ids:
            resolved.add(pat)
        else:
            unresolved.append(pat)
    return resolved, unresolved


def one_hop(seeds, graph, backlinks):
    """Exactly what `kb query --expand` shows: seeds plus their immediate neighbours."""
    reached = set(seeds)
    for sid in seeds:
        for edge in graph.get(sid, []):
            if edge.get("to"):
                reached.add(edge["to"])
        for edge in backlinks.get(sid, []):
            if edge.get("from"):
                reached.add(edge["from"])
    return reached


def evaluate_query(q, index, idf, graph, backlinks, valid_ids, top_k=TOP_K,
                    min_per_query_recall_1hop=MIN_PER_QUERY_RECALL_1HOP, synonyms=None):
    # Same question -> tokens path as `kb query` (query-side synonyms included).
    tokens = qm.query_tokens(q.get("question", ""), synonyms)
    # Tags on the question describe the area, not the words a user types; they are NOT
    # fed into the query. Scoring them in would be the eval helping itself.
    ranked = qm.score(tokens, index, idf)[:top_k]
    seeds = {eid for _, eid, _ in ranked}
    hop1 = one_hop(seeds, graph, backlinks)

    expected, unresolved = expand_expected(q.get("expected_entities", []), valid_ids)
    denom = len(expected) + len(unresolved)
    hits_k = seeds & expected
    hits_1 = hop1 & expected

    recall_k = (len(hits_k) / denom) if denom else 0.0
    recall_1 = (len(hits_1) / denom) if denom else 0.0
    precision_1 = (len(hits_1) / len(hop1)) if hop1 else 0.0

    return {
        "id": q.get("id"),
        "question": q.get("question"),
        "expected_count": denom,
        "seed_count": len(seeds),
        "hop1_count": len(hop1),
        "recall_at_k": round(recall_k, 3),
        "recall_1hop": round(recall_1, 3),
        "precision_1hop": round(precision_1, 3),
        "missed_1hop": sorted(expected - hits_1),
        "unresolved_expected": unresolved,
        "passed": recall_1 >= min_per_query_recall_1hop,
        "tags": q.get("tags", []),
    }


def main(min_recall_at_k=None, min_recall_1hop=None, top_k=None):
    """
    B4 fix: `kb.yaml -> eval:` (recall_at_k / recall_1hop / k) used to only gate whether
    this ran at all; the actual thresholds stayed hardcoded, so a KB could declare any
    numbers and get the same pass/fail. The three module constants are still the
    defaults (used when a KB's `eval:` block, or a key within it, is absent) — only the
    per-query floor and the anti-"retrieve everything" spread cap stay fixed, since
    neither is in the kb.yaml `eval:` key set (config.EVAL_KEYS, SPEC §1.1).
    """
    min_recall_at_k = MIN_MEAN_RECALL_AT_K if min_recall_at_k is None else min_recall_at_k
    min_recall_1hop = MIN_MEAN_RECALL_1HOP if min_recall_1hop is None else min_recall_1hop
    top_k = TOP_K if top_k is None else top_k

    kb_root, eval_dir, gen_dir = kb_dirs()

    questions_path = os.path.join(eval_dir, "questions.yaml")
    if not os.path.isfile(questions_path):
        from knowsys.discover import CliError
        raise CliError(f"kb eval: no eval/questions.yaml under {kb_root}", code=2)
    with open(questions_path) as f:
        questions = (yaml.safe_load(f) or {}).get("queries", [])
    registry = load_json(os.path.join(gen_dir, "registry.json"))
    graph = load_json(os.path.join(gen_dir, "graph.json"))
    backlinks = load_json(os.path.join(gen_dir, "backlinks.json"))
    index = load_json(os.path.join(gen_dir, "search-index.json"))
    # A gate scored on an index the current tokenizer no longer matches measures the
    # mismatch, not retrieval — refuse rather than report a misleading number.
    if index_version(index) != TOKENIZER_VERSION:
        from knowsys.discover import CliError
        raise CliError(f"kb eval: search-index.json built with tokenizer v{index_version(index)}, "
                       f"current is v{TOKENIZER_VERSION} — run `kb build` first.", code=2)
    idf = qm.idf_table(index)

    valid_ids = set(registry)
    corpus_n = len(valid_ids)

    synonyms = qm.load_synonyms(kb_root)
    results = [evaluate_query(q, index, idf, graph, backlinks, valid_ids, top_k=top_k,
                              synonyms=synonyms)
               for q in questions]
    total = len(results) or 1

    mean_k = round(sum(r["recall_at_k"] for r in results) / total, 3)
    mean_1 = round(sum(r["recall_1hop"] for r in results) / total, 3)
    mean_p = round(sum(r["precision_1hop"] for r in results) / total, 3)
    mean_spread = round(sum(r["hop1_count"] for r in results) / total / (corpus_n or 1), 3)
    per_query_failures = [r["id"] for r in results if not r["passed"]]

    gates = {
        "mean_recall_at_k": {"value": mean_k, "min": min_recall_at_k,
                             "ok": mean_k >= min_recall_at_k},
        "mean_recall_1hop": {"value": mean_1, "min": min_recall_1hop,
                             "ok": mean_1 >= min_recall_1hop},
        "per_query_recall_1hop": {"failures": per_query_failures,
                                  "min": MIN_PER_QUERY_RECALL_1HOP,
                                  "ok": not per_query_failures},
        "spread_1hop": {"value": mean_spread, "max": SPREAD_MAX,
                        "ok": mean_spread <= SPREAD_MAX},
    }
    all_ok = all(g["ok"] for g in gates.values())

    output = {
        "summary": {
            "total": total,
            "corpus_size": corpus_n,
            "top_k": top_k,
            "mean_recall_at_k": mean_k,
            "mean_recall_1hop": mean_1,
            "mean_precision_1hop": mean_p,
            "mean_spread_1hop": mean_spread,
            "passed": all_ok,
            "method": "scored with knowsys.query's own scorer; path A = ranked top-%d, "
                      "path B = top-%d + 1 hop (matches --expand)" % (top_k, top_k),
        },
        "gates": gates,
        "results": results,
    }
    # KB_EVAL_OUT keeps a sabotage run from clobbering the real recorded results.
    out_path = os.environ.get("KB_EVAL_OUT") or os.path.join(eval_dir, "eval_results.json")
    with open(out_path, "w") as f:
        json.dump(output, f, indent=2)

    print(f"Retrieval eval over {total} queries (corpus {corpus_n} nodes, K={top_k})")
    for r in results:
        flag = "PASS" if r["passed"] else "FAIL"
        extra = f"  unresolved={r['unresolved_expected']}" if r["unresolved_expected"] else ""
        print(f"  [{flag}] {r['id']}: recall@{top_k} {r['recall_at_k']}, "
              f"recall@1hop {r['recall_1hop']} ({r['expected_count']} expected), "
              f"reach {r['hop1_count']}{extra}")
    print()
    for name, g in gates.items():
        mark = "ok  " if g["ok"] else "FAIL"
        if "value" in g:
            bound = f">= {g['min']}" if "min" in g else f"<= {g['max']}"
            print(f"  {mark} {name}: {g['value']} ({bound})")
        else:
            print(f"  {mark} {name}: {len(g['failures'])} below {g['min']} {g['failures']}")
    print(f"  mean precision@1hop: {mean_p} (reported, not gated)")

    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
