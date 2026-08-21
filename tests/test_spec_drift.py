"""
Spec-drift self-test (SPEC-multiuser.md §4.6, §6.1, §8.8, §9).

Answers the three §9 questions for this check, which had no test at all before:

  1. *Which test proves it still bites?*  `test_edit_is_a_finding` and, more sharply,
     `test_byte_moved_across_a_file_boundary_is_a_finding` — the latter is the regression
     test for a real defect: with contents concatenated unframed, `a.md="alpha"` +
     `sub/b.md="beta"` and `a.md="alph"` + `sub/b.md="abeta"` hash identically, so both
     files could be edited under a green check.
  2. *Where does it pass without verifying anything?*  Nowhere silently: absent
     `spec_baseline` prints its skip line, and a declared-but-unrunnable baseline (missing
     path, missing/short sha256, directory with no files) is exit 2, not a skip.
  3. *Where does it fail while nothing is wrong?*  A fresh `kb init` KB declares no
     baseline; `test_absent_baseline_keeps_kb_check_green` pins that it stays exit 0.

`_expected_digest` re-implements the hashing rule from the module docstring by hand instead
of calling `spec_drift.digest`. A test that computes its expectation with the code under
test cannot notice the rule changing.
"""
import hashlib
import os

import pytest

from knowsys import cli
from knowsys import spec_drift
from knowsys.discover import CliError

KB_YAML_HEAD = 'apiVersion: 1\nname: t-spec-drift\nknowsys: ">=0.1,<0.2"\n'


def _mkkb(tmp_path, baseline_block=""):
    kb = tmp_path / "kb"
    (kb / "entities").mkdir(parents=True)
    (kb / "docs").mkdir()
    (kb / "kb.yaml").write_text(KB_YAML_HEAD + baseline_block)
    return kb


def _mkspec(tmp_path, files=None):
    """Sibling of the KB, reached as `../spec` — the ordinary §1.1 layout."""
    files = {"a.md": "alpha", "sub/b.md": "beta"} if files is None else files
    d = tmp_path / "spec"
    for rel, content in files.items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    return d


def _expected_digest(files):
    """The rule as documented: sha256 over `<rel>\\0<size>\\0<bytes>`, files ordered by
    relative path. Written out longhand on purpose (see module docstring)."""
    h = hashlib.sha256()
    for rel in sorted(files):
        data = files[rel].encode()
        h.update(rel.encode() + b"\0" + str(len(data)).encode() + b"\0" + data)
    return h.hexdigest()


def _baseline_block(path, sha256):
    return f'spec_baseline:\n  path: {path}\n  sha256: "{sha256}"\n'


def _run(kb, monkeypatch):
    monkeypatch.setenv("KB_ROOT", str(kb))
    return spec_drift.main([])


# --- (a) absent: skipped, and says so -----------------------------------------------

def test_absent_baseline_is_skipped_out_loud(tmp_path, monkeypatch, capsys):
    kb = _mkkb(tmp_path)
    assert _run(kb, monkeypatch) == 0
    assert "skipped" in capsys.readouterr().out


def test_absent_baseline_keeps_kb_check_green(tmp_path, capsys):
    kb = _mkkb(tmp_path)
    rc = cli.main(["check", "--kb", str(kb)])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert spec_drift.SKIP_LINE in out


# --- (b) declared and matching: OK ---------------------------------------------------

def test_matching_baseline_is_ok(tmp_path, monkeypatch, capsys):
    files = {"a.md": "alpha", "sub/b.md": "beta"}
    _mkspec(tmp_path, files)
    kb = _mkkb(tmp_path, _baseline_block("../spec", _expected_digest(files)))
    assert _run(kb, monkeypatch) == 0
    assert "spec-drift: OK" in capsys.readouterr().out


def test_matching_baseline_keeps_kb_check_green(tmp_path, capsys):
    files = {"a.md": "alpha", "sub/b.md": "beta"}
    _mkspec(tmp_path, files)
    kb = _mkkb(tmp_path, _baseline_block("../spec", _expected_digest(files)))
    rc = cli.main(["check", "--kb", str(kb)])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "spec-drift: OK" in out


# --- (c) declared and drifted: a finding, and it must gate ---------------------------

def test_edit_is_a_finding(tmp_path, monkeypatch):
    files = {"a.md": "alpha", "sub/b.md": "beta"}
    spec = _mkspec(tmp_path, files)
    kb = _mkkb(tmp_path, _baseline_block("../spec", _expected_digest(files)))
    (spec / "a.md").write_text("alphb")
    assert _run(kb, monkeypatch) == 1


def test_byte_moved_across_a_file_boundary_is_a_finding(tmp_path, monkeypatch):
    """Both files change, the concatenation of their contents does not. Unframed hashing
    reports OK here — this is the row that proves the framing is load-bearing."""
    files = {"a.md": "alpha", "sub/b.md": "beta"}
    spec = _mkspec(tmp_path, files)
    kb = _mkkb(tmp_path, _baseline_block("../spec", _expected_digest(files)))
    (spec / "a.md").write_text("alph")
    (spec / "sub" / "b.md").write_text("abeta")
    assert _run(kb, monkeypatch) == 1


def test_rename_is_a_finding(tmp_path, monkeypatch):
    files = {"a.md": "alpha", "sub/b.md": "beta"}
    spec = _mkspec(tmp_path, files)
    kb = _mkkb(tmp_path, _baseline_block("../spec", _expected_digest(files)))
    (spec / "a.md").rename(spec / "renamed.md")
    assert _run(kb, monkeypatch) == 1


def test_drift_gates_kb_check(tmp_path, capsys):
    """SPEC §6.1: a corpus finding is exit 1. §6's "drift never gates" exempts *code* drift
    (§4.3), not the spec baseline. RED until the single caller in cli.py stops discarding
    this module's return code."""
    files = {"a.md": "alpha"}
    spec = _mkspec(tmp_path, files)
    kb = _mkkb(tmp_path, _baseline_block("../spec", _expected_digest(files)))
    (spec / "a.md").write_text("alphb")
    rc = cli.main(["check", "--kb", str(kb)])
    assert rc == 1, capsys.readouterr().out


# --- declared but unrunnable: exit 2, never a skip ------------------------------------

@pytest.mark.parametrize("block,because", [
    ('spec_baseline:\n  path: ../nope\n  sha256: "' + "0" * 64 + '"\n', "path does not exist"),
    ("spec_baseline:\n  path: ../spec\n", "no sha256 to compare against"),
    ('spec_baseline:\n  path: ../spec\n  sha256: "b0fa90d3"\n', "abbreviated sha256"),
    ('spec_baseline:\n  path: ../empty\n  sha256: "' + "0" * 64 + '"\n', "no files to hash"),
])
def test_declared_but_unrunnable_is_setup_error(tmp_path, monkeypatch, block, because):
    _mkspec(tmp_path)
    (tmp_path / "empty").mkdir()
    kb = _mkkb(tmp_path, block)
    with pytest.raises(CliError) as excinfo:
        _run(kb, monkeypatch)
    assert excinfo.value.code == 2, because


def test_unrunnable_baseline_makes_kb_check_exit_2(tmp_path, capsys):
    kb = _mkkb(tmp_path, 'spec_baseline:\n  path: ../nope\n  sha256: "' + "0" * 64 + '"\n')
    assert cli.main(["check", "--kb", str(kb)]) == 2, capsys.readouterr().out


# --- flags ----------------------------------------------------------------------------

def test_strict_flag_is_rejected(tmp_path, monkeypatch):
    """`--strict` is not a flag of this command (§6 names it for `kb doctor`/`kb drift`).
    Silently accepting it would let a CI believe it turned something on."""
    kb = _mkkb(tmp_path)
    monkeypatch.setenv("KB_ROOT", str(kb))
    assert spec_drift.main(["--strict"]) == 2
