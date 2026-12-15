from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

import camosur.brain.commands  # noqa: F401 - populates command registry
from camosur.brain.commands import run
from camosur.brain.tests.west_marches_support import (
    CAMPAIGN,
    SRD,
    ask,
    away,
    hire,
    open_campaign,
)
from camosur.brain.tests.west_marches_support import GAME_CONFIG as CONFIG
from camosur.brain.west_marches import (
    campaigns,
    expedition,
    guide,
    hexmap,
    sites,
    tools,
)
from camosur.brain.west_marches.characters import Character, build
from camosur.brain.west_marches.commands import TEXT, run_dnd
from camosur.brain.west_marches.store import campaign_store

LA = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 11, 24, 18, 45, tzinfo=LA)


def seed_channel(store, name="#tavern"):
    store.put_channel("efnet", name, {"joined": True})


def test_guide_steps_come_from_registry_and_name_mask_link():
    lines = guide.steps("camosur")
    joined = "\n".join(lines)
    assert "person add / mask add" in joined
    assert "!dnd character new <name> <class> <race...>" in joined
    assert "!dnd board" in joined
    assert "!dnd status" in joined
    assert "!dnd expedition propose <goal...>" in joined
    assert "!dnd expedition join <id>" in joined
    assert "!dnd expedition start [id]" in joined
    assert "!dnd help" in joined


def test_guide_steps_lead_with_the_board_and_status_before_propose():
    lines = guide.steps("camosur")
    at = {
        name: n
        for n, line in enumerate(lines)
        for name in ("!dnd board", "!dnd status", "!dnd expedition propose")
        if line.startswith(name)
    }
    assert at["!dnd board"] < at["!dnd status"] < at["!dnd expedition propose"]
    assert all(len(line.encode()) < 400 for line in lines)


def test_expedition_started_points_at_status_and_the_board():
    exp = expedition.propose("0001", "ada", "Clear the Hollow Shrine", [], policy=TEXT)
    lines = guide.expedition_started(exp, "Oakby", ("Ada",))
    assert "!dnd status" in lines[-1]
    assert "!dnd board" in lines[-1]
    assert all(len(line.encode()) < 400 for line in lines)


def test_expedition_started_names_the_target_when_given_one():
    exp = expedition.propose(
        "0001", "ada", "Clear it", [], target=SITE_HEX, policy=TEXT
    )
    line = (
        "Target: Hollow Shrine at -1,1, 1 hex sw, stage 0/3, bounty 200 xp and 700 cp."
    )
    lines = guide.expedition_started(exp, "Oakby", ("Ada",), line)
    assert lines[1] == line
    assert all(len(x.encode()) < 400 for x in lines)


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


def test_expedition_start_post_names_the_hirelings(store):
    open_campaign(store)
    gs = campaign_store(store)
    assert gs.create_pc(
        CAMPAIGN, "ada", build(SRD, "Mira Vale", "Human", "Fighter").item()
    )
    exp = expedition.propose("", "ada", "Scout the ruins", [], policy=TEXT)
    hire(store, campaigns.create_expedition(gs, CAMPAIGN, exp))
    started = run_dnd(store, CONFIG, NOW, "expedition start", sender="ada")
    assert started.ok, started.lines
    assert "Party: Mira Vale, Bram (hired)." in started.posts[0].lines[0]


def test_owner_dm_campaign_create_queues_paced_channel_announcement():
    from camosur.brain.app import build
    from camosur.brain.store import Store
    from camosur.brain.testing import Clock, FakeBedrock, Feed, deliver, outbox
    from camosur.shared.sqlite import Db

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
    from camosur.brain.app import build
    from camosur.brain.chat.reply import Brief, build_prompt
    from camosur.brain.store import Store
    from camosur.brain.testing import Clock, FakeBedrock
    from camosur.brain.turn.reply import Scene
    from camosur.brain.turn.session import open_session
    from camosur.shared.keys import chan_pk
    from camosur.shared.sqlite import Db

    db = Db()
    clock = Clock(NOW.timestamp())
    store = Store(db, clock)
    seed_channel(store)
    assert run(store, CONFIG, NOW, "campaign create pilot #tavern").ok
    app = build(CONFIG, store, FakeBedrock())
    pk = chan_pk("efnet", "#tavern")

    session = open_session(app, pk, 3600, 50)
    system, _ = build_prompt(session, Scene("#tavern", None, [], []), Brief([], True))
    assert "no expedition is active right now" in system
    assert "!dnd character new" in system

    ask(store, "presence here 1h", NOW)
    assert run_dnd(
        store, CONFIG, NOW, "character new Aldric Fighter Human", sender="alice"
    ).ok
    assert run_dnd(store, CONFIG, NOW, "expedition propose Scout", sender="alice").ok
    assert run_dnd(store, CONFIG, NOW, "expedition start").ok
    session = open_session(app, pk, 3600, 50)
    active_system, _ = build_prompt(
        session, Scene("#tavern", None, [], []), Brief([], True)
    )
    assert "no expedition is active right now" not in active_system


def _store_pc(store, handle, status=None):
    item = build(SRD, handle.title(), "Human", "Fighter").item()
    if status:
        item["status"] = status
    assert campaign_store(store).create_pc(CAMPAIGN, handle, item)


def _propose(store, leader, *joined):
    gs = campaign_store(store)
    exp = expedition.propose(
        "",
        leader,
        "find the tower",
        list(gs.expeditions(CAMPAIGN).values()),
        policy=TEXT,
    )
    for handle in joined:
        exp = expedition.join(exp, handle, [])
    return campaigns.create_expedition(gs, CAMPAIGN, exp)


def _next(store, handle):
    line = guide.next_step(store, CAMPAIGN, handle)
    assert line.startswith("Next: ")
    assert "\n" not in line
    assert len(line.encode()) < 400
    return line


def _commands(line):
    """The runnable `!dnd` commands of a `Next:` line."""
    return [
        p.split(" (")[0]
        for p in line.removeprefix("Next: ").split(" | ")
        if p.startswith("!dnd ")
    ]


def test_next_step_for_an_unknown_hostmask_asks_the_owner_to_register(store):
    open_campaign(store)
    line = _next(store, None)
    assert "ask the owner to register your IRC hostmask" in line


def test_next_step_without_a_character_names_character_new_alone(store):
    open_campaign(store)
    assert _next(store, "ada") == "Next: !dnd character new <name> <class> <race...>"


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


def test_next_step_in_town_with_no_proposal_points_at_the_board_then_proposes(store):
    open_campaign(store)
    _store_pc(store, "ada")
    assert _commands(_next(store, "ada")) == [
        "!dnd board",
        "!dnd expedition propose <goal...>",
    ]


def test_next_step_in_town_joins_a_proposal_or_proposes_one(store):
    open_campaign(store)
    for handle in ("ada", "bob", "cy"):
        _store_pc(store, handle)
    _propose(store, "ada")
    _propose(store, "bob")
    assert _commands(_next(store, "cy")) == [
        "!dnd board",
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


def test_a_finished_expedition_leaves_the_player_in_town(store, clock):
    open_campaign(store)
    exp = away(store, clock.now, party=("ada",))
    gs = campaign_store(store)
    campaigns.save_expedition(gs, CAMPAIGN, expedition.end(exp, clock.now), {})
    assert _commands(_next(store, "ada")) == [
        "!dnd board",
        "!dnd expedition propose <goal...>",
    ]


SITE_HEX = (-1, 1)
SITE_NAME = sites.site(7, *SITE_HEX).name
FAR_HEX = (2, -1)


def _afield(store, clock, hex_=(0, 0), target=None, foes=(), done=False, stages=None):
    """An active expedition at `hex_`; `stages` maps hexes to the stage walked."""
    exp = away(store, clock.now, party=("ada",))
    gs = campaign_store(store)
    for (q, r), stage in (stages or {}).items():
        item = hexmap.hex_item(7, q, r, "2026-11-20", exp.id)
        gs.put_hex(CAMPAIGN, q, r, {**item, "stage": stage})
    moved = replace(exp, hex=hex_, target=target, foes=tuple(foes), done=done)
    assert campaigns.save_expedition(gs, CAMPAIGN, moved, {})
    return moved


def _goblins(count):
    return [tools.spawn("Goblin", n) for n in range(1, count + 1)]


AFIELD = {
    "foes": (
        dict(hex_=SITE_HEX, stages={SITE_HEX: 1}, foes=_goblins(2), target=SITE_HEX),
        ["!dnd attack goblin-1", "!dnd attack goblin-2"],
    ),
    "site": (
        dict(hex_=SITE_HEX, stages={SITE_HEX: 1}, target=SITE_HEX),
        [f"!dnd explore the {SITE_NAME}"],
    ),
    "unvisited site": (
        dict(hex_=SITE_HEX, stages={SITE_HEX: 0}),
        [f"!dnd explore the {SITE_NAME}"],
    ),
    "done": (
        dict(hex_=(1, 0), stages={SITE_HEX: 3}, target=SITE_HEX, done=True),
        ["!dnd expedition end"],
    ),
    "done on the cleared site": (
        dict(hex_=SITE_HEX, stages={SITE_HEX: 3}, target=SITE_HEX, done=True),
        ["!dnd expedition end"],
    ),
    "travel from town": (
        dict(target=FAR_HEX),
        [f"!dnd go {hexmap.direction((0, 0), FAR_HEX)}"],
    ),
    "travel on the way": (
        dict(hex_=(1, 0), stages={(1, 0): 0}, target=FAR_HEX),
        [f"!dnd go {hexmap.direction((1, 0), FAR_HEX)}"],
    ),
    "travel past a cleared site": (
        dict(hex_=SITE_HEX, stages={SITE_HEX: 3}, target=FAR_HEX),
        [f"!dnd go {hexmap.direction(SITE_HEX, FAR_HEX)}"],
    ),
}


@pytest.mark.parametrize("state", AFIELD)
def test_next_step_on_an_expedition_names_what_the_party_can_do(store, clock, state):
    open_campaign(store)
    changes, expected = AFIELD[state]
    _afield(store, clock, **changes)
    line = _next(store, "ada")
    assert _commands(line) == expected


@pytest.mark.parametrize(
    ("status", "expected"),
    [("dying", ["!dnd death save"]), ("stable", ["!dnd expedition end"])],
)
@pytest.mark.parametrize("state", ["foes", "site", "travel from town"])
def test_next_step_never_names_an_action_a_downed_character_cannot_take(
    store, clock, state, status, expected
):
    open_campaign(store)
    _afield(store, clock, **AFIELD[state][0])
    gs = campaign_store(store)
    downed = replace(Character.from_item(gs.pc(CAMPAIGN, "ada")), hp=0, status=status)
    gs.put_pc(CAMPAIGN, "ada", downed.item())
    assert _commands(_next(store, "ada")) == expected


def test_next_step_on_an_expedition_with_no_target_names_travel_and_the_end(
    store, clock
):
    open_campaign(store)
    _afield(store, clock)
    assert _next(store, "ada") == "Next: !dnd go <dir|home> | !dnd expedition end"


def test_every_afield_direction_is_one_the_move_tool_accepts():
    for _, expected in AFIELD.values():
        for command in expected:
            if command.startswith("!dnd go "):
                assert command.removeprefix("!dnd go ") in hexmap.DIRECTIONS


def test_foes_come_before_the_site_and_the_site_before_going_home(store, clock):
    open_campaign(store)
    _afield(
        store,
        clock,
        hex_=SITE_HEX,
        stages={SITE_HEX: 1},
        target=FAR_HEX,
        done=True,
        foes=_goblins(1),
    )
    assert "attack goblin-1" in _next(store, "ada")
    gs = campaign_store(store)
    exp = gs.expedition(CAMPAIGN, "0001")
    campaigns.save_expedition(gs, CAMPAIGN, replace(exp, foes=()), {})
    assert f"explore the {SITE_NAME}" in _next(store, "ada")
    campaigns.save_expedition(gs, CAMPAIGN, replace(exp, foes=(), hex=(1, 0)), {})
    assert "!dnd expedition end" in _next(store, "ada")


def test_status_shows_the_active_expeditions_target_site_and_stage(store, clock):
    open_campaign(store)
    _afield(store, clock, hex_=(1, 0), stages={SITE_HEX: 2}, target=SITE_HEX)
    lines = guide.status(store, CONFIG, CAMPAIGN, "ada", "efnet")
    assert (
        f"Target: {SITE_NAME} at -1,1, 2 hexes w, stage 2/3, bounty 200 xp and 700 cp."
        in lines
    )


def test_status_shows_where_the_party_is_and_which_way_town_lies(store, clock):
    open_campaign(store)
    _afield(store, clock, hex_=(1, 0))
    lines = guide.status(store, CONFIG, CAMPAIGN, "ada", "efnet")
    assert "Party at 1,0, town 1 hex w." in lines


def test_status_has_no_party_line_in_the_town_hex(store, clock):
    open_campaign(store)
    _afield(store, clock)
    assert not any(
        line.startswith("Party at")
        for line in guide.status(store, CONFIG, CAMPAIGN, "ada", "efnet")
    )


def test_status_shows_stage_zero_for_a_target_nobody_has_reached(store, clock):
    open_campaign(store)
    _afield(store, clock, target=FAR_HEX)
    name = sites.site(7, *FAR_HEX).name
    lines = guide.status(store, CONFIG, CAMPAIGN, "ada", "efnet")
    assert (
        f"Target: {name} at 2,-1, 2 hexes e, stage 0/3, bounty 200 xp and 700 cp."
        in lines
    )


def test_status_has_no_target_line_without_a_target_or_an_active_expedition(
    store, clock
):
    open_campaign(store)
    _afield(store, clock)
    assert not any(
        line.startswith("Target:")
        for line in guide.status(store, CONFIG, CAMPAIGN, "ada", "efnet")
    )


def test_a_proposed_contract_has_no_target_line_until_it_starts(store):
    open_campaign(store)
    _store_pc(store, "ada")
    gs = campaign_store(store)
    campaigns.create_expedition(
        gs,
        CAMPAIGN,
        expedition.propose("", "ada", "Clear it", [], target=FAR_HEX, policy=TEXT),
    )
    assert not any(
        line.startswith("Target:")
        for line in guide.status(store, CONFIG, CAMPAIGN, "ada", "efnet")
    )


def test_the_longest_afield_lines_fit_one_irc_line():
    ids = sorted(
        (tools.spawn(name, 4)["id"] for name in SRD.monsters), key=len, reverse=True
    )
    foes = "Next: " + " | ".join(f"!dnd attack {i}" for i in ids[:4])
    site = max(
        (f"{a} {k.title()}" for a in sites.ADJECTIVES for k in hexmap.FEATURES),
        key=len,
    )
    lines = [
        foes,
        f"Next: !dnd explore the {site}",
        f"Target: {site} at -99,-99, 99 hexes nw, stage 3/3, bounty 99999 xp and 99999 cp.",
        f"Your last expedition: {expedition.summary(SRD, replace(expedition.propose('0001', 'ada', 'x' * expedition.GOAL_MAX, [], policy=TEXT), party=('a',) * 60, target=(9, 9), done=True, xp=99999))} Returned 2026-11-20.",
    ]
    assert all(len(line.encode()) < 400 for line in lines)


def test_following_the_travel_direction_reaches_any_target_in_its_distance(
    store, clock
):
    open_campaign(store)
    exp = _afield(store, clock, target=(0, 0))
    gs = campaign_store(store)
    for q in range(-6, 7):
        for r in range(-6, 7):
            target = (q, r)
            if not 0 < hexmap.distance(target) <= 6:
                continue
            here, steps = (0, 0), 0
            while here != target:
                campaigns.save_expedition(
                    gs,
                    CAMPAIGN,
                    replace(gs.expedition(CAMPAIGN, exp.id), hex=here, target=target),
                    {},
                )
                heading = _commands(_next(store, "ada"))[0].removeprefix("!dnd go ")
                dq, dr = hexmap.DIRECTIONS[heading]
                here, steps = (here[0] + dq, here[1] + dr), steps + 1
            assert steps == hexmap.distance(target)
