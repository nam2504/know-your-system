#!/usr/bin/env python3
"""
query.py — retrieve entities from the KB by a natural-language question.

This is the consumer entry point for an AI agent (or a human): turn a question into
a ranked list of entity ids, then optionally dump the full entity JSON and graph
neighbours so the answer can be grounded in source-cited facts.

Pipeline: tokenize question → score every entity by IDF-weighted token overlap, weighting
id/title/tag matches above description matches → rank → (optional) filter by type/tag →
(optional) graph-expand the top hits → (optional) annotate each hit with code-drift status.

Why IDF and not raw overlap: this corpus is heavily skewed — "segment" appears in 76% of
entities, "cdp" in 51%. Counting every matched token as 1 made those terms score like rare,
discriminative ones, so ties were broken by id length and alphabet. Weighting each token by
log((N-df+0.5)/(df+0.5)) makes a match on "roaring" worth far more than one on "segment".

Reads generated/{search-index,entities,graph,backlinks}.json (run ./run.sh first).

Usage:
  python3 tools/query.py "how does create message persist to hbase"
  python3 tools/query.py -n 5 --full "broadcast limiter congestion alert"
  python3 tools/query.py --expand "migrate dlq replay"
  python3 tools/query.py --type flow --type step "segment bitmap build"
  python3 tools/query.py --tag messaging "consumer topology"
  python3 tools/query.py --drift "adaptive limiter metrics"
  python3 tools/query.py --fields promql,unit "message latency metric"
  python3 tools/query.py --json "consumer topology"
"""
import sys, os, re, json, math, argparse

from knowsys.tokens import STOPWORDS, TOKENIZER_VERSION, fold, index_version, is_vietnamese, tokenize  # noqa: F401 (re-exported: eval uses qm.tokenize)

TYPES = {"architecture", "service", "flow", "step", "runbook", "metric", "alert",
         "dashboard", "topic", "table", "api", "storage", "external",
         "repository", "owner"}


# A hit on id/title/tags is stronger evidence than the same token inside a prose
# description, which is often incidental context rather than what the entity IS.
W_STRONG = 2.0
W_WEAK = 1.0
# Naming the type ("which *flow* builds the bitmap") is a real but weak signal: a
# multiplier, not an additive bonus, so it can't outrank a genuinely better text match.
TYPE_BOOST = 1.25
# Coverage: fraction of the question's tokens this entity matched. IDF alone lets one
# ultra-rare token outrank an entity that matched most of the question, so the two are
# multiplied. Length norm: a long `description` matches more tokens by accident, so
# damp by doc size — log, not linear, or short entities win everything.
LENGTH_NORM = 0.2

# Measured on eval/questions.yaml (27 queries) against the previous raw-overlap scorer:
#   recall@8    0.351 -> 0.367      recall@1hop  0.768 -> 0.826
# A coverage exponent of 1.25 scored marginally higher (@8 0.374) but that is tuning on
# 27 samples; the plain product is kept as the less overfit choice.
# Tokenizer v2 (knowsys.tokens: function-word stopwords + plural/-ed stemming), measured
# on the same KB's eval/questions.yaml (30 queries) against v1:
#   recall@8    0.362 -> 0.441      recall@1hop  0.746 -> 0.821
# Known regression accepted: q18 1hop 0.667 -> 0.556. Stopwords were chosen by word class,
# not per query, to keep this from being tuning on the eval set.


# Optional per-KB file of query-side synonyms (SYNONYMS_FILE at the KB root):
#   synonyms:
#     "phrase in the user's language": "words the KB is written in"
# Phrases match accent- and case-insensitively on word boundaries, longest first, in ONE
# pass (an expansion is never re-expanded), and REPLACE the phrase. Applied to the question
# only — the index is untouched, so editing the file needs no rebuild. The content is the
# KB's business (its domain vocabulary); this module only knows the format.
SYNONYMS_FILE = "query-synonyms.yaml"

# Low-confidence flag (text mode prints a LOW CONFIDENCE line; JSON adds `low_confidence`).
# Both measures are IDF-weighted fractions of the question's tokens, taken as the best over
# the returned hits; a question token the index has never seen weighs as much as the
# rarest indexed token (the KB knows nothing about it).
#   coverage        < MIN_COVERAGE         no hit matches even half of what was asked
#   strong coverage < MIN_STRONG_COVERAGE  no hit's id/title/tags name a third of it — the
#                                          words only occur in passing in descriptions
# Measured on a 44-question production KB eval: the 0.5 / 1/3 pair flags 5 of 44 eval
# questions (all long prose questions; recall_1hop still >= 0.45 on them) and flags an
# out-of-scope question whose key word only appears inside descriptions (strong 0.27).
MIN_COVERAGE = 0.5
MIN_STRONG_COVERAGE = 1 / 3


def _norm_phrase(text):
    return " ".join(re.split(r"[^a-z0-9]+", fold(str(text)).lower())).strip()


def load_synonyms(kb_root):
    """{folded phrase: expansion} from <kb_root>/query-synonyms.yaml; {} if absent.
    A malformed file is an error (exit 2), not a silently ignored one."""
    from knowsys.discover import CliError
    path = os.path.join(kb_root, SYNONYMS_FILE)
    if not os.path.isfile(path):
        return {}
    import yaml
    try:
        with open(path) as f:
            data = yaml.safe_load(f) or {}
    except yaml.YAMLError as e:
        raise CliError(f"{path}: invalid YAML: {e}", code=2)
    table = data.get("synonyms") if isinstance(data, dict) else None
    if not isinstance(table, dict):
        raise CliError(f"{path}: expected a top-level `synonyms:` mapping", code=2)
    out = {}
    for phrase, exp in table.items():
        if isinstance(exp, list):
            exp = " ".join(str(x) for x in exp)
        key = _norm_phrase(phrase)
        if not key or not isinstance(exp, (str, int, float)):
            raise CliError(f"{path}: bad synonym entry {phrase!r}: {exp!r}", code=2)
        out[key] = str(exp)
    return out


def apply_synonyms(text, synonyms):
    """Replace every synonym phrase in `text` (folded, lowercased) by its expansion."""
    if not synonyms:
        return text
    norm = _norm_phrase(text)
    alts = "|".join(re.escape(p) for p in sorted(synonyms, key=len, reverse=True))
    pat = re.compile(r"(?<![a-z0-9])(?:" + alts + r")(?![a-z0-9])")
    return pat.sub(lambda m: synonyms[m.group(0)], norm)


def query_tokens(text, synonyms=None):
    """The question's tokens as every query path (kb query, kb eval) must compute them."""
    return tokenize(apply_synonyms(text, synonyms or {}), vi=is_vietnamese(text))


def confidence(query_tokens_, hits, idf):
    """hits: [(matched_tokens, strong_tokens_of_that_doc)] for the returned hits.
    Returns {low, coverage, strong_coverage}; see MIN_COVERAGE / MIN_STRONG_COVERAGE."""
    unseen = max(idf.values()) if idf else 1.0
    w = {t: idf.get(t, unseen) for t in query_tokens_}
    total = sum(w.values()) or 1.0
    cov = max((sum(w[t] for t in m if t in w) / total for m, _ in hits), default=0.0)
    scov = max((sum(w[t] for t in m if t in w and t in st) / total for m, st in hits),
               default=0.0)
    return {"low": cov < MIN_COVERAGE or scov < MIN_STRONG_COVERAGE,
            "coverage": round(cov, 2), "strong_coverage": round(scov, 2)}


def gen_dir(kb_root):
    # SPEC §2.1: resolve_kb() is the single entry point; no module here may derive the KB
    # root from `__file__`. `kb_root` is supplied by the caller (§2.3 fan-out: one query
    # may touch several KB roots in a single run, so this can no longer resolve for itself).
    return os.environ.get("KB_GEN_DIR") or os.path.join(kb_root, "generated")


def load(name, kb_root):
    with open(os.path.join(gen_dir(kb_root), name)) as f:
        return json.load(f)


def kb_name(kb_root):
    """Best-effort label for the `kb:` field (SPEC §2.3) — never blocks a query result on
    config validity here; that is `kb validate`'s job. N2 fix: fall back to the directory
    basename, never the full local path — a consumer keying on `kb` must not receive this
    machine's filesystem layout, and a bare local path is exactly what WP-11's leak-check
    exists to keep out of anything the base ships."""
    try:
        from knowsys.config import load_config
        name = load_config(kb_root).name
        if name:
            return name
    except Exception:
        pass
    return os.path.basename(kb_root.rstrip(os.sep)) or kb_root


def union_idf(indexes):
    """IDF over the union corpus (S4 fix): §2.3 says fan-out ranks hits "across all KBs
    together", but per-KB BM25 tables are not comparable — a smaller KB's terms look
    artificially rarer than the same term in a bigger one, so its hits out-rank the
    bigger KB's genuinely better matches. Combine df/n across every KB first, then score
    every KB against that one shared table. Reduces to plain idf_table() for one KB."""
    n_total, df_total = 0, {}
    for index in indexes:
        n_total += index.get("n") or len(index["docs"])
        for t, d in (index.get("df") or {}).items():
            df_total[t] = df_total.get(t, 0) + d
    return {t: math.log(1.0 + (n_total - d + 0.5) / (d + 0.5)) for t, d in df_total.items()}


def idf_table(index):
    """BM25-style IDF per token. Always positive, so a match never hurts a doc."""
    n = index.get("n") or len(index["docs"])
    df = index.get("df") or {}
    return {t: math.log(1.0 + (n - d + 0.5) / (d + 0.5)) for t, d in df.items()}


def score(query_tokens, index, idf, types=None, tags=None):
    """Rank docs by IDF-weighted field overlap; optionally restrict to types/tags."""
    type_words = query_tokens & TYPES
    ranked = []
    for eid, d in index["docs"].items():
        if types and d.get("type") not in types:
            continue
        if tags and not (tags & {t.lower() for t in d.get("tags") or []}):
            continue
        # Older indexes only carry the flat `tokens` set; treat it all as strong.
        strong = set(d.get("strong") or d.get("tokens") or [])
        weak = set(d.get("weak") or [])
        hit_strong = query_tokens & strong
        hit_weak = query_tokens & weak
        if not hit_strong and not hit_weak:
            continue
        s = (W_STRONG * sum(idf.get(t, 1.0) for t in hit_strong)
             + W_WEAK * sum(idf.get(t, 1.0) for t in hit_weak))
        s *= len(hit_strong | hit_weak) / len(query_tokens)          # coverage
        s /= 1.0 + LENGTH_NORM * math.log(1 + len(strong) + len(weak))  # length norm
        if d.get("type") in type_words:
            s *= TYPE_BOOST
        ranked.append((round(s, 2), eid, sorted(hit_strong | hit_weak)))
    ranked.sort(key=lambda x: (-x[0], len(x[1]), x[1]))
    return ranked


def expand(seed_ids, graph, backlinks):
    """One-hop neighbours of the seeds, grouped as (id, rel, direction)."""
    rows = []
    for sid in seed_ids:
        for e in graph.get(sid, []):
            rows.append((e.get("to"), e.get("rel"), f"{sid} →"))
        for e in backlinks.get(sid, []):
            rows.append((e.get("from"), e.get("rel"), f"→ {sid}"))
    return rows


def drift_status(ids, kb_root):
    """Map id → code-drift status for one KB (SPEC §4.3), computed directly against
    `kb_root` — never through `ccd.kb_root()` / `$KB_ROOT`, so this is correct when a
    single `kb query` run fans out across more than one KB (§2.3).

    B1 fix: the previous body called `ccd.entity_code_files` / `ccd.workspace_root`,
    both removed by WP-6/§2.4, and `except Exception: return {}` swallowed the resulting
    AttributeError — every hit then silently read as `unknown` regardless of its real
    status (stale/orphaned/mismatched all showed as "not yet frozen"). Current API,
    matching `cli.py::cmd_doctor`'s own drift consumer: `entity_code_refs` +
    `load_cfg` + `provenance.load_all` feed `status_for`."""
    from knowsys.discover import CliError
    try:
        from knowsys import drift as ccd
        from knowsys import provenance as prov_mod
        code_refs = ccd.entity_code_refs(kb_root)
        cfg = ccd.load_cfg(kb_root)
        prov = prov_mod.load_all(kb_root)
        statuses = {i: ccd.status_for(i, code_refs.get(i), cfg, prov.get(i))["status"]
                    for i in ids}
        for line in ccd.baseline_age_warnings(cfg):
            print(line, file=sys.stderr)
        return statuses
    except (ImportError, CliError) as e:
        print(f"warning: drift status unavailable: {e}", file=sys.stderr)
        return {}


def project(entity, fields):
    """Keep only the requested fields (plus id/type/title, which anchor every answer)."""
    if not fields:
        return entity
    keep = set(fields) | {"id", "type", "title"}
    return {k: v for k, v in (entity or {}).items() if k in keep}


def main(argv):
    ap = argparse.ArgumentParser(description="Retrieve KB entities by question.")
    ap.add_argument("question", nargs="+")
    ap.add_argument("-n", "--top", type=int, default=8, help="max hits (default 8)")
    ap.add_argument("--full", action="store_true", help="dump full entity JSON per hit")
    ap.add_argument("--fields", help="comma-separated fields to keep with --full "
                                     "(e.g. promql,unit) — cuts payload size")
    ap.add_argument("--type", action="append", dest="types", metavar="TYPE",
                    help="restrict to an entity type (repeatable)")
    ap.add_argument("--tag", action="append", dest="tags", metavar="TAG",
                    help="restrict to entities carrying this tag (repeatable)")
    ap.add_argument("--expand", action="store_true", help="show 1-hop graph neighbours")
    ap.add_argument("--drift", action="store_true",
                    help="annotate each hit with code-drift status (fresh/stale/orphaned)")
    ap.add_argument("--kb", metavar="PATH|NAME",
                    help="select one KB by path or name (SPEC §2.2); default: discover, "
                         "fanning out across every KB in a .kb-root workspace (§2.3)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)

    # S5 fix: resolution *and* config validation now live here, not only in
    # cli.py::cmd_query — `python -m knowsys.query` was reachable without either, so a
    # broken `kb.yaml` there printed "no results" instead of exiting 2 (SPEC §6.1, §9
    # "exit 2 beats no findings"). One source for both entry points.
    from knowsys.discover import resolve_kb_multi, CliError
    from knowsys.config import load_config
    try:
        kb_roots = resolve_kb_multi(args.kb)
        synonyms = {}
        for kb_root in kb_roots:
            load_config(kb_root)
            synonyms.update(load_synonyms(kb_root))
    except CliError as e:
        print(f"kb query: error: {e}", file=sys.stderr)
        return e.code

    # S3 fix: KB_GEN_DIR (§2.4, a single stage-level override) points every KB at the
    # same generated/ dir under fan-out, silently relabelling one KB's hits with another
    # KB's name. §2.4 defines the override for one resolved KB; fan-out resolves several,
    # so the two are incompatible rather than "whichever wins" — refuse instead of guessing.
    if len(kb_roots) > 1 and os.environ.get("KB_GEN_DIR"):
        print("ERROR: $KB_GEN_DIR is set and more than one KB is reachable "
              f"({[kb_name(k) for k in kb_roots]}) — KB_GEN_DIR names one generated/ dir "
              "for one KB (§2.4); pass --kb to pick a single KB instead of fanning out.",
              file=sys.stderr)
        return 2

    q = " ".join(args.question)
    qtok = query_tokens(q, synonyms)

    bad_types = {t for t in (args.types or []) if t not in TYPES}
    if bad_types:
        print(f"ERROR: unknown --type {sorted(bad_types)}; valid: {sorted(TYPES)}",
              file=sys.stderr)
        return 2
    types = set(args.types) if args.types else None
    tags = {t.lower() for t in args.tags} if args.tags else None
    fields = [f.strip() for f in args.fields.split(",")] if args.fields else None

    # §2.3: fan-out ranks hits from every reachable KB together in one flat, re-sorted
    # list — never a map keyed by KB, and the `kb` field is present even when exactly one
    # KB was searched, so a consumer never has to branch on how many KBs were reachable.
    per_kb = []  # (kb_root, label, index, entities)
    for kb_root in kb_roots:
        try:
            index = load("search-index.json", kb_root)
            entities = load("entities.json", kb_root)
        except FileNotFoundError:
            print(f"ERROR: generated artifacts missing for {kb_name(kb_root)} "
                  f"({kb_root}) — run ./run.sh (or `kb build`) first.", file=sys.stderr)
            return 2
        if index_version(index) != TOKENIZER_VERSION:
            print(f"WARNING: {kb_name(kb_root)} search-index.json was built with tokenizer "
                  f"v{index_version(index)}, this query uses v{TOKENIZER_VERSION} — ranking "
                  "is degraded until you run `kb build`.", file=sys.stderr)
        per_kb.append((kb_root, kb_name(kb_root), index, entities))

    # S4 fix: score every KB against one IDF table built over the union corpus — see
    # union_idf() docstring for why per-KB tables are not comparable under fan-out.
    idf = union_idf([index for _, _, index, _ in per_kb])

    combined = []  # list of (score, eid, matched, kb_root, kb_label, index, entities)
    for kb_root, label, index, entities in per_kb:
        for s, eid, matched in score(qtok, index, idf, types, tags):
            combined.append((s, eid, matched, kb_root, label, index, entities))

    combined.sort(key=lambda x: (-x[0], len(x[2]), x[1]))
    combined = combined[: args.top]

    def _strong(index, eid):
        d = index["docs"][eid]
        return set(d.get("strong") or d.get("tokens") or [])

    conf = confidence(qtok, [(m, _strong(index, eid))
                             for _, eid, m, _, _, index, _ in combined], idf)

    graph_cache, backlinks_cache = {}, {}

    def _graph(kb_root):
        if kb_root not in graph_cache:
            graph_cache[kb_root] = load("graph.json", kb_root)
            backlinks_cache[kb_root] = load("backlinks.json", kb_root)
        return graph_cache[kb_root], backlinks_cache[kb_root]

    drift = {}
    if args.drift:
        by_kb = {}
        for s, eid, matched, kb_root, label, index, entities in combined:
            by_kb.setdefault(kb_root, []).append(eid)
        for kb_root, ids in by_kb.items():
            drift[kb_root] = drift_status(ids, kb_root)

    if args.json:
        hits = []
        for s, eid, matched, kb_root, label, index, entities in combined:
            hit = {"id": eid, "score": s, "matched": matched,
                   "type": index["docs"][eid]["type"],
                   "title": index["docs"][eid]["title"], "kb": label,
                   "low_confidence": conf["low"]}
            if args.drift:
                hit["drift"] = drift.get(kb_root, {}).get(eid, "unknown")
            if args.full:
                hit["entity"] = project(entities.get(eid), fields)
            if args.expand:
                g, b = _graph(kb_root)
                hit["neighbours"] = [{"id": i, "rel": r, "dir": d}
                                     for i, r, d in expand([eid], g, b)]
            hits.append(hit)
        print(json.dumps(hits, indent=2))
        return 0

    if not combined:
        scope = ""
        if types or tags:
            scope = f"  (filters: type={sorted(types or [])} tag={sorted(tags or [])})"
        print(f'No entities matched: "{q}"  (tokens: {sorted(qtok)}){scope}')
        return 0

    print(f'Query: "{q}"   tokens={sorted(qtok)}   kbs={[kb_name(k) for k in kb_roots]}')
    if conf["low"]:
        print(f"LOW CONFIDENCE: best hit covers {conf['coverage']:.0%} of the question "
              f"(id/title/tags: {conf['strong_coverage']:.0%}; need {MIN_COVERAGE:.0%} / "
              f"{MIN_STRONG_COVERAGE:.0%}) — the KB may not document this; verify in code.")
    print()
    for s, eid, matched, kb_root, label, index, entities in combined:
        d = index["docs"][eid]
        kb_drift = drift.get(kb_root, {})
        flag = f"  [drift: {kb_drift[eid]}]" if eid in kb_drift else ""
        print(f"  [{s:>6}] {eid}  ({d['type']})  kb:{label}{flag}")
        print(f"       {d['title']}")
        print(f"       matched: {', '.join(matched)}")
        ent = entities.get(eid, {})
        code = ent.get("code")
        if code:
            loc = f"{code.get('file')}:{code.get('line')}" if code.get("line") else code.get("file")
            print(f"       code: {loc}")
        if args.expand:
            g, b = _graph(kb_root)
            for i, r, direction in expand([eid], g, b):
                print(f"         · {direction} [{r}] {i}")
        if args.full:
            print("       ---")
            for line in json.dumps(project(ent, fields), indent=2, sort_keys=True).splitlines():
                print(f"       {line}")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
