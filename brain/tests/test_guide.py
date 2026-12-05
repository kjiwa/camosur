from datetime import datetime
from zoneinfo import ZoneInfo

import brain.commands  # noqa: F401 - populates command registry
from brain.commands import run
from brain.tests.commands_support import CONFIG, ask
from brain.tests.west_marches_support import CAMPAIGN, SRD, away, open_campaign
from brain.west_marches import expedition, guide
from brain.west_marches.characters import build
from brain.west_marches.commands import run_dnd
from brain.west_marches.store import campaign_store

LA = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 11, 24, 18, 45, tzinfo=LA)


def seed_channel(store, name="#tavern"):
    store.put_channel("efnet", name, {"joined": True})


def test_guide_steps_come_from_registry_and_name_mask_link():
    lines = guide.steps("camosur")
    joined = "\n".join(lines)
    assert "person add / mask add" in joined
    assert "!dnd character new <name> <class> <race...>" in joined
    assert "!dnd expedition propose <goal...>" in joined
    assert "!dnd expedition join <id>" in joined
    assert "!dnd expedition start [id]" in joined
    assert "!dnd help" in joined


def test_campaign_create_announces_and_list_show_delete_manage_closed(store):
    seed_channel(store)

    created = run(store, CONFIG, NOW, "campaign create pilot #tavern")
    assert created.ok
    assert "; announced in #tavern" in created.lines[0]
    assert len(created.posts) == 1
    assert created.posts[0].target == "#tavern"
    assert created.posts[0].activity == "west_marches"
    assert any("!dnd character new" in line for line in created.posts[0].lines)

    assert ask(store, "campaign close pilot", NOW) == [
        "closed campaign pilot on #tavern"
    ]
    assert ask(store, "campaign list", NOW) == ["pilot: closed 2026-11-24, was #tavern"]
    shown = ask(store, "campaign show pilot", NOW)
    assert "pilot (closed 2026-11-24): #tavern" in shown[0]
    assert "characters: 0, expeditions: 0, journal entries: 0" == shown[1]

    exists = ask(store, "campaign create pilot #tavern", NOW)
    assert "campaign delete pilot" in exists[0]

    assert ask(store, "campaign delete pilot", NOW) == ["deleted campaign pilot"]
    assert ask(store, "campaign list", NOW) == ["no campaigns"]
    recreated = run(store, CONFIG, NOW, "campaign create pilot #tavern")
    assert recreated.ok


def test_campaign_delete_refuses_open_campaign(store):
    seed_channel(store)
    run(store, CONFIG, NOW, "campaign create pilot #tavern")
    assert ask(store, "campaign delete pilot", NOW) == [
        'campaign "pilot" is still open; run "campaign close pilot" first'
    ]


def test_expedition_start_posts_to_campaign_channel(store):
    seed_channel(store)
    run(store, CONFIG, NOW, "campaign create pilot #tavern")
    ask(store, "presence here 1h", NOW)
    assert run_dnd(
        store, CONFIG, NOW, "character new Aldric Fighter Human", sender="alice"
    ).ok
    assert run_dnd(
        store, CONFIG, NOW, "expedition propose Scout the ruins", sender="alice"
    ).ok
    started = run_dnd(store, CONFIG, NOW, "expedition start")
    assert started.ok
    assert started.lines == ["expedition 0001 started"]
    assert len(started.posts) == 1
    assert "Party: Aldric." in started.posts[0].lines[0]
    assert "alice" not in started.posts[0].lines[0]
    assert started.posts[0].target == "#tavern"
    assert started.posts[0].activity == "west_marches"
    assert "Expedition 0001 sets out from" in started.posts[0].lines[0]
    assert "Scout the ruins" in started.posts[0].lines[0]
    assert "Party: Aldric" in started.posts[0].lines[0]


def test_owner_dm_campaign_create_queues_paced_channel_announcement():
    from brain.app import build
    from brain.store import Store
    from brain.tests.conftest import Clock
    from brain.tests.test_handler import FakeBedrock, Feed, deliver, outbox
    from shared.sqlite import Db

    db = Db()
    clock = Clock(NOW.timestamp())
    store = Store(db, clock)
    seed_channel(store)
    app = build(CONFIG, store, FakeBedrock())
    feed = Feed(db, clock)

    dm_pk = "PRIV#efnet#erin"
    deliver(
        app,
        feed.line(
            dm_pk,
            "erin!~erin@2001:db8:754:3c00::1",
            "campaign create pilot #tavern",
        ),
    )

    queued = outbox(db)
    notices = [i for i in queued if i["target"] == "erin" and i["kind"] == "notice"]
    posts = [i for i in queued if i["target"] == "#tavern" and i["kind"] == "say"]
    assert any("announced in #tavern" in i["text"] for i in notices)
    assert posts
    assert any("!dnd character new" in i["text"] for i in posts)


def test_chat_prompt_includes_table_note_when_campaign_is_idle_and_omits_when_active():
    from brain.app import build
    from brain.chat.reply import build_prompt
    from brain.store import Store
    from brain.tests.conftest import Clock
    from brain.tests.test_handler import FakeBedrock
    from brain.turn.session import open_session
    from shared.keys import chan_pk
    from shared.sqlite import Db

    db = Db()
    clock = Clock(NOW.timestamp())
    store = Store(db, clock)
    seed_channel(store)
    assert run(store, CONFIG, NOW, "campaign create pilot #tavern").ok
    app = build(CONFIG, store, FakeBedrock())
    pk = chan_pk("efnet", "#tavern")

    session = open_session(app, pk, 3600, 50)
    system, _ = build_prompt(session, [], [], "#tavern", [], True, None, "")
    assert "no expedition is active right now" in system
    assert "!dnd character new" in system

    ask(store, "presence here 1h", NOW)
    assert run_dnd(
        store, CONFIG, NOW, "character new Aldric Fighter Human", sender="alice"
    ).ok
    assert run_dnd(store, CONFIG, NOW, "expedition propose Scout", sender="alice").ok
    assert run_dnd(store, CONFIG, NOW, "expedition start").ok
    session = open_session(app, pk, 3600, 50)
    active_system, _ = build_prompt(session, [], [], "#tavern", [], True, None, "")
    assert "no expedition is active right now" not in active_system


def _store_pc(store, handle, status=None):
    item = build(SRD, handle.title(), "Human", "Fighter").item()
    if status:
        item["status"] = status
    assert campaign_store(store).create_pc(CAMPAIGN, handle, item)


def _propose(store, leader, *joined):
    gs = campaign_store(store)
    exp = expedition.propose(
        "", leader, "find the tower", list(gs.expeditions(CAMPAIGN).values())
    )
    for handle in joined:
        exp = expedition.join(exp, handle, [])
    return gs.create_expedition(CAMPAIGN, exp)


def _next(store, handle):
    line = guide.next_step(store, CAMPAIGN, handle)
    assert line.startswith("Next: ")
    assert "\n" not in line
    assert len(line.encode()) < 400
    return line


def _commands(line):
    """The runnable `!dnd` commands of a `Next:` line."""
    return [
        p for p in line.removeprefix("Next: ").split(" | ") if p.startswith("!dnd ")
    ]


def test_next_step_for_an_unknown_hostmask_asks_the_owner_to_register(store):
    open_campaign(store)
    line = _next(store, None)
    assert "ask the owner to register your IRC hostmask" in line


def test_next_step_without_a_character_names_character_new_with_its_choices(store):
    open_campaign(store)
    line = _next(store, "ada")
    assert "!dnd character new <name> <class> <race...>" in line
    assert "Fighter, Rogue, Cleric or Wizard" in line
    assert "Lightfoot Halfling" in line


def test_next_step_for_a_dead_character_in_town_is_the_no_character_line(store):
    open_campaign(store)
    _store_pc(store, "ada", status="dead")
    assert guide.next_step(store, CAMPAIGN, "ada") == guide.next_step(
        store, CAMPAIGN, "zed"
    )


def test_next_step_for_a_dead_character_in_an_expedition_leaves_then_starts_over(
    store, clock
):
    open_campaign(store)
    away(store, clock.now, party=("ada", "bob"))
    gs = campaign_store(store)
    gs.put_pc(CAMPAIGN, "ada", {**gs.pc(CAMPAIGN, "ada"), "status": "dead"})
    assert _next(store, "ada") == (
        "Next: !dnd expedition leave | then !dnd character new <name> <class> <race...>"
    )


def test_next_step_in_town_with_no_proposal_proposes(store):
    open_campaign(store)
    _store_pc(store, "ada")
    assert _commands(_next(store, "ada")) == ["!dnd expedition propose <goal...>"]


def test_next_step_in_town_joins_a_proposal_or_proposes_one(store):
    open_campaign(store)
    for handle in ("ada", "bob", "cy"):
        _store_pc(store, handle)
    _propose(store, "ada")
    _propose(store, "bob")
    assert _commands(_next(store, "cy")) == [
        "!dnd expedition join 1",
        "!dnd expedition join 2",
        "!dnd expedition propose <goal...>",
    ]


def test_next_step_for_a_member_waits_for_the_leader_by_character_name(store):
    open_campaign(store)
    for handle in ("ada", "bob"):
        _store_pc(store, handle)
    _propose(store, "ada", "bob")
    assert _next(store, "bob") == (
        "Next: wait for Ada to run !dnd expedition start | !dnd expedition leave"
    )


def test_next_step_for_a_member_whose_leader_has_no_character_says_the_leader(store):
    open_campaign(store)
    _store_pc(store, "bob")
    _propose(store, "ghost", "bob")
    assert _next(store, "bob") == (
        "Next: wait for the leader to run !dnd expedition start | !dnd expedition leave"
    )


def test_next_step_for_the_leader_starts_or_leaves(store):
    open_campaign(store)
    _store_pc(store, "ada")
    _propose(store, "ada")
    assert _next(store, "ada") == (
        "Next: !dnd expedition start | !dnd expedition leave"
    )


def test_next_step_on_an_active_expedition_says_to_act(store, clock):
    open_campaign(store)
    away(store, clock.now, party=("ada",))
    line = _next(store, "ada")
    assert "!dnd followed by what you do" in line
    assert "!dnd look around" in line


def test_a_finished_expedition_leaves_the_player_in_town(store, clock):
    open_campaign(store)
    exp = away(store, clock.now, party=("ada",))
    gs = campaign_store(store)
    gs.save_expedition(CAMPAIGN, expedition.end(exp, clock.now), {})
    assert _commands(_next(store, "ada")) == ["!dnd expedition propose <goal...>"]
