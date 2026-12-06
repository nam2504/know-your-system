import json
import os

import pytest

from knowsys.index import write_json_atomic


def test_replaces_the_file_and_leaves_no_temp(tmp_path):
    path = tmp_path / "search-index.json"
    path.write_text('{"old": true}')

    write_json_atomic(str(path), {"new": True}, indent=2)

    assert json.loads(path.read_text()) == {"new": True}
    assert os.listdir(tmp_path) == ["search-index.json"]


def test_failed_dump_keeps_the_old_file_whole(tmp_path):
    path = tmp_path / "search-index.json"
    path.write_text('{"old": true}')

    with pytest.raises(TypeError):
        write_json_atomic(str(path), {"bad": object()})

    assert json.loads(path.read_text()) == {"old": True}
    assert os.listdir(tmp_path) == ["search-index.json"]
