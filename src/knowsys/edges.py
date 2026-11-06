"""
kb edges — lint topic consumes/emits edges against the code (advisory, never gates).

For every entity that declares a `topicName`, search the mapped code repos for that literal
(plus any extra strings declared for the topic in the optional `<kb>/edges-lint.yaml`) and
attribute each matching file to a service by its "service root" — the directory a
service's code lives under. Then compare with the KB graph:

  MISSING  code under a service's root references the topic, but neither the service nor
           any entity whose code lies under that root has a consumes/emits edge to it.
  STALE    the KB has the edge, but nothing under the service's root references the topic
           (only reported for topics that are searchable, i.e. at least one hit was
           attributed to some service — otherwise every edge of a topic whose name lives
           outside the searched code would read as stale).

Service root (default): the part of the service's `code.file` before the first `/src/`,
else its directory. Overridable per repo (`root_depth`) or per service (`roots`).
Code is read at the repo's pinned rev when one is configured (`git grep <rev>`), else from
the working tree. Nothing here is specific to any one codebase: whatever is, belongs in
the KB's edges-lint.yaml.

edges-lint.yaml (all keys optional):

  topics:
    topic.<id>:
      patterns: [SomeAnnotation]   # extra fixed strings meaning "this topic"
      literal: true                # also search topicName itself (default true)
      ignore: false                # skip this topic entirely
  services:
    service.<id>:
      roots: [path/prefix]         # extra roots (repo-relative) for this service
      ignore: false
  repos:
    <slug>:
      root_depth: 2                # root = first N path components of code.file
      search_paths: [deploy/]      # extra pathspecs to search beyond service roots
      path_map:                    # rewrite a hit path before attributing it
        - from: '^deploy/([^/]+)/' # python regex, matched against the repo path
          to: 'svc/\\1/'           # re.sub replacement; findings backed only by
                                   # mapped paths print as `MISSING?` (weaker signal)
  exclude_paths: ['*/src/test/*']  # fnmatch globs (case-insensitive); hits there are ignored
  derive_constants: true           # 2nd pass: a topic name assigned to an UPPER_CASE
                                   # constant in shared code (`NAME("t")`, `NAME = "t"`)
                                   # also counts when a service references NAME
"""
import fnmatch
import json
import os
import re
import subprocess
import sys
import time

import yaml

from knowsys import config as config_mod

LINT_FILE = "edges-lint.yaml"
DEFAULT_EXCLUDE = ["*/src/test/*", "*/test/*", "*/tests/*", "*.md"]
_WORD = re.compile(r"[A-Za-z0-9_-]")


class EdgesError(Exception):
    pass


# ---------------------------------------------------------------------------
# inputs
# ---------------------------------------------------------------------------

def load_lint_config(kb_root):
    path = os.path.join(kb_root, LINT_FILE)
    if not os.path.isfile(path):
        return {}
    with open(path) as f:
        try:
            data = yaml.safe_load(f) or {}
        except yaml.YAMLError as e:
            raise EdgesError(f"{path}: invalid YAML — {e}")
    if not isinstance(data, dict):
        raise EdgesError(f"{path}: top level must be a mapping")
    unknown = set(data) - {"topics", "services", "repos", "exclude_paths", "derive_constants"}
    if unknown:
        raise EdgesError(f"{path}: unknown keys {sorted(unknown)}")
    repos = data.get("repos") or {}
    if not isinstance(repos, dict):
        raise EdgesError(f"{path}: repos must be a mapping of repo slug -> settings")
    for slug, rc in repos.items():
        _compile_path_map(rc, f"{path}: repos.{slug}.path_map")
    return data


def _compile_path_map(rc, where):
    """[(compiled from, to)] for a repo's `path_map`; EdgesError naming `where` on a
    malformed entry (not a list of {from, to}, missing key, bad regex)."""
    if rc is not None and not isinstance(rc, dict):
        raise EdgesError(f"{where}: repo entry must be a mapping")
    pm = (rc or {}).get("path_map")
    if pm is None:
        return []
    if not isinstance(pm, list):
        raise EdgesError(f"{where}: must be a list of {{from, to}} entries")
    out = []
    for i, m in enumerate(pm):
        if not isinstance(m, dict) or not isinstance(m.get("from"), str) or not isinstance(m.get("to"), str):
            raise EdgesError(f"{where}[{i}]: needs string keys 'from' and 'to'")
        try:
            out.append((re.compile(m["from"]), m["to"]))
        except re.error as ex:
            raise EdgesError(f"{where}[{i}].from: invalid regex {m['from']!r} — {ex}")
    return out


def load_entities(kb_root):
    path = os.path.join(kb_root, "generated", "entities.json")
    if not os.path.isfile(path):
        raise EdgesError(f"{path} not found — run `kb build` first")
    with open(path) as f:
        data = json.load(f)
    return list(data.values()) if isinstance(data, dict) else list(data)


repo_rev = config_mod.repo_rev


def _slug(entity):
    repo = (entity.get("code") or {}).get("repository") or ""
    return repo.split(".", 1)[1] if repo.startswith("repository.") else None


def _norm_root(p):
    p = p.strip()
    if p.startswith("./"):
        p = p[2:]
    return p.rstrip("/") + "/"


def derive_root(file_path, depth=None):
    if depth:
        parts = file_path.split("/")
        return "/".join(parts[:depth]) + "/" if len(parts) > depth else os.path.dirname(file_path) + "/"
    i = file_path.find("/src/")
    if i > 0:
        return file_path[:i] + "/"
    d = os.path.dirname(file_path)
    return d + "/" if d else ""


# ---------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------

def _bounded(line, needle):
    """True if `needle` occurs in `line` not glued to a longer identifier/topic name."""
    dotted = "." in needle
    start = 0
    while True:
        i = line.find(needle, start)
        if i < 0:
            return False
        j = i + len(needle)
        before = line[i - 1] if i > 0 else ""
        after = line[j] if j < len(line) else ""
        ok = not (before and _WORD.match(before)) and not (after and _WORD.match(after))
        if ok and dotted:
            # `a.b` inside `x.a.b` or `a.b.c` is a different topic name
            if before == "." and i > 1 and _WORD.match(line[i - 2]):
                ok = False
            if after == "." and j + 1 < len(line) and _WORD.match(line[j + 1]):
                ok = False
        if ok:
            return True
        start = i + 1


def _in_git_worktree(path):
    """True when `path` is inside a git work tree (a repo root, a subdirectory of one,
    or a linked worktree). Only outside one is `--no-index` needed, and inside one it
    would wrongly search untracked/ignored files."""
    p = subprocess.run(["git", "-C", path, "rev-parse", "--is-inside-work-tree"],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    return p.returncode == 0 and p.stdout.strip() == "true"


def git_grep(path, rev, needles, pathspecs):
    """Yield (repo_path, lineno, line) for lines containing any needle."""
    if not needles or not pathspecs:
        return
    cmd = ["git", "-C", path, "grep", "-z", "-n", "-I", "-F"]
    if rev is None and not _in_git_worktree(path):
        cmd.append("--no-index")
    for n in sorted(needles):
        cmd += ["-e", n]
    if rev:
        cmd.append(rev)
    cmd.append("--")
    cmd += sorted(pathspecs)
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode not in (0, 1):
        raise EdgesError(f"git grep failed in {path}: {proc.stderr.decode(errors='replace').strip()}")
    prefix = (rev + ":") if rev else ""
    for raw in proc.stdout.split(b"\n"):
        if not raw:
            continue
        parts = raw.split(b"\0", 2)
        if len(parts) != 3:
            continue
        fpath = parts[0].decode(errors="replace")
        if prefix and fpath.startswith(prefix):
            fpath = fpath[len(prefix):]
        try:
            lineno = int(parts[1])
        except ValueError:
            continue
        yield fpath, lineno, parts[2].decode(errors="replace")


def _const_names(line, needle):
    q = re.escape(needle)
    pats = [
        r"\b([A-Z][A-Z0-9_]{3,})\s*\(\s*[\"']" + q + r"[\"']",                 # ENUM("topic")
        r"\b([A-Z][A-Z0-9_]{3,})\s*(?::\s*[\w.<>]+\s*)?=\s*[\"']" + q + r"[\"']",  # NAME = "topic"
    ]
    out = set()
    for p in pats:
        out.update(re.findall(p, line))
    return out


# ---------------------------------------------------------------------------
# core
# ---------------------------------------------------------------------------

def analyse(kb_root, cfg, entities=None, lint=None):
    lint = load_lint_config(kb_root) if lint is None else lint
    entities = load_entities(kb_root) if entities is None else entities
    t_cfg = lint.get("topics") or {}
    s_cfg = lint.get("services") or {}
    r_cfg = lint.get("repos") or {}
    excludes = lint.get("exclude_paths", DEFAULT_EXCLUDE) or []

    # topics -> search strings
    topics = {}
    for e in entities:
        if not e.get("topicName"):
            continue
        tc = t_cfg.get(e["id"]) or {}
        if tc.get("ignore"):
            continue
        needles = set(tc.get("patterns") or [])
        if tc.get("literal", True):
            needles.add(e["topicName"])
        if needles:
            topics[e["id"]] = needles

    # services -> roots, per repo
    roots = {}  # (slug, root) -> set(service ids)
    svc_roots = {}  # service id -> (slug, [roots])
    for e in entities:
        if e.get("type") != "service":
            continue
        sc = s_cfg.get(e["id"]) or {}
        if sc.get("ignore"):
            continue
        slug = _slug(e)
        if not slug:
            continue
        rs = set(_norm_root(r) for r in (sc.get("roots") or []))
        f = (e.get("code") or {}).get("file")
        if f:
            rs.add(derive_root(f, (r_cfg.get(slug) or {}).get("root_depth")))
        rs.discard("")
        if not rs:
            continue
        svc_roots[e["id"]] = (slug, sorted(rs))
        for r in rs:
            roots.setdefault((slug, r), set()).add(e["id"])

    def owners(slug, fpath):
        """Services whose root is the longest prefix of fpath."""
        best, who = -1, set()
        for (s, r), ids in roots.items():
            if s == slug and fpath.startswith(r) and len(r) >= best:
                if len(r) > best:
                    best, who = len(r), set()
                who |= ids
        return who

    # KB edges, attributed to services (directly, or via an entity under their root)
    kb_edges = set()  # (service, topic)
    for e in entities:
        refs = [t for t in (e.get("consumes") or []) + (e.get("emits") or []) if t in topics]
        if not refs:
            continue
        holders = set()
        if e.get("type") == "service" and e["id"] in svc_roots:
            holders.add(e["id"])
        f, slug = (e.get("code") or {}).get("file"), _slug(e)
        if f and slug:
            holders |= owners(slug, f)
        for s in holders:
            for t in refs:
                kb_edges.add((s, t))

    # search each mapped repo once
    needle_topics = {}
    for t, ns in topics.items():
        for n in ns:
            needle_topics.setdefault(n, set()).add(t)
    hits = {}  # (service, topic) -> [(path, lineno)]
    repos_info, unmapped, unattributed = [], [], 0
    derive = lint.get("derive_constants", True)
    for slug in sorted({s for s, _ in svc_roots.values()}):
        path = cfg.resolve_repo_path(slug)
        if not path:
            unmapped.append(slug)
            continue
        rev = repo_rev(cfg, slug)
        rc = r_cfg.get(slug) or {}
        maps = _compile_path_map(rc, f"{LINT_FILE}: repos.{slug}.path_map")
        svc_specs = {r for (s, r) in roots if s == slug}
        repos_info.append(f"{slug}@{rev}" if rev else f"{slug} (working tree)")

        def scan(needles, specs):
            """Attribute hits to services; return unattributed (path, line, needle) hits."""
            loose = []
            for fpath, lineno, line in git_grep(path, rev, set(needles), specs):
                low = fpath.lower()
                if any(fnmatch.fnmatch(low, g.lower()) for g in excludes):
                    continue
                found = [n for n in needles if n in line and _bounded(line, n)]
                if not found:
                    continue
                mapped = fpath
                for rx, to in maps:
                    mapped = rx.sub(to, mapped, count=1)
                who = owners(slug, mapped)
                if not who:
                    loose.extend((fpath, line, n) for n in found)
                    continue
                for n in found:
                    for t in needles[n]:
                        for s in who:
                            hits.setdefault((s, t), []).append((fpath, lineno, mapped != fpath))
            return loose

        loose = scan(needle_topics, svc_specs | set(rc.get("search_paths") or []))
        unattributed += len(loose)
        if derive and loose:
            # second pass: a topic name defined once as a named constant in shared code
            # (`NAME("topic")`, `NAME = "topic"`) is referenced by services via NAME.
            consts = {}
            for _, line, n in loose:
                for ident in _const_names(line, n):
                    consts.setdefault(ident, set()).update(needle_topics[n])
            consts = {k: v for k, v in consts.items() if k not in needle_topics}
            if consts:
                scan(consts, svc_specs)

    searched_slugs = {r.split("@")[0].split(" ")[0] for r in repos_info}
    searchable = {t for (_, t) in hits}
    missing = sorted(k for k in hits if k not in kb_edges)
    stale = sorted((s, t) for (s, t) in kb_edges
                   if t in searchable and svc_roots[s][0] in searched_slugs and (s, t) not in hits)
    return {
        "repos": repos_info,
        "unmapped_repos": unmapped,
        "topics": len(topics),
        "searchable_topics": len(searchable),
        "unsearchable_topics": sorted(set(topics) - searchable),
        "unattributed_hits": unattributed,
        "missing": [{"service": s, "topic": t,
                     "evidence": [f"{p}:{n}" for w, p, n in sorted({(w, p, n) for p, n, w in hits[(s, t)]})],
                     # every hit came through a path_map (e.g. deploy config), none from the
                     # service's own tree: config can list a topic the code never reads
                     "mapped_only": all(w for _, _, w in hits[(s, t)])}
                    for s, t in missing],
        "stale": [{"service": s, "topic": t, "roots": svc_roots[s][1]} for s, t in stale],
    }


def summary_line(rep):
    weak = sum(1 for m in rep["missing"] if m["mapped_only"])
    return (f"edges: {len(rep['missing'])} missing ({weak} config-only), {len(rep['stale'])} stale "
            f"({rep['searchable_topics']}/{rep['topics']} topics searchable; "
            f"{', '.join(rep['repos']) or 'no mapped repo'})")


def print_report(rep, out=sys.stdout):
    for m in rep["missing"]:
        ev = m["evidence"]
        more = f" (+{len(ev) - 1} more)" if len(ev) > 1 else ""
        tag = "MISSING? " if m["mapped_only"] else "MISSING  "
        print(f"{tag}{m['topic']}  {m['service']}  {ev[0]}{more}", file=out)
    for s in rep["stale"]:
        print(f"STALE    {s['topic']}  {s['service']}  no reference under {', '.join(s['roots'])}", file=out)
    if rep["unsearchable_topics"]:
        print(f"unsearchable (no hit under any service root; add patterns in {LINT_FILE}): "
              f"{', '.join(rep['unsearchable_topics'])}", file=out)
    if rep["unmapped_repos"]:
        print(f"skipped repos (not mapped): {', '.join(rep['unmapped_repos'])}", file=out)
    print(summary_line(rep), file=out)


def main(argv=None, kb_root=None, cfg=None):
    """`kb edges [--json] [--summary]`. Exit 1 when there are findings (advisory)."""
    argv = list(argv or [])
    if kb_root is None:
        from knowsys.discover import resolve_kb
        kb_root = resolve_kb()
    cfg = cfg or config_mod.load_config(kb_root)
    t0 = time.monotonic()
    try:
        rep = analyse(kb_root, cfg)
    except EdgesError as e:
        print(f"kb edges: {e}", file=sys.stderr)
        return 2
    rep["seconds"] = round(time.monotonic() - t0, 1)
    if "--json" in argv:
        print(json.dumps(rep, indent=2))
    elif "--summary" in argv:
        print(summary_line(rep))
    else:
        print_report(rep)
    return 1 if (rep["missing"] or rep["stale"]) else 0
