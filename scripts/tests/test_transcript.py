from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from camosur.shared.sqlite import Db
from scripts import transcript

LA = ZoneInfo("America/Los_Angeles")


def message(sk_time, source, text, kind="say", **fields):
    return {
        "pk": "CHAN#x",
        "sk": f"EV#{sk_time}#000001",
        "kind": kind,
        "source": source,
        "text": text,
        **fields,
    }


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("30m", timedelta(minutes=30)),
        ("24h", timedelta(hours=24)),
        ("7d", timedelta(days=7)),
    ],
)
def test_parse_since(text, expected):
    assert transcript.parse_since(text) == expected


@pytest.mark.parametrize("text", ["", "7", "d", "0h", "5x", "-1h", "1h30m", "1.5h"])
def test_parse_since_rejects_bad_text(text):
    with pytest.raises(ValueError, match="30m, 24h or 7d"):
        transcript.parse_since(text)


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("#Lobby", ("CHAN#efnet##lobby", "EV#")),
        ("Bob[away]", ("PRIV#efnet#bob{away}", "EV#")),
        ("ctcp", ("NET#efnet", "CTCP#")),
        ("drops", ("SELF", "DROPPED#")),
    ],
)
def test_view_key(name, key):
    assert transcript.view_key("efnet", name) == key


def test_ascii_safe_escapes_and_strips_controls():
    assert transcript.ascii_safe("café \x1b[1mhi\x02") == "caf\\xe9 ?[1mhi?"


def test_privmsg_and_action_lines():
    events = [
        message("2027-01-15T17:05:00.000Z", "alice!a@h", "hello"),
        message("2027-01-15T17:06:00.000Z", "alice!a@h", "waves", kind="act"),
    ]
    lines = transcript.render(events, LA, 80)
    assert lines == [
        "--- 2027-01-15 Fri",
        "09:05 <alice> hello",
        "09:06 * alice waves",
    ]


def test_own_line_has_no_host_and_is_still_a_nick():
    events = [message("2027-01-15T17:05:00.000Z", "camosur", "hi", self=True)]
    assert transcript.render(events, LA, 80)[1] == "09:05 <camosur> hi"


def test_day_change_line_follows_local_time():
    events = [
        message("2027-01-16T07:30:00.000Z", "a!a@h", "late"),
        message("2027-01-16T08:30:00.000Z", "a!a@h", "later"),
    ]
    assert transcript.render(events, LA, 80) == [
        "--- 2027-01-15 Fri",
        "23:30 <a> late",
        "--- 2027-01-16 Sat",
        "00:30 <a> later",
    ]


def test_membership_lines():
    events = [
        message("2027-01-15T17:00:00.000Z", "bob!b@host", None, kind="JOIN"),
        message("2027-01-15T17:01:00.000Z", "bob!b@host", "bye", kind="QUIT"),
        message(
            "2027-01-15T17:02:00.000Z", "bob!b@host", None, kind="NICK", new_nick="rob"
        ),
        message(
            "2027-01-15T17:03:00.000Z", "op!o@h", "spam", kind="KICK", target="bob"
        ),
        message("2027-01-15T17:04:00.000Z", "op!o@h", "news", kind="TOPIC"),
        message("2027-01-15T17:05:00.000Z", "bob!b@host", None, kind="PART"),
        message("2027-01-15T17:06:00.000Z", "bob!b@host", "x", kind="ODD"),
    ]
    assert transcript.render(events, LA, 80)[1:] == [
        "09:00 -!- bob [b@host] has joined",
        "09:01 -!- bob [b@host] has quit (bye)",
        "09:02 -!- bob is now known as rob",
        "09:03 -!- bob was kicked by op (spam)",
        "09:04 -!- op changed the topic to: news",
        "09:05 -!- bob [b@host] has left",
        "09:06 -!- ODD bob x",
    ]


def test_long_text_wraps_with_a_continuation_indent_and_loses_nothing():
    text = "one two three four five six seven eight nine ten"
    lines = transcript.render(
        [message("2027-01-15T17:05:00.000Z", "alice!a@h", text)], LA, 30
    )[1:]
    assert all(len(line) <= 30 for line in lines)
    assert lines[0].startswith("09:05 <alice> ")
    assert all(line.startswith("      ") for line in lines[1:])
    assert " ".join(part.strip() for part in lines).split("> ", 1)[1] == text


def test_unbroken_token_is_split_not_truncated():
    token = "x" * 100
    lines = transcript.render(
        [message("2027-01-15T17:05:00.000Z", "a!a@h", token)], LA, 40
    )[1:]
    assert all(len(line) <= 40 for line in lines)
    assert "".join(line.strip() for line in lines).endswith(token)


def test_tiny_width_still_makes_progress():
    lines = transcript.render(
        [message("2027-01-15T17:05:00.000Z", "alice!a@h", "hello there")], LA, 3
    )
    assert "".join(lines[1:]).replace(" ", "").endswith("hellothere")


def test_ctcp_lines():
    item = {
        "sk": "EV#2027-01-15T17:05:00.000Z#000001",
        "source": "scan!s@198.51.100.7",
        "command": "VERSION",
        "target": "camosur",
    }
    assert transcript.render([item], LA, 80)[1] == (
        "09:05 ctcp VERSION from scan to camosur"
    )


def test_dropped_draft_lines():
    item = {"sk": "DROPPED#2027-01-15T17:05:00.000Z#abc", "text": "first\nsecond"}
    assert transcript.render([item], LA, 80)[1:] == [
        "09:05 [dropped] first",
        "      second",
    ]


def test_non_ascii_text_prints_as_ascii():
    lines = transcript.render(
        [message("2027-01-15T17:05:00.000Z", "alïce!a@h", "café")], LA, 80
    )
    assert "".join(lines).isascii()


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "camosur.db")


@pytest.fixture
def db(db_path):
    return Db(db_path)


def test_fetch_returns_the_window_of_one_pk_oldest_first(db):
    for pk, stamp in [
        ("CHAN#x", "2027-01-15T00:00:02.000Z"),
        ("CHAN#x", "2027-01-15T00:00:01.000Z"),
        ("CHAN#x", "2027-01-14T23:59:59.000Z"),
        ("CHAN#y", "2027-01-15T00:00:01.000Z"),
    ]:
        db.put(pk, f"EV#{stamp}#000001", {"text": stamp})
    db.put("CHAN#x", "MEMBERS", {})

    items = transcript.fetch(db, "CHAN#x", "EV#", "2027-01-15T00:00:00.000Z")

    assert [i["text"] for i in items] == [
        "2027-01-15T00:00:01.000Z",
        "2027-01-15T00:00:02.000Z",
    ]


def test_main_prints_only_the_window_of_the_named_view(
    db, db_path, capsys, monkeypatch
):
    monkeypatch.setenv("COLUMNS", "80")
    now = 1_800_000_000.0
    recent = transcript.iso(now - 600)
    old = transcript.iso(now - 7200)
    for pk, stamp, text in [
        ("CHAN#efnet##lobby", recent, "in window"),
        ("CHAN#efnet##lobby", old, "too old"),
        ("CHAN#efnet##other", recent, "elsewhere"),
    ]:
        db.put(
            pk,
            f"EV#{stamp}#000001",
            {"kind": "say", "source": "a!a@h", "text": text},
        )
    code = transcript.main(
        ["transcript", "#Lobby", "--since", "1h", "--tz", "UTC", "--db", db_path],
        now=now,
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "<a> in window" in out
    assert "too old" not in out
    assert "elsewhere" not in out


def test_main_ctcp_and_drops_views(db, db_path, capsys):
    now = 1_800_000_000.0
    stamp = transcript.iso(now - 60)
    db.put(
        "NET#efnet",
        f"CTCP#{stamp}#000001",
        {"source": "s!s@h", "command": "PING", "target": "#c"},
    )
    db.put("SELF", f"DROPPED#{stamp}#abc", {"text": "no thanks"})
    transcript.main(["transcript", "ctcp", "--tz", "UTC", "--db", db_path], now=now)
    assert "ctcp PING from s to #c" in capsys.readouterr().out
    transcript.main(["transcript", "drops", "--tz", "UTC", "--db", db_path], now=now)
    assert "[dropped] no thanks" in capsys.readouterr().out


def test_main_empty_window_prints_nothing_and_succeeds(db, db_path, capsys):
    assert transcript.main(["transcript", "ctcp", "--tz", "UTC", "--db", db_path]) == 0
    assert capsys.readouterr().out == ""


def test_main_bad_since_and_tz_exit_1_on_stderr(db, db_path, capsys):
    assert transcript.main(["transcript", "ctcp", "--since", "soon"]) == 1
    assert "30m, 24h or 7d" in capsys.readouterr().err
    assert transcript.main(["transcript", "ctcp", "--tz", "Nowhere/Land"]) == 1
    assert "--tz" in capsys.readouterr().err


def test_main_missing_db_names_the_restore_command_and_creates_nothing(
    tmp_path, capsys
):
    path = tmp_path / "absent.db"

    assert transcript.main(["transcript", "ctcp", "--db", str(path)]) == 1

    err = capsys.readouterr().err
    assert f"litestream restore -o {path} s3://<data bucket>/camosur.db" in err
    assert not path.exists()


def test_main_a_file_that_is_not_a_database_names_the_file(tmp_path, capsys):
    path = tmp_path / "bad.db"
    path.write_text("not a database" * 100)

    assert transcript.main(["transcript", "ctcp", "--db", str(path)]) == 1

    assert str(path) in capsys.readouterr().err


def test_main_a_closed_pipe_ends_quietly(db, db_path, monkeypatch):
    now = 1_800_000_000.0
    db.put(
        "CTCP",
        f"EV#{transcript.iso(now - 60)}#000001",
        {"source": "s!s@h", "command": "PING", "target": "#c"},
    )

    def closed(*args, **kwargs):
        raise BrokenPipeError

    monkeypatch.setattr("builtins.print", closed)
    assert (
        transcript.main(["transcript", "ctcp", "--tz", "UTC", "--db", db_path], now=now)
        == 0
    )


def test_main_flags_and_case_export(db, db_path, capsys):
    import json

    events = [
        message("2026-11-24T18:51:00.000Z", "alice!a@h", "do you solder?"),
        message("2026-11-24T18:52:00.000Z", "camosur", "yeah, hobby stuff", self=True),
        message("2026-11-24T18:53:00.000Z", "alice!a@h", "favorite iron?"),
        message("2026-11-24T18:54:00.000Z", "camosur", "Hakko FX888D.", self=True),
    ]
    db.put(
        "SELF",
        "FLAG#0003",
        {
            "id": 3,
            "channel": "#tavern",
            "anchor_sk": events[-1]["sk"],
            "note": "could ask what they build",
            "time": "2026-11-24 10:54",
            "events": events,
        },
    )
    assert transcript.main(["transcript", "flags", "--db", db_path]) == 0
    assert (
        "3  2026-11-24 10:54  #tavern  could ask what they build"
        in capsys.readouterr().out
    )

    assert (
        transcript.main(
            ["transcript", "case", "3", "--name", "soldering", "--db", db_path]
        )
        == 0
    )
    exported = json.loads(capsys.readouterr().out)
    assert exported["name"] == "soldering"
    assert exported["channel"] == "#tavern"
    assert exported["focus"] == 1
    assert exported["was"] == ["Hakko FX888D."]
    assert exported["note"] == "could ask what they build"
    assert exported["want"] == ""
    assert exported["expect"] == {"reply": True}
    assert [line["text"] for line in exported["transcript"]] == [
        "do you solder?",
        "yeah, hobby stuff",
        "favorite iron?",
    ]


def turn(anchor_sk, action, said=1):
    return {
        "sk": "TURN#2027-01-15T17:05:30.000Z",
        "action": action,
        "said": said,
        "anchor_sk": anchor_sk,
    }


def test_a_reply_shows_the_action_that_made_it():
    heard = message("2027-01-15T17:05:00.000Z", "alice!a@h", "camosur: hi")
    reply = message("2027-01-15T17:05:30.000Z", "camosur!c@h", "hello", self=True)

    lines = transcript.render(
        [heard, reply], LA, 80, [turn(heard["sk"], "answer", said=2)]
    )

    assert lines[1:] == [
        "09:05 <alice> camosur: hi",
        "09:05 <camosur> hello -- action=answer",
    ]


def test_every_line_of_a_reply_shows_its_action():
    heard = message("2027-01-15T17:05:00.000Z", "alice!a@h", "camosur: hi")
    first = message("2027-01-15T17:05:30.000Z", "camosur!c@h", "hello", self=True)
    second = message("2027-01-15T17:05:40.000Z", "camosur!c@h", "there", self=True)

    lines = transcript.render(
        [heard, first, second], LA, 80, [turn(heard["sk"], "answer", said=2)]
    )

    assert [line.endswith("-- action=answer") for line in lines[1:]] == [
        False,
        True,
        True,
    ]


def test_a_reply_without_a_stored_turn_has_no_action():
    reply = message("2027-01-15T17:05:30.000Z", "camosur!c@h", "hello", self=True)

    assert transcript.render([reply], LA, 80, [])[1] == "09:05 <camosur> hello"


def test_a_turn_that_said_nothing_marks_no_line():
    heard = message("2027-01-15T17:05:00.000Z", "alice!a@h", "anyone around?")

    lines = transcript.render([heard], LA, 80, [turn(heard["sk"], "pass", said=None)])

    assert lines[1] == "09:05 <alice> anyone around?"
