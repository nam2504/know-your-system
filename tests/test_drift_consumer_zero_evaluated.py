"""
tests/test_drift_consumer_zero_evaluated.py — wave D review S2.

`kb-pr.yml`'s runner only ever checks out the KB repo, never the code repos a KB's refs
point at (§4.1: `kb.local.yaml` is gitignored) — so `kb drift --json` there always
reports every ref `unmapped`, and `.github/scripts/drift_consumer.classify()` correctly
(per §4.3) treats `unmapped` as not-drift, so `report()` reads "N refs, 0 not fresh": a
clean sweep that in fact evaluated nothing. `zero_evaluated()` names that state so a
caller can say so instead of it passing silently.
"""
from importlib import util as _import_util
import pathlib

_CONSUMER_PATH = (
    pathlib.Path(__file__).resolve().parent.parent
    / ".github" / "scripts" / "drift_consumer.py"
)
_spec = _import_util.spec_from_file_location("drift_consumer", _CONSUMER_PATH)
drift_consumer = _import_util.module_from_spec(_spec)
_spec.loader.exec_module(drift_consumer)


def test_all_unmapped_is_zero_evaluated():
    results = [
        {"id": "service.a", "status": "unmapped", "file": "a.py"},
        {"id": "service.b", "status": "unmapped", "file": "b.py"},
    ]
    assert drift_consumer.zero_evaluated(results) is True


def test_one_mapped_ref_is_not_zero_evaluated():
    results = [
        {"id": "service.a", "status": "unmapped", "file": "a.py"},
        {"id": "service.b", "status": "fresh", "file": "b.py"},
    ]
    assert drift_consumer.zero_evaluated(results) is False


def test_empty_results_is_not_zero_evaluated():
    # total == 0 is a different, already-handled case (an empty corpus is not "nothing
    # got evaluated" — there was nothing to evaluate).
    assert drift_consumer.zero_evaluated([]) is False


def test_main_warns_but_stays_exit_0_when_everything_is_unmapped(monkeypatch, capsys):
    import json
    import subprocess

    class _FakeCompleted:
        returncode = 0
        stdout = json.dumps([
            {"id": "service.a", "status": "unmapped", "file": "a.py"},
            {"id": "service.b", "status": "unmapped", "file": "b.py"},
        ])
        stderr = ""

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _FakeCompleted())
    rc = drift_consumer.main()
    err = capsys.readouterr().err
    # rc stays 0: this is not a drift finding, so it must not contradict "drift never
    # gates kb check" (§6) — but the annotation must be loud and unmissable.
    assert rc == 0
    assert "::warning::" in err, err
    assert "0/2 refs were actually evaluated" in err, err
