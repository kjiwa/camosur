import json
import time

import pytest

from runner import main as runner
from shared.keys import chan_pk, event_sk
from shared.sqlite import Db

PK = chan_pk("efnet", "#lobby")


def put_line(db, epoch, seq, source, text, **fields):
    sk = event_sk(epoch, seq)
    db.put(PK, sk, {"kind": "say", "source": source, "text": text, **fields})
    return sk


@pytest.fixture
def db_path(tmp_path):
    path = str(tmp_path / "camosur.db")
    db = Db(path)
    db.put(PK, "META", {"name": "#lobby"})
    now = time.time()
    put_line(db, now - 3600, 1, "ada!a@host", "so then")
    put_line(db, now - 3595, 2, "camosur!c@host", "haha", self=True)
    put_line(db, now - 3588, 3, "ada!a@host", "and then the")
    db.conn.close()
    return path


def test_review_writes_the_artifact_into_the_run_directory(db_path, tmp_path, capsys):
    out = tmp_path / "out"

    code = runner.main(["review", "--db", db_path, "--since", "24h", "--out", str(out)])

    assert code == 0
    (artifact_path,) = out.glob("*/artifact.json")
    doc = json.loads(artifact_path.read_text())
    assert doc["schema"] == 1
    assert doc["channels"]["#lobby"]["bot_lines"] == 1
    assert [f["property"] for f in doc["findings"]] == ["talked_over"]
    assert str(artifact_path) in capsys.readouterr().out


def test_review_leaves_the_database_alone(db_path, tmp_path):
    before = Db(db_path).between(PK)

    runner.main(["review", "--db", db_path, "--since", "24h", "--out", str(tmp_path)])

    assert Db(db_path).between(PK) == before


def test_review_reports_a_missing_database(tmp_path, capsys):
    missing = str(tmp_path / "none.db")

    code = runner.main(["review", "--db", missing, "--out", str(tmp_path)])

    assert code == 1
    assert "error" in capsys.readouterr().err


def test_review_rejects_a_bad_since(db_path, tmp_path, capsys):
    code = runner.main(
        ["review", "--db", db_path, "--since", "soon", "--out", str(tmp_path)]
    )

    assert code == 1
    assert "--since" in capsys.readouterr().err


def test_review_help_exits_zero(capsys):
    with pytest.raises(SystemExit) as exit_:
        runner.main(["review", "--help"])
    assert exit_.value.code == 0
    assert "--since" in capsys.readouterr().out
