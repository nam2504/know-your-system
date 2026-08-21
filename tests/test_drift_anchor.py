"""
Drift anchor-logic self-test (base-owned, ships in `pytest`, needs no corpus).

Port of the old tools/test_code_drift.py onto knowsys.provenance / knowsys.drift and
pytest, no other change. Proves the anchor-based drift detector distinguishes the three
cases that matter, against a synthetic workspace built inline (no dependency on a real
workspace checkout):

  fresh  — file edited far from the documented lines            -> must stay fresh
  moved  — lines inserted ABOVE, documented code shifted down   -> must report moved + new line
  stale  — the documented lines themselves rewritten            -> must go stale
  fresh  — reindentation of the documented lines                -> must stay fresh (normalized)

Whole-file hashing alone is too blunt here — one source file can be cited by dozens of
entities, so any edit to it would mark all of them stale. The anchor logic narrows that
to the documented lines; this test is what proves that narrowing actually works.
"""
import json
import os

import pytest

from knowsys import provenance as cap
from knowsys import drift as ccd

SOURCE = """\
package demo;

class Demo {
  void before() { }

  void documented() {
    doTheThing();
  }

  void after() { }
}
"""
DOC_LINE = 6  # 1-indexed line of `void documented() {`
DOC_END = 8  # through the closing brace


def _build(tmp_path):
    """Create <tmp>/ws/repo/src/Demo.java (the checkout root is ws/repo) plus a KB whose
    entity cites it with a repo-relative `code.file` (WP-6: no more workspace-relative
    resolution)."""
    ws = tmp_path / "ws"
    root = ws / "repo"
    src_dir = root / "src"
    src_dir.mkdir(parents=True)
    src = src_dir / "Demo.java"
    src.write_text(SOURCE)

    kb = tmp_path / "kb"
    (kb / "generated").mkdir(parents=True)
    code = {"repository": "repository.repo", "file": "src/Demo.java",
            "line": DOC_LINE, "endLine": DOC_END}
    (kb / "generated" / "entities.json").write_text(json.dumps(
        {"service.demo": {"id": "service.demo", "type": "service", "title": "Demo", "code": code}}
    ))
    return str(root), str(kb), str(src), code


def _freeze(root, kb, code):
    info = cap.hash_source(root, code["file"], {})
    row = {**info, **cap.anchor_for(root, code, {}), "captured_at": "2026-01-01T00:00:00Z"}
    with open(os.path.join(kb, "provenance.json"), "w") as f:
        json.dump({"service.demo": row}, f)


def _config(root):
    """A minimal knowsys.config.Config mapping slug 'repo' -> `root`, via kb.local.yaml's
    shape (§1.3) rather than the environment, so parametrized cases stay isolated."""
    from knowsys.config import Config
    return Config(kb_root=None, kb_yaml={"repos": {"repo": {}}},
                  kb_local_yaml={"repos": {"repo": root}})


def _status(root, kb):
    prov = ccd.load_json(os.path.join(kb, "provenance.json"), {})
    refs = ccd.entity_code_refs(kb)
    config = _config(root)
    return ccd.status_for("service.demo", refs.get("service.demo"), config,
                           prov.get("service.demo"))


def _rewrite(src, lines):
    with open(src, "w") as f:
        f.write("\n".join(lines) + "\n")


def _edit_elsewhere(src):
    lines = SOURCE.splitlines()
    lines[3] = "  void before() { logSomethingNew(); }"  # far from the documented span
    _rewrite(src, lines)


def _insert_above(src):
    lines = SOURCE.splitlines()
    lines[1:1] = ["import java.util.List;", "import java.util.Map;", ""]
    _rewrite(src, lines)


def _rewrite_documented(src):
    lines = SOURCE.splitlines()
    lines[DOC_LINE - 1:DOC_END] = ["  void documented(int arg) {",
                                    "    doSomethingCompletelyDifferent(arg);", "  }"]
    _rewrite(src, lines)


def _reindent_documented(src):
    lines = SOURCE.splitlines()
    for i in range(DOC_LINE - 1, DOC_END):
        lines[i] = "      " + lines[i].strip()
    _rewrite(src, lines)


CASES = [
    pytest.param(_edit_elsewhere, "fresh", None, id="edit-far-from-documented-lines"),
    pytest.param(_insert_above, "moved", DOC_LINE + 3, id="lines-inserted-above"),
    pytest.param(_rewrite_documented, "stale", None, id="documented-lines-rewritten"),
    pytest.param(_reindent_documented, "fresh", None, id="documented-lines-reindented"),
]

# Pinned independently of CASES's own length — a literal vs. the list, not the list vs.
# itself (SPEC §9's "before := after" trap). Catches CASES silently shrinking even when
# a run is selective (`-k`, a single nodeid, xdist splitting) and only some ids execute.
EXPECTED_DRIFT_CASES = 4

# Evidence that each *selected* case actually ran to completion (not just that CASES is
# the right length) — read by conftest.py's pytest_sessionfinish, which only judges this
# against the full expected set when the full set was actually selected this session.
# A plain unconditional `len(_RAN) == 4` assertion here would go red on any selective run
# (single nodeid, `-k`, xdist) with nothing actually wrong — exactly the false-red that
# gets a real check disabled before it catches a real regression (SPEC §9 question 3).
_RAN = []


@pytest.mark.parametrize("mutate,expect,now_at_line", CASES)
def test_drift_case(tmp_path, request, mutate, expect, now_at_line):
    ws, kb, src, code = _build(tmp_path)
    _freeze(ws, kb, code)
    base = _status(ws, kb)
    assert base["status"] == "fresh", f"baseline should be fresh, got {base}"

    mutate(src)
    got = _status(ws, kb)
    assert got["status"] == expect, f"expected {expect}, got {got}"
    if now_at_line is not None:
        assert got["now_at_line"] == now_at_line, got
    _RAN.append(request.node.callspec.id)


def test_all_cases_ran():
    # Literal constant vs. the list — independent of CASES's own length, catches CASES
    # silently shrinking. The "did every selected case actually execute" check (using
    # _RAN above) lives in conftest.py's pytest_sessionfinish, guarded so it only fires
    # when the full case set was selected in this session.
    assert len(CASES) == EXPECTED_DRIFT_CASES
