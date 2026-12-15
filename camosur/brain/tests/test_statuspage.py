import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from camosur.brain import statuspage
from camosur.brain.config import Budget, Config, NetworkConfig, Route
from camosur.irc import casefold
from camosur.shared.keys import SELF, chan_pk, iso

NOW = 1_800_000_000.0  # 2027-01-15 08:00Z, 00:00 in America/Los_Angeles
SECRETS = ("hello there friend", "mallory", "mallory!~m@198.51.100.9", "bob")
CONFIG = Config(
    timezone="America/Los_Angeles",
    owner_handle="owner",
    networks={"efnet": NetworkConfig("efnet", ("camosur",), ("*!*o@h",))},
    routes={"banter": Route("m", True, 300, 1.0, 4.0)},
    budget=Budget(
        usd_per_day=1.0, usd_per_month=20.0, soft_ratio=0.8, lines_per_hour=30
    ),
)


def build(store):
    return statuspage.build(store, CONFIG, NOW)


def values(section):
    return {row["label"]: row["value"] for row in section["rows"]}


def put_state(store, **fields):
    if "hard_until" in fields or "signed_off" in fields:
        store.update_budget_state(fields)
    else:
        store.update_presence("efnet", fields)


def put_schedule(store, **fields):
    store.db.put(SELF, "SCHEDULE", fields)


def put_spend(store, sk, usd):
    store.db.put(SELF, f"SPEND#{sk}", {"usd": usd})


def test_the_sections_are_exactly_five(store):
    assert list(build(store)) == [
        "presence",
        "release",
        "spend",
        "channels",
        "activity",
    ]


def test_release_shows_version_and_running_since(store):
    sections = statuspage.build(store, CONFIG, NOW, started=NOW - 3600)
    assert values(sections["release"]) == {
        "Version": "dev",
        "Running since": "2027-01-14 23:00",
    }


def test_presence_away_with_nothing_stored(store):
    assert values(build(store)["presence"]) == {"State": "away"}


def test_presence_here_shows_session_and_window_end(store):
    put_state(
        store,
        here=True,
        until="2027-01-15T00:45:00",
        window_end="2027-01-15T02:00:00",
    )
    assert values(build(store)["presence"]) == {
        "State": "here",
        "Session ends": "2027-01-15 00:45",
        "Window ends": "2027-01-15 02:00",
    }


def test_presence_away_and_resting(store):
    put_state(store, here=False, rested_until="2027-01-15T01:30:00")
    assert values(build(store)["presence"]) == {
        "State": "away",
        "Resting until": "2027-01-15 01:30",
    }


def test_the_rest_caption_says_it_is_the_earliest_return(store):
    put_state(store, here=False, rested_until="2027-01-15T01:30:00")
    rows = build(store)["presence"]["rows"]
    rest = next(r for r in rows if r["label"] == "Resting until")
    assert rest["caption"].startswith("Earliest a new session can begin")


def test_presence_session_past_its_end_is_away(store):
    put_state(store, here=True, until="2027-01-14T23:00:00")
    assert values(build(store)["presence"]) == {"State": "away"}


def test_presence_away_shows_the_next_window(store):
    put_schedule(store, week={"fri": ["01:00-02:00"], "sat": ["10:00-13:00"]})
    assert values(build(store)["presence"]) == {
        "State": "away",
        "Next window": "2027-01-15 01:00",
    }


def test_presence_here_and_a_missing_schedule_show_no_next_window(store):
    put_schedule(store, week={"fri": ["01:00-02:00"]})
    put_state(store, here=True, until="2027-01-15T00:45:00")
    assert "Next window" not in values(build(store)["presence"])
    store.db.delete(SELF, "SCHEDULE")
    put_state(store, here=False)
    assert values(build(store)["presence"]) == {"State": "away"}


def test_a_one_off_is_the_next_window_in_local_time(store):
    put_schedule(
        store,
        week={},
        extra=[
            {
                "id": 1,
                "start": "2027-01-15T09:30:00+00:00",
                "end": "2027-01-15T10:00:00+00:00",
            }
        ],
    )
    assert values(build(store)["presence"])["Next window"] == "2027-01-15 01:30"


def test_spend_normal_soft_and_hard(store):
    put_spend(store, "2027-01-15", 0.1)
    put_spend(store, "2027-01", 2.5)
    assert values(build(store)["spend"]) == {
        "Today": "$0.1000 of $1.00 (10%)",
        "Month": "$2.5000 of $20.00 (12%)",
        "State": "normal",
    }
    put_spend(store, "2027-01-15", 0.8)
    assert values(build(store)["spend"])["State"] == "soft"
    put_state(store, hard_until="2027-01-16")
    assert values(build(store)["spend"])["State"] == "hard"


def test_the_state_caption_reads_the_one_meaning_of_each_state(store):
    caption = build(store)["spend"]["rows"][2]["caption"]
    assert caption == (
        "normal: all replies on; soft: addressed replies only; "
        "hard: no model calls until the cap resets"
    )


def test_spend_with_nothing_stored_is_zero(store):
    assert values(build(store)["spend"])["Today"] == "$0.0000 of $1.00 (0%)"


def seed_channel(store, name, **fields):
    store.put_channel("efnet", name, {"joined": True, **fields})


def put_event(store, name, stamp, text, **fields):
    store.db.put(
        chan_pk("efnet", casefold(name)),
        f"EV#{stamp}#000001",
        {"kind": "say", "source": "mallory!~m@198.51.100.9", "text": text, **fields},
    )


def test_channels_report_chattiness_campaign_and_line_times(store):
    seed_channel(store, "#Lobby", chattiness=4, campaign="west")
    seed_channel(store, "#quiet")
    seed_channel(store, "#left", joined=False)
    put_event(store, "#Lobby", "2027-01-15T07:00:00.000Z", "hello there friend")
    put_event(
        store,
        "#Lobby",
        "2027-01-15T07:30:00.000Z",
        "hi bob",
        self=True,
        source="camosur!~c@h",
    )
    put_event(store, "#Lobby", "2027-01-15T07:45:00.000Z", "x", kind="join")
    rows = build(store)["channels"]["rows"]
    assert [row["label"] for row in rows] == ["#Lobby", "#quiet"]
    assert rows[0]["value"] == "chattiness 4 of 5 (chatty)"
    assert "campaign west" in rows[0]["caption"]
    assert "last heard 2027-01-14 23:00" in rows[0]["caption"]
    assert "last said 2027-01-14 23:30" in rows[0]["caption"]
    assert rows[1]["value"] == "chattiness 3 of 5 (normal)"
    assert (
        "campaign none; last heard none recent; last said none recent"
        in rows[1]["caption"]
    )


def test_a_channel_on_an_unconfigured_network_is_not_listed(store):
    seed_channel(store, "#a")
    store.put_channel("tilde", "#bots", {"joined": True})
    rows = build(store)["channels"]["rows"]
    assert [row["label"] for row in rows] == ["#a"]


def test_a_channel_on_another_network_does_not_borrow_events(store):
    seed_channel(store, "#a")
    store.db.put(
        chan_pk("other", "#a"),
        "EV#2027-01-15T07:00:00.000Z#000001",
        {"kind": "say", "source": "m!u@h", "text": "x"},
    )
    assert "last heard none recent" in build(store)["channels"]["rows"][0]["caption"]


def put_ctcp(store, stamp, command, seq=1, network="efnet"):
    store.db.put(
        f"NET#{network}",
        f"CTCP#{stamp}#{seq:06d}",
        {"source": "scanner!~s@198.51.100.7", "command": command, "target": "camosur"},
    )


def put_drop(store, stamp, drop_id="a1"):
    store.db.put(SELF, f"DROPPED#{stamp}#{drop_id}", {"text": "you are wrong, mallory"})


def test_activity_with_nothing_stored_is_zero(store):
    assert values(build(store)["activity"]) == {
        "CTCP requests": "0",
        "Dropped drafts": "0",
    }


def test_activity_counts_ctcp_by_command_and_drops_in_the_last_seven_days(store):
    inside = "2027-01-10T00:00:00.000Z"
    put_ctcp(store, inside, "VERSION", 1)
    put_ctcp(store, inside, "VERSION", 2)
    put_ctcp(store, inside, "PING", 3)
    put_ctcp(store, "2027-01-08T07:59:59.999Z", "FINGER", 4)
    put_drop(store, inside, "a")
    put_drop(store, "2027-01-14T00:00:00.000Z", "b")
    put_drop(store, "2027-01-08T07:59:59.999Z", "c")
    assert values(build(store)["activity"]) == {
        "CTCP requests": "3",
        "CTCP VERSION": "2",
        "CTCP PING": "1",
        "Dropped drafts": "2",
    }


def test_activity_does_not_count_the_other_partitions(store):
    put_event(store, "#lobby", "2027-01-14T00:00:00.000Z", "hello")
    put_state(store, here=True, until="2027-01-15T00:45:00")
    assert values(build(store)["activity"]) == {
        "CTCP requests": "0",
        "Dropped drafts": "0",
    }


def test_multi_network_statuspage_shows_per_network_presence_and_ctcp(store):
    from dataclasses import replace

    multi = replace(
        CONFIG,
        networks={
            "efnet": NetworkConfig("efnet", ("camosur",), ("*!*o@h",)),
            "tilde": NetworkConfig("tilde", ("camosur",), ("*!*o@h",)),
        },
    )
    store.update_presence(
        "efnet",
        {
            "here": True,
            "until": "2027-01-15T00:45:00",
            "window_end": "2027-01-15T02:00:00",
        },
    )
    put_ctcp(store, "2027-01-10T00:00:00.000Z", "VERSION", 1, network="tilde")
    sections = statuspage.build(store, multi, NOW)
    assert values(sections["presence"]) == {
        "efnet": "here until 2027-01-15 00:45",
        "tilde": "away",
    }
    assert values(sections["activity"])["CTCP requests"] == "1"


def test_activity_rows_say_what_is_counted_and_over_what_window(store):
    put_ctcp(store, "2027-01-10T00:00:00.000Z", "VERSION")
    for row in build(store)["activity"]["rows"]:
        assert "7 days" in row["caption"], row
        assert len(max(row["caption"].split(), key=len)) <= 12, row


def seeded(store):
    put_state(
        store,
        here=True,
        until="2027-01-15T00:45:00",
        rested_until="2027-01-15T03:00:00",
    )
    seed_channel(store, "#a")


def test_every_row_has_a_caption(store):
    seeded(store)
    for name, section in build(store).items():
        for row in section["rows"]:
            assert row.get("caption"), (name, row)


def test_captions_break_at_phone_width(store):
    seeded(store)
    document = statuspage.document(build(store), CONFIG, NOW)["sections"]
    for name, section in document.items():
        for row in section["rows"]:
            assert max(map(len, row["caption"].split())) <= 14, (name, row)
    abbreviation = datetime.now(ZoneInfo("America/Los_Angeles")).tzname()
    captions = [r["caption"] for s in document.values() for r in s["rows"]]
    assert sum(f"local, {abbreviation}" in caption for caption in captions) == 1


def test_no_row_repeats_its_section_title(store):
    seeded(store)
    for name, section in build(store).items():
        assert section["title"] not in [row["label"] for row in section["rows"]], name


def test_no_section_carries_text_nicks_or_masks(store):
    seeded(store)
    store.put_mask("bob", 1, "*!~bob@198.51.100.7")
    put_event(store, "#a", "2027-01-15T07:00:00.000Z", "hello there friend")
    dumped = json.dumps(statuspage.document(build(store), CONFIG, NOW))
    for secret in SECRETS:
        assert secret not in dumped


def test_the_document_adds_an_updated_row_and_the_time_it_is_as_of(store):
    document = statuspage.document(build(store), CONFIG, NOW)
    assert document["as_of"] == iso(NOW)
    presence = document["sections"]["presence"]
    assert values(presence)["Updated"] == "2027-01-15 00:00"
    assert presence["rows"][-1]["label"] == "Updated"
    assert "Updated" not in values(build(store)["presence"])


def test_multi_network_channels_are_labeled_with_network(store):
    from dataclasses import replace

    multi = replace(
        CONFIG,
        networks={
            "efnet": NetworkConfig("efnet", ("camosur",), ("*!*o@h",)),
            "tilde": NetworkConfig("tilde", ("camosur",), ("*!*o@h",)),
        },
    )
    store.put_channel("efnet", "#lobby", {"joined": True})
    store.put_channel("tilde", "#bots", {"joined": True})
    rows = statuspage.build(store, multi, NOW)["channels"]["rows"]
    assert [row["label"] for row in rows] == ["efnet / #lobby", "tilde / #bots"]


def multi_config():
    from dataclasses import replace

    return replace(
        CONFIG,
        networks={
            "efnet": NetworkConfig("efnet", ("camosur",), ("*!*o@h",)),
            "libera": NetworkConfig("libera", ("camosur",), ("*!*o@h",)),
        },
    )


def put_link(store, network="efnet", **fields):
    store.db.put(
        f"NET#{network}",
        "LINK",
        {"connected": True, "since": "2027-01-15T07:00:00.000Z", "error": "", **fields},
    )


def link_rows(sections):
    return [r for r in sections["presence"]["rows"] if "ink" in r["label"]]


def test_no_link_row_before_the_first_write(store):
    assert link_rows(build(store)) == []


def test_one_network_shows_a_link_row_after_the_activity_rows(store):
    put_link(store)
    rows = build(store)["presence"]["rows"]
    assert rows[-1]["label"] == "Link"
    assert rows[-1]["value"] == "connected"
    assert "efnet" in rows[-1]["caption"]


def test_a_down_link_shows_the_time_and_only_the_closing_reason(store):
    put_link(
        store,
        connected=False,
        error="Closing Link: bot[192.0.2.1] (G-lined: test reason)",
    )
    row = link_rows(build(store))[0]
    assert row["value"] == "disconnected since 2027-01-14 23:00"
    assert 'last error: "G-lined: test reason"' in row["caption"]
    assert "192.0.2.1" not in json.dumps(statuspage.document(build(store), CONFIG, NOW))


def test_a_reason_that_is_not_a_closing_link_is_published_whole(store):
    put_link(store, connected=False, error="TimeoutError")
    row = link_rows(build(store))[0]
    assert 'last error: "TimeoutError"' in row["caption"]


def test_a_down_link_without_a_reason_has_no_last_error(store):
    put_link(store, connected=False)
    assert "last error" not in link_rows(build(store))[0]["caption"]


def test_two_networks_get_labeled_rows_and_one_without_a_row_gets_none(store):
    put_link(store, "efnet")
    config = multi_config()
    rows = link_rows(statuspage.build(store, config, NOW))
    assert [r["label"] for r in rows] == ["efnet link"]
    put_link(store, "libera", connected=False, error="OSError")
    rows = link_rows(statuspage.build(store, config, NOW))
    assert [r["label"] for r in rows] == ["efnet link", "libera link"]
    assert rows[1]["value"].startswith("disconnected since")


@pytest.mark.parametrize(
    ("error", "published"),
    [
        ("Closing link: (bot@203.0.113.7) [G-Lined: spam]", "G-Lined: spam"),
        ("Closing Link: bot by irc.test (G-lined (spam))", "G-lined (spam)"),
        ("Closing Link: 198.51.100.1 (K-lined: *@198.51.100.7)", "K-lined: (address)"),
        (
            "Closing Link: bot[2001:db8::1] (Ping timeout: 240 seconds)",
            "Ping timeout: 240 seconds",
        ),
        (
            "[Errno 111] Connect call failed ('203.0.113.5', 6697)",
            "[Errno 111] Connect call failed ('(address)', 6697)",
        ),
    ],
)
def test_published_errors_carry_no_mask_or_address(store, error, published):
    put_link(store, connected=False, error=error)
    assert f'last error: "{published}"' in link_rows(build(store))[0]["caption"]


def test_a_channel_the_relay_left_says_it_waits_for_its_owner(store):
    seed_channel(store, "##Ada|")
    seed_channel(store, "#Lobby")
    store.db.put("NET#efnet", "WAITING", {"channels": ["##ada|"]})
    rows = build(store)["channels"]["rows"]
    assert rows[0]["caption"].startswith("waiting for its owner; ")
    assert "waiting" not in rows[1]["caption"]
