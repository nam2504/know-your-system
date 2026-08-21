"""
WP-8 — multi-KB discovery + `kb query` fan-out (SPEC-multiuser.md §2.3, §9 conformance
checklist rows for §2.1/§2.2/§2.3). Ships in `pytest`, needs no real corpus: every fixture
here is a synthetic KB built directly under `tmp_path` (kb.yaml + hand-written
generated/*.json — no `kb build` invocation needed for the discovery-only cases).

S1 review finding (WP-8 round 2): zero tests existed for this WP before this file.
"""
import json
import os

import pytest
import yaml

from knowsys.discover import CliError, resolve_kb_multi
from knowsys import query as query_mod


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _write_kb_yaml(kb_dir, name):
    kb_dir.mkdir(parents=True, exist_ok=True)
    (kb_dir / "kb.yaml").write_text(yaml.safe_dump({
        "apiVersion": 1, "name": name, "knowsys": ">=0.1,<0.2",
    }))


def _write_search_artifacts(kb_dir, eid, title, tokens):
    """Minimal hand-written generated/ pair: just enough for query.main() to run without
    a real `kb build` — search-index.json (score()'s input) + entities.json."""
    gen = kb_dir / "generated"
    gen.mkdir(parents=True, exist_ok=True)
    (gen / "search-index.json").write_text(json.dumps({
        "n": 1,
        "df": {t: 1 for t in tokens},
        "docs": {eid: {"type": "service", "title": title,
                       "strong": tokens, "weak": [], "tags": []}},
    }))
    (gen / "entities.json").write_text(json.dumps({
        eid: {"id": eid, "type": "service", "title": title},
    }))
    (gen / "graph.json").write_text("{}")
    (gen / "backlinks.json").write_text("{}")


def _make_min_kb(root, name, eid, title, tokens):
    kb_dir = root / name
    _write_kb_yaml(kb_dir, name)
    _write_search_artifacts(kb_dir, eid, title, tokens)
    return kb_dir


def _two_kb_workspace(tmp_path):
    """<tmp>/.kb-root listing kb-a, kb-b (multi-line, §2.3)."""
    a = _make_min_kb(tmp_path, "kb-a", "service.alpha", "Alpha service", ["alpha"])
    b = _make_min_kb(tmp_path, "kb-b", "service.beta", "Beta service", ["beta"])
    (tmp_path / ".kb-root").write_text("kb-a\nkb-b\n# a comment\n\n")
    return a, b


# ---------------------------------------------------------------------------
# §2.1 — $PWD inside a KB short-circuits discovery (no fan-out even in a workspace)
# ---------------------------------------------------------------------------

def test_start_inside_a_kb_never_fans_out(tmp_path):
    a, b = _two_kb_workspace(tmp_path)
    kbs = resolve_kb_multi(start=str(a))
    assert kbs == [str(a)]


# ---------------------------------------------------------------------------
# §2.2 — `--kb <name>` resolves via .kb-root discovery from a third directory
# ---------------------------------------------------------------------------

def test_kb_name_resolves_from_a_third_directory(tmp_path):
    a, b = _two_kb_workspace(tmp_path)
    third = tmp_path / "scratch"
    third.mkdir()
    kbs = resolve_kb_multi(kb_arg="kb-b", start=str(third))
    assert kbs == [str(b)]


def test_path_like_arg_without_kb_yaml_gives_the_right_error(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(CliError) as exc:
        resolve_kb_multi(kb_arg=str(empty), start=str(tmp_path))
    assert "contains no kb.yaml" in str(exc.value)
    assert "no KB named" not in str(exc.value)
    assert exc.value.code == 2


# ---------------------------------------------------------------------------
# §2.3 — dangling `.kb-root` entry is exit 2, never silently skipped
# ---------------------------------------------------------------------------

def test_dangling_kb_root_entry_is_exit_2_not_skipped(tmp_path):
    _make_min_kb(tmp_path, "kb-a", "service.alpha", "Alpha service", ["alpha"])
    (tmp_path / ".kb-root").write_text("kb-a\nghost-kb\n")
    with pytest.raises(CliError) as exc:
        resolve_kb_multi(start=str(tmp_path))
    assert "ghost-kb" in str(exc.value)
    assert exc.value.code == 2


# ---------------------------------------------------------------------------
# §2.3 — nested `.kb-root`: nearest wins, outer entries not merged
# ---------------------------------------------------------------------------

def test_nested_kb_root_nearest_wins(tmp_path):
    outer_a = _make_min_kb(tmp_path, "outer-a", "service.o", "Outer", ["outer"])
    inner = tmp_path / "inner"
    inner.mkdir()
    inner_a = _make_min_kb(inner, "inner-a", "service.i", "Inner", ["inner"])
    (tmp_path / ".kb-root").write_text("outer-a\n")
    (inner / ".kb-root").write_text("inner-a\n")

    kbs = resolve_kb_multi(start=str(inner))
    assert kbs == [str(inner_a)]  # the inner marker wins; outer-a is not reachable here


# ---------------------------------------------------------------------------
# §2.3 — fan-out `--json` is a flat array, every hit carries `kb`, single-KB too
# ---------------------------------------------------------------------------

def test_fan_out_json_is_flat_array_with_kb_on_every_hit(tmp_path, monkeypatch, capsys):
    a, b = _two_kb_workspace(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("KB_ROOT", raising=False)

    rc = query_mod.main(["--json", "-n", "20", "alpha beta"])
    assert rc == 0
    hits = json.loads(capsys.readouterr().out)
    assert isinstance(hits, list)
    assert {h["kb"] for h in hits} == {"kb-a", "kb-b"}
    assert all("kb" in h for h in hits)


def test_single_kb_json_still_carries_kb_field(tmp_path, monkeypatch, capsys):
    a = _make_min_kb(tmp_path, "solo-kb", "service.solo", "Solo service", ["solo"])
    monkeypatch.chdir(a)
    monkeypatch.delenv("KB_ROOT", raising=False)

    rc = query_mod.main(["--json", "-n", "5", "solo"])
    assert rc == 0
    hits = json.loads(capsys.readouterr().out)
    assert len(hits) == 1
    assert hits[0]["kb"] == "solo-kb"


def test_kb_name_flag_selects_exactly_one_kb(tmp_path, monkeypatch, capsys):
    a, b = _two_kb_workspace(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("KB_ROOT", raising=False)

    rc = query_mod.main(["--kb", "kb-b", "--json", "-n", "20", "alpha beta"])
    assert rc == 0
    hits = json.loads(capsys.readouterr().out)
    assert {h["kb"] for h in hits} == {"kb-b"}


# ---------------------------------------------------------------------------
# B1 regression guard — `--drift` must report a real status on a frozen ref, not
# `unknown` by fail-open. The one test that keeps B1 from coming back (review finding).
# ---------------------------------------------------------------------------

def test_drift_reports_fresh_not_unknown_on_a_frozen_ref(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo" / "src"
    repo.mkdir(parents=True)
    (repo / "thing.py").write_text("def hello():\n    return 'hi'\n")

    kb = tmp_path / "kb"
    kb.mkdir()
    (kb / "kb.yaml").write_text(yaml.safe_dump({
        "apiVersion": 1, "name": "drift-kb", "knowsys": ">=0.1,<0.2",
        "repos": {"api-repo": {}},
    }))
    (kb / "kb.local.yaml").write_text(yaml.safe_dump({
        "repos": {"api-repo": str(tmp_path / "repo")},
    }))
    code = {"repository": "repository.api-repo", "file": "src/thing.py", "line": 1}
    gen = kb / "generated"
    gen.mkdir()
    (gen / "entities.json").write_text(json.dumps({
        "service.thing": {"id": "service.thing", "type": "service", "title": "Thing",
                           "code": code},
    }))
    (gen / "search-index.json").write_text(json.dumps({
        "n": 1, "df": {"thing": 1},
        "docs": {"service.thing": {"type": "service", "title": "Thing",
                                    "strong": ["thing"], "weak": [], "tags": []}},
    }))
    (gen / "graph.json").write_text("{}")
    (gen / "backlinks.json").write_text("{}")

    # Freeze via the real module (SPEC §4.2/§4.4), not a hand-written row — this is the
    # path a human actually runs, and it is the one that must feed `--drift` correctly.
    from knowsys import provenance as prov_mod
    monkeypatch.setenv("KB_ROOT", str(kb))
    monkeypatch.delenv("KB_REPO_API_REPO", raising=False)
    assert prov_mod.main(["service.thing", "--by", "tester"]) == 0
    capsys.readouterr()  # discard `kb freeze`'s own stdout summary line

    monkeypatch.chdir(kb)
    rc = query_mod.main(["--json", "-n", "5", "--drift", "thing"])
    assert rc == 0
    hits = json.loads(capsys.readouterr().out)
    assert len(hits) == 1
    assert hits[0]["drift"] == "fresh", hits[0]  # B1: must not fail-open to "unknown"
