#!/usr/bin/env python3
"""
knowsys.discover — resolve_kb(), the single entry point every `kb` command uses to find
the KB root (SPEC-multiuser.md §2). No other module in this package may derive the KB
root from `__file__`; once the base is installed into site-packages, `__file__` says
where the *package* is, not where the corpus is.
"""
import os

import yaml


class CliError(Exception):
    """Raised for any exit-2 condition: setup/config/usage error (SPEC §6.1)."""

    def __init__(self, message, code=2):
        super().__init__(message)
        self.code = code


def _has_kb_yaml(d):
    return os.path.isdir(d) and os.path.isfile(os.path.join(d, "kb.yaml"))


def _walk_up(start):
    """Yield directories from `start` up to the filesystem root, stopping (inclusive)
    at a `.git` directory that itself carries no marker — SPEC §2.1: 'the error names
    the boundary that stopped it'."""
    cur = os.path.abspath(start)
    seen = set()
    while cur not in seen:
        seen.add(cur)
        yield cur
        if os.path.isdir(os.path.join(cur, ".git")):
            return
        parent = os.path.dirname(cur)
        if parent == cur:
            return
        cur = parent


def find_kb_yaml_upwards(start):
    for d in _walk_up(start):
        if _has_kb_yaml(d):
            return d
    return None


def find_kb_root_marker_upwards(start):
    for d in _walk_up(start):
        marker = os.path.join(d, ".kb-root")
        if os.path.isfile(marker):
            return marker
    return None


def load_kb_name(kb_dir):
    """Cheap `name:` read, used only to detect collisions / match `--kb <name>`. Full
    validation happens in knowsys.config.load_config()."""
    with open(os.path.join(kb_dir, "kb.yaml")) as f:
        data = yaml.safe_load(f) or {}
    return data.get("name")


def _read_kb_root_entries(marker_path):
    entries = []
    with open(marker_path) as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if line:
                entries.append(line)
    return entries


def discover_all_kbs(start):
    """`.kb-root` discovery from `start` upward (SPEC §2.1 step 4, §2.3). [] if no marker
    is reachable. Raises CliError on a dangling entry or a name collision."""
    marker = find_kb_root_marker_upwards(start)
    if marker is None:
        return []
    base = os.path.dirname(marker)
    seen_real = set()
    kbs = []
    for entry in _read_kb_root_entries(marker):
        p = entry if os.path.isabs(entry) else os.path.join(base, entry)
        if not _has_kb_yaml(p):
            raise CliError(f".kb-root ({marker}): entry '{entry}' has no kb.yaml", code=2)
        real = os.path.realpath(p)
        if real in seen_real:
            continue  # de-duplicate by resolved realpath — not an error (§2.3)
        seen_real.add(real)
        kbs.append(os.path.abspath(p))

    names = {}
    for kb in kbs:
        name = load_kb_name(kb)
        if name in names:
            raise CliError(
                f".kb-root ({marker}): two reachable KBs share name '{name}' "
                f"({names[name]} and {kb})",
                code=2,
            )
        names[name] = kb
    return kbs


def _resolve_kb_flag(kb_arg, start):
    """SPEC §2.2 — `--kb` takes a path *or* a name, resolved in that order."""
    if os.path.isdir(kb_arg) and _has_kb_yaml(kb_arg):
        return os.path.abspath(kb_arg)

    looks_like_path = ("/" in kb_arg) or os.path.isdir(kb_arg)
    if looks_like_path:
        raise CliError(f"{kb_arg} exists but contains no kb.yaml", code=2)

    kbs = discover_all_kbs(start)
    for kb in kbs:
        if load_kb_name(kb) == kb_arg:
            return kb
    names = sorted(n for n in (load_kb_name(k) for k in kbs) if n)
    raise CliError(f"no KB named '{kb_arg}' found; available: {names}", code=2)


def resolve_kb_multi(kb_arg=None, start=None):
    """
    Like `resolve_kb()`, but for read-only commands that may fan out across every KB
    reachable from a `.kb-root` workspace (SPEC §2.3): "Read-only commands that can fan
    out (`kb query`) run across all of them." Always returns a non-empty list of KB
    roots; raises CliError(2) when none is reachable.

    §2.1 step 3 still short-circuits step 4 here: running from *inside* a KB (a `kb.yaml`
    found walking up) always means that KB alone, even inside a multi-KB workspace — no
    fan-out in that case. `--kb` and `$KB_ROOT` are likewise always exactly one KB.
    """
    start = os.path.abspath(start or os.getcwd())

    if kb_arg:
        return [_resolve_kb_flag(kb_arg, start)]

    env_root = os.environ.get("KB_ROOT")
    if env_root:
        if not _has_kb_yaml(env_root):
            raise CliError(f"KB_ROOT={env_root} exists but contains no kb.yaml", code=2)
        return [os.path.abspath(env_root)]

    found = find_kb_yaml_upwards(start)
    if found:
        return [found]

    kbs = discover_all_kbs(start)
    if kbs:
        return kbs

    raise CliError(
        "no KB found: tried --kb (not given), $KB_ROOT (not set), "
        f"kb.yaml walking up from {start}, and .kb-root walking up from {start}",
        code=2,
    )


def resolve_kb(kb_arg=None, start=None):
    """
    The single entry point every command uses to find the KB root (SPEC §2.1).
    Order, first hit wins: --kb, $KB_ROOT, walk-up kb.yaml, walk-up .kb-root, fail.
    Returns an absolute path to a directory containing `kb.yaml`. Ambiguous — more than
    one KB reachable via `.kb-root` and none named — is exit 2 here; `resolve_kb_multi()`
    is the fan-out-aware counterpart `kb query` uses instead.
    """
    start = os.path.abspath(start or os.getcwd())
    kbs = resolve_kb_multi(kb_arg, start)
    if len(kbs) > 1:
        names = sorted(n for n in (load_kb_name(k) for k in kbs) if n)
        raise CliError(
            f"multiple KBs reachable from {start}; pass --kb <name>: {names}", code=2
        )
    return kbs[0]
