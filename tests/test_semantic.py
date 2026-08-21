"""
Semantic validation self-test (base-owned, ships in `pytest`, needs no corpus).

Each fixture in tests/examples/broken/semantic/<case>/ is a *self-contained* mini-corpus
(its own entities, no dependency on any other fixture or a real KB). Building it
(`knowsys.index`) and semantically validating it (`knowsys.validate_semantic`) into a
throwaway directory must fail somewhere in that pipeline.

tests/examples/minimal is the paired positive case: the same pipeline, on a fixture that
must come out clean. Without it this file would only prove "the validator rejects
everything I hand it", not that it can also say "ok" (SPEC §9 question 2).
"""
import glob
import os

import pytest

from knowsys import index as kindex
from knowsys import validate_semantic as vsem

HERE = os.path.dirname(os.path.abspath(__file__))
EXAMPLES = os.path.join(HERE, "examples")
BROKEN_SEMANTIC = os.path.join(EXAMPLES, "broken", "semantic")

# Pinned independently of the glob below — see test_structural.py's identical note.
# `git rm -r broken/semantic/<one-case>` must turn this suite red, not shrink it quietly.
EXPECTED_SEMANTIC_CASES = 7

CASE_DIRS = sorted(
    d for d in glob.glob(os.path.join(BROKEN_SEMANTIC, "*")) if os.path.isdir(d)
)


# A case dir may ship its own `kb.yaml` (+ an `entities/` subdir) when the rule under test
# is config-driven; otherwise it borrows this context, which declares no vocabulary at all.
DEFAULT_KB_CONTEXT = os.path.join(EXAMPLES, "kb-context")


def _case_layout(case_dir):
    """(entities_dir, kb_root) for a fixture case. Cases predating the vocabulary layer put
    their YAML straight in the case dir and need no config of their own."""
    if os.path.isfile(os.path.join(case_dir, "kb.yaml")):
        return os.path.join(case_dir, "entities"), case_dir
    return case_dir, DEFAULT_KB_CONTEXT


def _build_and_validate(entities_dir, out_dir, monkeypatch, kb_root=None):
    monkeypatch.setenv("KB_ROOT", kb_root or DEFAULT_KB_CONTEXT)
    monkeypatch.setenv("KB_ENTITIES_DIR", entities_dir)
    monkeypatch.setenv("KB_OUT_DIR", str(out_dir))
    monkeypatch.setenv("KB_GEN_DIR", str(out_dir))
    build_rc = kindex.main()
    if build_rc != 0:
        return build_rc  # build itself already rejected it
    return vsem.main()


def test_fixture_set_matches_expected_count():
    # Deleting a case dir shrinks CASE_DIRS *and* the parametrize below in lockstep —
    # pytest would just report fewer, still-green tests. This is the independent side
    # of the guard: it does not derive from the same glob it is checking.
    names = sorted(os.path.basename(d) for d in CASE_DIRS)
    assert len(CASE_DIRS) == EXPECTED_SEMANTIC_CASES, (
        f"expected {EXPECTED_SEMANTIC_CASES} broken/semantic cases, found {len(CASE_DIRS)}: {names} — "
        "a case was added/removed without updating this constant"
    )


def test_minimal_fixture_passes_build_and_semantic(tmp_path, monkeypatch):
    rc = _build_and_validate(os.path.join(EXAMPLES, "minimal"), tmp_path / "out", monkeypatch)
    assert rc == 0, "tests/examples/minimal must pass both build and semantic validation"


@pytest.mark.parametrize("case_dir", CASE_DIRS, ids=[os.path.basename(d) for d in CASE_DIRS])
def test_broken_semantic_case_is_rejected(case_dir, tmp_path, monkeypatch):
    entities_dir, kb_root = _case_layout(case_dir)
    rc = _build_and_validate(entities_dir, tmp_path / "out", monkeypatch, kb_root=kb_root)
    assert rc != 0, f"{os.path.basename(case_dir)} should be rejected by build or semantic validation"


# ---------------------------------------------------------------------------
# vocabulary (SPEC §5.2) — the two directions, and the refusal to run blind
# ---------------------------------------------------------------------------

VOCAB_CASES = ["vocabulary-service-kind", "vocabulary-deployment-cluster"]


@pytest.mark.parametrize("case", VOCAB_CASES)
def test_declared_dimension_is_closed_and_names_its_field(case, tmp_path, monkeypatch):
    """A declared dimension rejects an outside value, and the message names the field path.
    The `deployment_*` case is the one SPEC §9 calls out by name: it constrains
    `deploymentRef.cluster` inside a service, not an entity type called `deployment`."""
    case_dir = os.path.join(BROKEN_SEMANTIC, case)
    entities_dir, kb_root = _case_layout(case_dir)
    monkeypatch.setenv("KB_ROOT", kb_root)
    monkeypatch.setenv("KB_ENTITIES_DIR", entities_dir)
    monkeypatch.setenv("KB_OUT_DIR", str(tmp_path / "out"))
    monkeypatch.setenv("KB_GEN_DIR", str(tmp_path / "out"))
    assert kindex.main() == 0
    registry, entities, err = vsem.load_artifacts()
    assert err is None

    errors = vsem.check_vocabulary(entities)
    assert len(errors) == 1, f"expected exactly one vocabulary error, got {errors}"
    assert errors[0]["rule"] == "vocabulary"
    field = "service.kind" if case.endswith("service-kind") else "deployments[0].cluster"
    assert field in errors[0]["message"], errors[0]["message"]


@pytest.mark.parametrize("case", VOCAB_CASES)
def test_absent_dimension_is_unconstrained(case, tmp_path, monkeypatch):
    """The other direction, and the reason it must be tested: a check that fires on the
    fixture above tells you nothing about whether it fires on EVERYTHING. Same corpus, same
    values, dimension removed from kb.yaml -> zero errors."""
    case_dir = os.path.join(BROKEN_SEMANTIC, case)
    entities_dir, _ = _case_layout(case_dir)
    bare_kb = tmp_path / "bare-kb"
    bare_kb.mkdir()
    (bare_kb / "kb.yaml").write_text(
        'apiVersion: 1\nname: bare\nknowsys: ">=0.1,<0.2"\n'
    )
    monkeypatch.setenv("KB_ROOT", str(bare_kb))
    monkeypatch.setenv("KB_ENTITIES_DIR", entities_dir)
    monkeypatch.setenv("KB_OUT_DIR", str(tmp_path / "out"))
    monkeypatch.setenv("KB_GEN_DIR", str(tmp_path / "out"))
    assert kindex.main() == 0
    _registry, entities, err = vsem.load_artifacts()
    assert err is None
    assert vsem.check_vocabulary(entities) == []


def test_check_vocabulary_refuses_to_run_without_a_kb(monkeypatch):
    """B1: "I could not resolve the KB" must not be reported as "no vocabulary errors".
    The two states were indistinguishable while the config load swallowed CliError, and
    `kb check` printed its `N/9 dimensions constrained` line from a different object, so
    nothing could ever contradict it."""
    from knowsys.discover import CliError

    monkeypatch.delenv("KB_ROOT", raising=False)
    monkeypatch.chdir(tmp_root := os.path.realpath(os.sep))
    assert tmp_root  # silence the walrus lint; chdir to / has no kb.yaml above it
    with pytest.raises(CliError):
        vsem.check_vocabulary({"service.x": {"type": "service", "kind": "anything"}})
