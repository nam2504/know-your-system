"""
Pinned-rev mode for `kb drift` / `kb freeze` (kb.local.yaml `{path, rev}` or env
`KB_REPO_<SLUG>_REV`): code is read from the git blob at that rev, never from the
working tree — so a checkout sitting on an old feature branch can still be checked
against master.

  (a) a file that exists only at the rev (absent on disk) is fresh / stale, not orphaned
  (b) a file present on disk but deleted at the rev is orphaned
  (c) no rev configured -> working-tree behaviour, exactly as before
plus: config precedence (env beats kb.local.yaml), freeze records the rev's SHA as
`commit`, drift prints the baseline line, an unresolvable rev is exit 2.
"""
import json
import subprocess

import pytest
import yaml

from knowsys import drift
from knowsys import provenance as prov
from knowsys.config import Config, load_kb_local_yaml
from knowsys.discover import CliError

V1 = "class New {\n  void a() {}\n\n  void documented() {\n    work();\n  }\n}\n"
V2_STALE = "class New {\n  void a() {}\n\n  void documented() {\n    otherWork();\n  }\n}\n"
GONE = "class Gone {\n  void g() {}\n}\n"


def _git(repo, *args):
    out = subprocess.run(["git", "-C", str(repo), *args], check=True,
                         capture_output=True, text=True)
    return out.stdout.strip()


def _commit(repo, msg):
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def ws(tmp_path, monkeypatch):
    """Git repo with three commits and a working tree that disagrees with them:
      c1: src/New.java = V1, src/Gone.java
      c2: src/New.java = V2_STALE (documented lines rewritten)
      c3: src/Gone.java deleted
    Working tree: src/New.java removed from disk; src/Gone.java restored (untracked)."""
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    _git(repo, "init", "-q")
    (repo / "src" / "New.java").write_text(V1)
    (repo / "src" / "Gone.java").write_text(GONE)
    c1 = _commit(repo, "c1")
    (repo / "src" / "New.java").write_text(V2_STALE)
    c2 = _commit(repo, "c2")
    (repo / "src" / "Gone.java").unlink()
    c3 = _commit(repo, "c3")
    (repo / "src" / "New.java").unlink()          # only exists at the revs now
    (repo / "src" / "Gone.java").write_text(GONE)  # only exists on disk now

    kb = tmp_path / "kb"
    (kb / "generated").mkdir(parents=True)
    ents = {
        "service.new": {"id": "service.new", "type": "service", "title": "New",
                        "code": {"repository": "repository.repo", "file": "src/New.java",
                                 "line": 4, "endLine": 6}},
        "service.gone": {"id": "service.gone", "type": "service", "title": "Gone",
                         "code": {"repository": "repository.repo",
                                  "file": "src/Gone.java", "line": 2}},
    }
    (kb / "generated" / "entities.json").write_text(json.dumps(ents))
    (kb / "kb.yaml").write_text(yaml.safe_dump({
        "apiVersion": 1, "name": "t", "knowsys": ">=0.1,<0.2", "repos": {"repo": {}}}))
    (kb / "kb.local.yaml").write_text(yaml.safe_dump({"repos": {"repo": str(repo)}}))
    monkeypatch.setenv("KB_ROOT", str(kb))
    monkeypatch.delenv("KB_REPO_REPO", raising=False)
    monkeypatch.delenv("KB_REPO_REPO_REV", raising=False)
    return {"repo": repo, "kb": kb, "c1": c1, "c2": c2, "c3": c3}


def _freeze(ids, rev, monkeypatch):
    if rev:
        monkeypatch.setenv("KB_REPO_REPO_REV", rev)
    else:
        monkeypatch.delenv("KB_REPO_REPO_REV", raising=False)
    return prov.main([*ids, "--by", "t"])


def _scan(rev, monkeypatch, capsys):
    if rev:
        monkeypatch.setenv("KB_REPO_REPO_REV", rev)
    else:
        monkeypatch.delenv("KB_REPO_REPO_REV", raising=False)
    capsys.readouterr()
    rc = drift.main(["scan", "--json"])
    cap = capsys.readouterr()
    assert rc == 0, cap.err
    return {r["id"]: r["status"] for r in json.loads(cap.out)}, cap.err


def _row(kb, eid):
    with open(kb / "provenance" / "service.yaml") as f:
        return yaml.safe_load(f)[eid]


def test_a_file_only_at_rev_is_fresh_then_stale(ws, monkeypatch, capsys):
    # Freeze at c1: the file is not on disk, yet freeze reads the blob and records c1.
    assert _freeze(["service.new"], ws["c1"], monkeypatch) == 0
    row = _row(ws["kb"], "service.new")
    assert row["commit"] == ws["c1"]
    assert row["hash_kind"] == "git-blob"
    assert row["hash"] == _git(ws["repo"], "rev-parse", f"{ws['c1']}:src/New.java")
    assert row["anchor_line"] == 4

    st, _ = _scan(ws["c1"], monkeypatch, capsys)
    assert st["service.new"] == "fresh"
    st, _ = _scan(ws["c2"], monkeypatch, capsys)   # documented lines rewritten at c2
    assert st["service.new"] == "stale"


def test_b_file_on_disk_but_deleted_at_rev_is_orphaned(ws, monkeypatch, capsys):
    assert _freeze(["service.gone"], ws["c2"], monkeypatch) == 0
    st, _ = _scan(ws["c2"], monkeypatch, capsys)
    assert st["service.gone"] == "fresh"
    st, _ = _scan(ws["c3"], monkeypatch, capsys)   # deleted at c3, still on disk
    assert st["service.gone"] == "orphaned"
    # freeze at a rev where the file is gone writes no row
    capsys.readouterr()
    _freeze(["service.gone"], ws["c3"], monkeypatch)
    assert "ORPHANED service.gone" in capsys.readouterr().err


def test_c_no_rev_reads_working_tree_as_before(ws, monkeypatch, capsys):
    assert _freeze(["service.gone"], None, monkeypatch) == 0
    row = _row(ws["kb"], "service.gone")
    assert row["commit"] == ws["c3"]               # HEAD, as before
    st, err = _scan(None, monkeypatch, capsys)
    assert st["service.new"] == "orphaned"         # not on disk
    assert st["service.gone"] == "fresh"           # on disk
    assert "baseline:" not in err
    capsys.readouterr()
    assert drift.main(["scan"]) == 0
    assert "baseline:" not in capsys.readouterr().out


def test_baseline_line_and_bad_rev(ws, monkeypatch, capsys):
    monkeypatch.setenv("KB_REPO_REPO_REV", ws["c1"])
    capsys.readouterr()
    assert drift.main(["scan"]) == 0
    out = capsys.readouterr().out
    assert f"baseline:   repo@{ws['c1']} = {ws['c1']} (" in out
    monkeypatch.setenv("KB_REPO_REPO_REV", "no-such-rev")
    assert drift.main(["scan"]) == 2
    assert "cannot resolve rev 'no-such-rev'" in capsys.readouterr().err


def test_config_rev_mapping_and_env_precedence(tmp_path, monkeypatch):
    kb = tmp_path / "kb"
    kb.mkdir()
    (kb / "kb.local.yaml").write_text(yaml.safe_dump({"repos": {
        "a": {"path": "/x/a", "rev": "origin/master"}, "b": "/x/b", "c": {"path": "/x/c"}}}))
    local = load_kb_local_yaml(str(kb))
    cfg = Config(str(kb), {"repos": {"a": {}, "b": {}, "c": {}}}, local)
    monkeypatch.delenv("KB_REPO_A", raising=False)
    monkeypatch.delenv("KB_REPO_A_REV", raising=False)
    monkeypatch.delenv("KB_REPO_B_REV", raising=False)
    assert cfg.resolve_repo_path("a") == "/x/a"
    assert cfg.resolve_repo_rev("a") == "origin/master"
    assert cfg.resolve_repo_path("b") == "/x/b"
    assert cfg.resolve_repo_rev("b") is None
    assert cfg.resolve_repo_rev("c") is None
    assert cfg.unmapped_repos() == []
    monkeypatch.setenv("KB_REPO_A_REV", "abc123")
    assert cfg.resolve_repo_rev("a") == "abc123"
    monkeypatch.setenv("KB_REPO_B_REV", "def456")
    assert cfg.resolve_repo_rev("b") == "def456"

    (kb / "kb.local.yaml").write_text(yaml.safe_dump({"repos": {"a": {"path": "/x", "sha": 1}}}))
    with pytest.raises(CliError):
        load_kb_local_yaml(str(kb))


def test_baseline_age_warning(ws, monkeypatch, capsys):
    """A pinned rev older than KB_BASELINE_MAX_AGE_DAYS gets a stderr warning naming its
    age; a recent one does not. Output on stdout (and --json) is unchanged."""
    from datetime import datetime, timedelta, timezone
    monkeypatch.setenv("KB_REPO_REPO_REV", ws["c1"])
    cfg = drift.load_cfg(str(ws["kb"]))
    assert drift.baseline_age_warnings(cfg) == []
    later = datetime.now(timezone.utc) + timedelta(days=30)
    w = drift.baseline_age_warnings(cfg, now=later)
    assert len(w) == 1 and f"repo@{ws['c1']} is 30 days old" in w[0]
    monkeypatch.setenv("KB_BASELINE_MAX_AGE_DAYS", "40")
    assert drift.baseline_age_warnings(cfg, now=later) == []
    monkeypatch.setenv("KB_BASELINE_MAX_AGE_DAYS", "-1")
    capsys.readouterr()
    assert drift.main(["scan"]) == 0
    out, err = capsys.readouterr()
    assert "days old" in err and "days old" not in out


def test_no_age_warning_without_rev(ws, monkeypatch):
    monkeypatch.delenv("KB_REPO_REPO_REV", raising=False)
    monkeypatch.setenv("KB_BASELINE_MAX_AGE_DAYS", "-1")
    assert drift.baseline_age_warnings(drift.load_cfg(str(ws["kb"]))) == []


def test_query_drift_status_survives_unrelated_bad_rev(ws, tmp_path, monkeypatch, capsys):
    """kb query --drift: a second repo with an unresolvable rev must not wipe the real
    statuses of hits in the first repo; an old baseline still warns on stderr."""
    from knowsys import query
    other = tmp_path / "other"
    other.mkdir()
    _git(other, "init", "-q")
    (other / "x").write_text("x")
    _commit(other, "o1")
    kb = ws["kb"]
    (kb / "kb.yaml").write_text(yaml.safe_dump({
        "apiVersion": 1, "name": "t", "knowsys": ">=0.1,<0.2",
        "repos": {"repo": {}, "other": {}}}))
    (kb / "kb.local.yaml").write_text(yaml.safe_dump({"repos": {
        "repo": {"path": str(ws["repo"]), "rev": ws["c1"]},
        "other": {"path": str(other), "rev": "no-such-rev"}}}))
    monkeypatch.setenv("KB_BASELINE_MAX_AGE_DAYS", "-1")
    want = drift.status_for("service.new", drift.entity_code_refs(str(kb))["service.new"],
                            drift.load_cfg(str(kb)), prov.load_all(str(kb)).get("service.new"))
    capsys.readouterr()
    got = query.drift_status(["service.new"], str(kb))
    assert got == {"service.new": want["status"]}
    assert f"repo@{ws['c1']} is" in capsys.readouterr().err
