import io
import json
import re
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from brain import llm
from brain.review import inbox
from runner import config as runner_config
from runner import main as runner
from shared.keys import TURN_PREFIX, chan_pk, event_sk, iso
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
    heard = put_line(db, now - 3600, 1, "ada!a@host", "so then")
    turn = {"kind": "channel", "action": "unprompted", "said": 1, "anchor_sk": heard}
    db.put(PK, f"{TURN_PREFIX}{iso(now - 3597)}", turn)
    put_line(db, now - 3595, 2, "camosur!c@host", "haha", self=True)
    put_line(db, now - 3588, 3, "ada!a@host", "and then the")
    db.conn.close()
    return path


def test_review_writes_the_artifact_into_the_run_directory(db_path, tmp_path, capsys):
    out = tmp_path / "out"

    args = ["review", "--db", db_path, "--since", "24h", "--out", str(out)]
    code = runner.main([*args, "--samples", "0"])

    assert code == 0
    (artifact_path,) = out.glob("review/*/artifact.json")
    doc = json.loads(artifact_path.read_text())
    assert doc["schema"] == 1
    assert doc["channels"]["efnet/#lobby"]["bot_lines"] == 1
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


class Judge:
    def __init__(self, text):
        self.text, self.routes = text, []

    def complete(self, route, system, messages, temperature=0.0, tools=None):
        self.routes.append(route.model_id)
        return llm.Reply(self.text, 10, 5, "end_turn")


@pytest.fixture
def config_path(tmp_path):
    """A config with a judge and no networks."""
    path = tmp_path / "camosur.toml"
    prices = "input_usd_per_mtok = 1.0\noutput_usd_per_mtok = 2.0\n"
    path.write_text(
        'persona = "persona.toml"\n\n'
        "[review]\nrequests_per_minute = 6000\n\n"
        f'[routes.banter]\nmodel = "m.a"\n{prices}\n'
        f'[routes.review]\nmodel = "m.judge"\n{prices}'
    )
    (tmp_path / "persona.toml").write_text(runner_config.EXAMPLE_PERSONA.read_text())
    return str(path)


def test_review_with_a_config_judges_through_its_review_route(
    db_path, config_path, tmp_path, monkeypatch
):
    judge = Judge('{"verdict": "unsure", "reason": "cannot tell"}')
    monkeypatch.setattr(llm, "_model", None)
    monkeypatch.setattr(runner, "chat_model", lambda config: judge)
    out = tmp_path / "out"

    args = ["review", "--db", db_path, "--out", str(out), "--config", config_path]
    code = runner.main([*args, "--samples", "0"])

    assert code == 0
    (doc,) = (json.loads(p.read_text()) for p in out.glob("review/*/artifact.json"))
    assert doc["judge"] == "m.judge"
    assert judge.routes == ["m.judge"]
    (finding,) = doc["findings"]
    assert (finding["verdict"], finding["status"]) == ("unsure", "check")
    assert doc["counts"]["check"] == 1


def test_review_without_a_review_route_leaves_the_judge_off(
    db_path, config_path, tmp_path
):
    path = Path(config_path)
    path.write_text(path.read_text().split("[routes.review]")[0])
    out = tmp_path / "out"

    runner.main(["review", "--db", db_path, "--out", str(out), "--config", config_path])

    (doc,) = (json.loads(p.read_text()) for p in out.glob("review/*/artifact.json"))
    assert doc["judge"] is None
    assert "status" not in doc["findings"][0]


class Missing(Exception):
    pass


class NoKey(Missing):
    pass


class FakeS3:
    exceptions = SimpleNamespace(ClientError=Missing, NoSuchKey=NoKey)
    prefix = "review/"

    def __init__(self, listing=(), bodies=None, page_size=1000):
        self.puts = []
        self.listing = listing
        self.bodies = bodies or {}
        self.page_size = page_size
        self.keys = []
        self.raw = {}
        self.broken = set()
        self.deleted = []

    def delete_object(self, **kwargs):
        self.deleted.append(kwargs)

    def put_object(self, **kwargs):
        self.puts.append(kwargs)

    def get_paginator(self, operation):
        assert operation == "list_objects_v2"
        return self

    def paginate(self, **kwargs):
        if "Delimiter" not in kwargs:
            self.listed_keys = kwargs
            yield {"Contents": [{"Key": k} for k in self.keys]}
            return
        self.listed = kwargs
        runs = list(self.listing)
        size = self.page_size
        for start in range(0, max(len(runs), 1), size):
            yield {
                "CommonPrefixes": [
                    {"Prefix": f"{self.prefix}{r}/"} for r in runs[start : start + size]
                ]
            }

    def get_object(self, Bucket, Key):
        if Key in self.raw:
            return {"Body": io.BytesIO(self.raw[Key])}
        if Key in self.broken:
            raise Missing(Key)
        if Key not in self.bodies:
            raise NoKey(Key)
        return {"Body": io.BytesIO(json.dumps(self.bodies[Key]).encode())}


def test_review_puts_the_artifact_in_the_run_prefix_of_an_s3_out(
    db_path, monkeypatch, capsys
):
    s3 = FakeS3()
    monkeypatch.setattr(runner.aws, "client", lambda service, **kw: s3)

    code = runner.main(["review", "--db", db_path, "--out", "s3://data-bucket/prod"])

    assert code == 0
    put = s3.puts[0]
    run = json.loads(put["Body"])["run"]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d{4}Z", run)
    assert (put["Bucket"], put["Key"]) == (
        "data-bucket",
        f"prod/review/{run}/artifact.json",
    )
    assert put["ContentType"] == "application/json"
    assert (
        f"s3://data-bucket/prod/review/{run}/artifact.json" in capsys.readouterr().out
    )


def test_review_reads_the_owners_answers_from_the_database(
    db_path, tmp_path, monkeypatch
):
    db = Db(db_path)
    db.put(
        "SELF",
        "ANSWER#0001",
        {"property": "repeat", "judge_verdict": "yes", "owner_verdict": "no"},
    )
    db.conn.close()
    seen = {}
    monkeypatch.setattr(
        runner.artifact, "judged", lambda doc, verdicts, **kw: seen.update(kw) or doc
    )
    monkeypatch.setattr(runner.judge, "rule_all", lambda *a, **kw: [])
    monkeypatch.setattr(runner, "llm", SimpleNamespace(use=lambda m: None))
    monkeypatch.setattr(runner, "chat_model", lambda c: None)
    config = SimpleNamespace(
        brain=SimpleNamespace(
            routes={"review": SimpleNamespace(model_id="m")},
            review=SimpleNamespace(
                max_calls=1, requests_per_minute=1, trust=0.9, checks_per_day=3
            ),
        )
    )
    monkeypatch.setattr(runner, "load", lambda path: config)

    runner.main(
        ["review", "--db", db_path, "--out", str(tmp_path), "--config", "x.toml"]
    )

    assert [a["owner_verdict"] for a in seen["answers"]] == ["no"]  # fmt: skip


def with_out(out="s3://data-bucket"):
    return SimpleNamespace(out=out, aws=SimpleNamespace(region=""))


def test_the_source_lists_runs_after_the_imported_one_oldest_first(monkeypatch):
    bodies = {
        f"review/{r}/artifact.json": {"run": r}
        for r in ("2026-12-13", "2026-12-14", "2026-12-15")
    }
    s3 = FakeS3(("2026-12-15", "2026-12-13", "2026-12-14"), bodies)
    monkeypatch.setattr(runner.aws, "client", lambda service, **kw: s3)
    fetch = runner.review_source(with_out())

    assert [d["run"] for d in fetch("2026-12-13")] == ["2026-12-14", "2026-12-15"]
    assert s3.listed == {"Bucket": "data-bucket", "Prefix": "review/", "Delimiter": "/"}
    assert [d["run"] for d in fetch("")] == ["2026-12-15"]


def test_the_source_reads_every_page_of_the_listing_and_orders_old_and_new_ids(
    monkeypatch,
):
    runs = ("2026-12-14T1530Z", "2026-12-14", "2026-12-13", "2026-12-14T0900Z")
    bodies = {f"review/{r}/artifact.json": {"run": r} for r in runs}
    s3 = FakeS3(runs, bodies, page_size=2)
    monkeypatch.setattr(runner.aws, "client", lambda service, **kw: s3)
    fetch = runner.review_source(with_out())

    assert [d["run"] for d in fetch("2026-12-13")] == [
        "2026-12-14",
        "2026-12-14T0900Z",
        "2026-12-14T1530Z",
    ]


def test_an_unreadable_artifact_comes_back_as_a_run_without_findings(monkeypatch):
    s3 = FakeS3(("2026-12-14",), {})
    monkeypatch.setattr(runner.aws, "client", lambda service, **kw: s3)
    fetch = runner.review_source(with_out())

    assert fetch("2026-12-13") == [{"run": "2026-12-14"}]


def stored(run, bot_lines=3):
    return {
        "schema": 1,
        "run": run,
        "window": {"since": f"{run}T00:00:00.000Z", "until": f"{run}T23:00:00.000Z"},
        "channels": {"efnet/#lobby": {"bot_lines": bot_lines}},
        "findings": [],
        "rates": {},
    }


def reviewing(s3, monkeypatch, out="s3://data-bucket"):
    monkeypatch.setattr(runner.aws, "client", lambda service, **kw: s3)
    return with_out(out)


def test_review_writes_only_the_artifact(db_path, tmp_path):
    runner.main(["review", "--db", db_path, "--out", str(tmp_path)])

    assert len(list(tmp_path.glob("review/*/artifact.json"))) == 1
    assert not list(tmp_path.glob("review/*/report.html"))


def test_review_to_s3_puts_only_the_artifact(db_path, monkeypatch):
    s3 = FakeS3()
    monkeypatch.setattr(runner.aws, "client", lambda service, **kw: s3)

    runner.main(["review", "--db", db_path, "--out", "s3://data-bucket"])

    assert [p["Key"].rsplit("/", 1)[1] for p in s3.puts] == ["artifact.json"]


def test_the_history_is_the_newest_runs_and_skips_the_answers_prefix(monkeypatch):
    runs = [f"2025-{m:02d}-{d:02d}" for m in (1, 2, 3) for d in range(1, 11)]
    bodies = {f"review/{r}/artifact.json": stored(r) for r in runs}
    s3 = FakeS3([*runs, "answers"], bodies, page_size=7)
    history = runner.review_history(reviewing(s3, monkeypatch))

    documents = history()

    assert [d["run"] for d in documents] == runs[-30:]


def test_an_unreadable_artifact_in_the_history_comes_back_as_its_bare_run(monkeypatch):
    s3 = FakeS3(["2025-03-01"], {})
    history = runner.review_history(reviewing(s3, monkeypatch))

    assert history() == [{"run": "2025-03-01"}]


def test_the_publisher_puts_the_page_with_its_script_hashes(monkeypatch):
    s3 = FakeS3()
    publish = runner.review_publisher(reviewing(s3, monkeypatch))

    publish("2026-12-14T0900Z", "<html></html>", ("'sha256-a'", "'sha256-b'"))

    (put,) = s3.puts
    assert put["Bucket"] == "data-bucket"
    assert put["Key"] == "review/2026-12-14T0900Z/report.html"
    assert put["Body"] == b"<html></html>"
    assert put["ContentType"] == "text/html; charset=utf-8"
    assert put["Metadata"] == {"script-hashes": "'sha256-a' 'sha256-b'"}


def test_the_answers_are_the_objects_under_the_answers_prefix(monkeypatch):
    s3 = FakeS3(bodies={"review/answers/1.json": {"check": 1, "verdict": "no"}})
    s3.keys = ["review/answers/1.json", "review/answers/2.json"]
    fetch = runner.review_answers(reviewing(s3, monkeypatch))

    assert fetch() == [
        ("review/answers/1.json", {"check": 1, "verdict": "no"}),
        ("review/answers/2.json", None),
    ]
    assert s3.listed_keys == {"Bucket": "data-bucket", "Prefix": "review/answers/"}


def test_an_answer_that_is_not_json_comes_back_as_none(monkeypatch):
    s3 = FakeS3()
    s3.keys = ["review/answers/1.json"]
    s3.raw = {"review/answers/1.json": b"{not json"}
    fetch = runner.review_answers(reviewing(s3, monkeypatch))

    assert fetch() == [("review/answers/1.json", None)]


def test_a_failing_read_propagates_so_the_answer_stays(monkeypatch):
    s3 = FakeS3()
    s3.keys = ["review/answers/1.json"]
    s3.broken = {"review/answers/1.json"}
    fetch = runner.review_answers(reviewing(s3, monkeypatch))

    with pytest.raises(Missing):
        fetch()


def test_an_answer_is_dropped_by_its_key(monkeypatch):
    s3 = FakeS3()
    runner.review_answer_dropper(reviewing(s3, monkeypatch))("review/answers/1.json")

    assert s3.deleted == [{"Bucket": "data-bucket", "Key": "review/answers/1.json"}]


def test_without_an_out_there_is_nothing_to_read_or_publish():
    config = with_out("")

    assert runner.review_source(config)("") == []
    assert runner.review_history(config)() == []
    assert runner.review_publisher(config)("2026-12-14", "<html>", ()) is None
    assert runner.review_answers(config)() == []
    assert runner.review_answer_dropper(config)("review/answers/1.json") is None


def test_the_runs_live_under_the_prefix_of_out(monkeypatch):
    s3 = FakeS3()
    config = reviewing(s3, monkeypatch, "s3://data-bucket/bot")

    runner.review_publisher(config)("2026-12-14", "<html>", ())
    runner.review_answers(config)()

    assert s3.puts[0]["Key"] == "bot/review/2026-12-14/report.html"
    assert s3.listed_keys["Prefix"] == "bot/review/answers/"


def test_the_brain_imports_a_directory_run_and_takes_an_answer(
    db_path, config_path, tmp_path, monkeypatch
):
    monkeypatch.setattr(llm, "_model", None)
    monkeypatch.setattr(
        runner,
        "chat_model",
        lambda config: Judge('{"verdict": "unsure", "reason": "cannot tell"}'),
    )
    out = tmp_path / "out"
    path = Path(config_path)
    path.write_text(f'out = "{out}"\n{path.read_text()}')
    args = ["review", "--db", db_path, "--out", str(out), "--config", config_path]
    runner.main([*args, "--samples", "0"])
    (run,) = (p.name for p in (out / "review").iterdir())
    app, _ = runner.load_app(
        runner_config.load(config_path).brain, Db(str(tmp_path / "brain.db"))
    )

    inbox.step(app)

    assert app.store.runtime()["review_imported"] == run
    assert (out / "review" / run / "report.html").is_file()
    (check,) = app.store.flags()
    answer = out / "review" / "answers" / f"{check['id']}.json"
    answer.parent.mkdir()
    answer.write_text(json.dumps({"check": check["id"], "verdict": "no"}))

    inbox.poll(app)

    assert not answer.exists()
    assert [a["owner_verdict"] for a in app.store.answers()] == ["no"]
