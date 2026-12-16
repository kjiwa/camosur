# ruff: noqa: F401, F811
from camosur.brain import outbox
from camosur.brain.testing import ALICE, PK, Feed
from camosur.brain.tests.test_handler import app, clock, feed
from camosur.brain.turn.session import BACKLOG_EVENTS, BACKLOG_SECONDS, open_session
from camosur.brain.turn.transcript import transcript_for


def test_transcript_for_keeps_the_command_being_answered(app, feed):
    heard = feed.line(PK, ALICE, "!weather 73834", ago=5)
    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)

    texts = [e["text"] for e in transcript_for(session, heard)]
    assert texts == ["!weather 73834"]


def test_transcript_for_respects_session_ignore_prefixes(app, feed, monkeypatch):
    efnet = app.config.networks["efnet"]
    monkeypatch.setitem(
        app.config.networks,
        "efnet",
        efnet.__class__(
            "efnet", efnet.nicks, efnet.owner_masks, ignore_prefixes=("?",)
        ),
    )
    feed.line(PK, ALICE, "?botcmd secret", ago=10)
    feed.line(PK, ALICE, "!normal hello", ago=5)
    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)

    texts = [e["text"] for e in transcript_for(session, None)]
    assert "?botcmd secret" not in texts
    assert "!normal hello" in texts


def test_a_queued_line_carries_who_it_answers(app, feed):
    line = outbox.Line("say", "glad it worked out")
    app.store.put_outbox(
        outbox.items(
            "efnet", "#lobby", [line], [20], app.store.clock(), reply_to="alice"
        )
    )
    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)

    queued = [e for e in transcript_for(session, None) if e.get("self")]
    assert [e["reply_to"] for e in queued] == ["alice"]
