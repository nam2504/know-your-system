"""Query-side synonyms (query-synonyms.yaml) and the low-confidence flag."""
import json
import os

import pytest

from knowsys import query as qm
from knowsys.discover import CliError
from knowsys.index import build_search_index


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def test_synonyms_load_folded_and_replace_phrase(tmp_path):
    _write(str(tmp_path / qm.SYNONYMS_FILE),
           "synonyms:\n  gửi tin nhắn: create message\n  tin nhắn: message\n  kẹt: stuck\n")
    syn = qm.load_synonyms(str(tmp_path))
    assert syn == {"gui tin nhan": "create message", "tin nhan": "message", "ket": "stuck"}
    # Longest phrase wins, accents/case on the question do not matter, phrase is replaced.
    assert qm.query_tokens("GỬI TIN NHẮN bị kẹt", syn) == {"create", "message", "stuck"}
    # Word boundaries: "ket" inside "market" is not a synonym hit.
    assert qm.query_tokens("market", syn) == {"market"}


def test_no_synonym_file_is_empty_table(tmp_path):
    assert qm.load_synonyms(str(tmp_path)) == {}
    assert qm.query_tokens("kẹt", {}) == {"ket"}


def test_malformed_synonym_file_is_an_error(tmp_path):
    _write(str(tmp_path / qm.SYNONYMS_FILE), "- just\n- a list\n")
    with pytest.raises(CliError):
        qm.load_synonyms(str(tmp_path))


def _index():
    return build_search_index([
        {"id": "runbook.segment-stuck", "type": "runbook", "title": "Segment stuck in processing"},
        {"id": "flow.create-attribute", "type": "flow", "title": "Create attribute",
         "description": "Creates an attribute; quota checks happen on the segment side."},
        {"id": "flow.export", "type": "flow", "title": "Export segment"},
        {"id": "flow.other", "type": "flow", "title": "Unrelated thing"},
        {"id": "flow.create-user", "type": "flow", "title": "Create user"},
        {"id": "flow.create-room", "type": "flow", "title": "Create room"},
        {"id": "flow.segment-list", "type": "flow", "title": "List segment"},
    ])


def _conf(question, idx):
    idf = qm.idf_table(idx)
    qtok = qm.query_tokens(question)
    hits = qm.score(qtok, idx, idf)[:8]
    return qm.confidence(qtok, [(m, set(idx["docs"][e]["strong"])) for _, e, m in hits], idf)


def test_confident_when_a_hit_names_the_question():
    assert _conf("segment stuck processing", _index())["low"] is False


def test_low_when_the_rare_term_only_appears_in_prose():
    # "quota" occurs only inside a description: full token coverage, weak strong coverage.
    c = _conf("create segment quota", _index())
    assert c["coverage"] >= qm.MIN_COVERAGE
    assert c["low"] is True


def test_low_when_most_of_the_question_is_unknown():
    assert _conf("segment zzqx yyqw", _index())["low"] is True


def test_low_when_nothing_matches():
    assert qm.confidence({"nothing"}, [], {"a": 1.0})["low"] is True


def _kb(tmp_path):
    root = tmp_path / "kb"
    _write(str(root / "kb.yaml"), 'apiVersion: 1\nname: t\nknowsys: ">=0.1,<0.2"\n')
    gen = root / "generated"
    idx = _index()
    _write(str(gen / "search-index.json"), json.dumps(idx))
    _write(str(gen / "entities.json"), json.dumps({e: {"id": e} for e in idx["docs"]}))
    _write(str(root / qm.SYNONYMS_FILE), "synonyms:\n  kẹt: stuck\n  tạo: create\n")
    return str(root)


def test_main_applies_synonyms_and_prints_low_confidence(tmp_path, capsys, monkeypatch):
    root = _kb(tmp_path)
    monkeypatch.delenv("KB_GEN_DIR", raising=False)
    assert qm.main(["--kb", root, "segment kẹt processing"]) == 0
    out = capsys.readouterr().out
    assert "runbook.segment-stuck" in out.split("\n", 3)[2]
    assert "LOW CONFIDENCE" not in out
    assert qm.main(["--kb", root, "quota tạo segment"]) == 0
    assert "LOW CONFIDENCE" in capsys.readouterr().out


def test_main_json_keeps_old_keys_and_adds_flag(tmp_path, capsys, monkeypatch):
    root = _kb(tmp_path)
    monkeypatch.delenv("KB_GEN_DIR", raising=False)
    assert qm.main(["--kb", root, "--json", "quota tạo segment"]) == 0
    hits = json.loads(capsys.readouterr().out)
    assert isinstance(hits, list) and hits
    assert {"id", "score", "matched", "type", "title", "kb", "low_confidence"} <= set(hits[0])
    assert hits[0]["low_confidence"] is True
