import re
import uuid
from dataclasses import replace

import pytest
from margrave import expedition, hexmap, journal, sites
from margrave.characters import ALIVE, DYING, Character

from camosur.brain.commands.registry import PLAYER, listed
from camosur.brain.llm import OFFLINE
from camosur.brain.testing import CONFIG, LOCAL, ask
from camosur.brain.west_marches import guide
from camosur.brain.west_marches.commands import (
    DND_REGISTRY,
    GUEST,
    TEXT,
    register_channel_commands,
    run_dnd,
)
from camosur.brain.west_marches.store import campaign_store
from camosur.brain.west_marches.tests.support import (
    CAMPAIGN,
    discover_hex,
    open_campaign,
    put,
)

register_channel_commands()

PLAY_COMMANDS = (
    "go",
    "flee",
    "explore",
    "attack",
    "cast",
    "short rest",
    "long rest",
    "death save",
)
CAMPAIGN_NOUNS = (
    "status",
    "character",
    "expedition",
    "map",
    "journal",
    "town",
    "board",
)
PLAYER_NOUNS = (*(c.split()[0] for c in PLAY_COMMANDS), *CAMPAIGN_NOUNS)
LISTED = [
    "Play:",
    *(f"  {c}" for c in PLAY_COMMANDS),
    "Campaign:",
    *(f"  {n}" for n in CAMPAIGN_NOUNS),
]


def as_(store, handle, text):
    return run_dnd(store, CONFIG, LOCAL, text, sender=handle).lines


def arrive(store):
    ask(store, "presence here 1h")


def sheet(store, handle):
    return Character.from_item(campaign_store(store).pc(CAMPAIGN, handle))


def roster(store, *handles):
    open_campaign(store)
    for handle in handles:
        assert as_(store, handle, f"character new {handle.title()} Fighter Human")[
            0
        ].startswith("created")


def party(store, *handles, goal="find the tower"):
    roster(store, *handles)
    lead, *rest = handles
    as_(store, lead, f"expedition propose {goal}")
    for handle in rest:
        as_(store, handle, "expedition join 1")
    arrive(store)
    return campaign_store(store).expedition(CAMPAIGN, "0001")


def started(store, *handles):
    party(store, *handles)
    assert run_dnd(store, CONFIG, LOCAL, "expedition start").lines == [
        "expedition 0001 started"
    ]
    return campaign_store(store).expedition(CAMPAIGN, "0001")


def test_a_players_help_lists_only_player_nouns_each_within_one_line(store):
    lines = as_(store, "ada", "help")
    assert [line.partition(": ")[0] for line in lines[:-2]] == LISTED
    assert lines[-2] == '"!dnd help <noun>" shows its commands'
    assert (
        lines[-1]
        == 'during an expedition, "!dnd" followed by what you do plays in character'
    )
    assert not any("!dnd <" in line for line in lines)
    for noun in (*PLAYER_NOUNS, "help"):
        for line in as_(store, "ada", f"help {noun}"):
            assert len(line.encode()) < 400
    assert as_(store, "ada", "help person") == [
        'no command "person"; "!dnd help" lists nouns'
    ]
    assert as_(store, "ada", "help help") == [
        "!dnd help [noun]: list nouns, or one noun's commands"
    ]


@pytest.mark.parametrize(
    "command", ["go", "flee", "death save", "short rest", "long rest"]
)
def test_help_lists_each_play_command_by_the_words_a_player_types(store, command):
    lines = as_(store, "ada", "help")
    play = lines[lines.index("Play:") : lines.index("Campaign:")]
    assert any(line.startswith(f"  {command}: ") for line in play)


def test_offline_help_ends_with_the_senders_next_step(store):
    offline = replace(
        CONFIG, routes={"banter": replace(CONFIG.routes["banter"], model_id=OFFLINE)}
    )
    assert run_dnd(store, offline, LOCAL, "help").lines[-1] == guide.OFFLINE_NOTE
    open_campaign(store)
    footer = run_dnd(store, offline, LOCAL, "help", sender="ada").lines[-1]
    assert footer == guide.next_step(store, CAMPAIGN, "ada", offline=True)


def test_the_owners_help_lists_the_player_nouns(store):
    lines = run_dnd(store, CONFIG, LOCAL, "help").lines
    assert [line.partition(": ")[0] for line in lines[:-2]] == LISTED
    exp_help = run_dnd(store, CONFIG, LOCAL, "help expedition").lines
    assert any(
        line == "!dnd expedition start [id]: start a proposed expedition"
        for line in exp_help
    )
    assert (
        run_dnd(store, CONFIG, LOCAL, "help character")
        .lines[0]
        .startswith("!dnd character ")
    )
    assert run_dnd(store, CONFIG, LOCAL, "character").lines == ["no open campaigns"]


def test_a_player_cannot_run_an_owner_noun(store):
    assert as_(store, "ada", "person list") == [
        'no command "person"; "!dnd help" lists nouns'
    ]
    assert as_(store, "ada", "campaign create a #b") == [
        'no command "campaign"; "!dnd help" lists nouns'
    ]


def test_only_player_commands_are_listed_for_the_player_audience():
    nouns = {c.noun for c in DND_REGISTRY.commands if listed(c, PLAYER)}
    assert nouns == {*PLAYER_NOUNS, "help"}


def test_campaign_of_names_what_is_missing(store):
    assert as_(store, "ada", "character") == ["no open campaigns"]
    open_campaign(store)
    assert as_(store, "ada", "expedition propose find the tower") == [
        'you have no character; "!dnd character new <name> <class> <race...>" makes one'
    ]
    assert as_(store, "ada", "expedition") == ["no open expeditions"]


def test_campaign_of_with_two_open_campaigns_asks_for_one(store):
    open_campaign(store)
    store.put_channel("efnet", "#east", {"joined": True})
    assert campaign_store(store).create_campaign(
        "east", "efnet##east", "2026-11-20", 3, "Elford"
    )
    assert as_(store, "ada", "character new Ada Fighter Human") == [
        "2 open campaigns (east, west); ask the owner to close one"
    ]


def test_character_new_builds_and_character_shows_the_sheet(store):
    open_campaign(store)
    (line,) = as_(store, "ada", "character new Ada Fighter Hill Dwarf")
    assert (
        line
        == 'created Ada, Hill Dwarf Fighter, in west; "!dnd character" shows the sheet'
    )
    assert campaign_store(store).pc_campaigns("ada") == [CAMPAIGN]
    lines = as_(store, "ada", "character")
    assert lines[0].startswith("Ada, Hill Dwarf Fighter 1")
    assert any(line.startswith("hp ") for line in lines)
    assert any(line.startswith("gear: ") for line in lines)
    assert as_(store, "ada", "character show") == lines
    assert all(len(line.encode()) < 400 for line in lines)


def test_character_new_refusals(store):
    open_campaign(store)
    as_(store, "ada", "character new Ada Fighter Human")
    assert as_(store, "ada", "character new Ada2 Fighter Human") == [
        'you already have a character in west; "!dnd character" shows it'
    ]
    assert as_(store, "bob", "character new Bob Bard Human")[0].startswith(
        "unknown class"
    )
    assert as_(store, "bob", "character new Bob Fighter Gnome")[0].startswith(
        "unknown race"
    )
    assert as_(store, "bob", "character new bob@example.com Fighter Human") == [
        "a name is 1 to 24 letters, digits, ' or -"
    ]
    assert as_(store, "bob", "character new Bob") == [
        "usage: !dnd character new <name> <class> <race...>"
    ]


def _kill(store, handle):
    gs = campaign_store(store)
    gs.put_pc(CAMPAIGN, handle, replace(sheet(store, handle), status="dead").item())


def test_a_dead_character_in_town_is_replaced_by_character_new(store):
    roster(store, "ada")
    _kill(store, "ada")
    (line,) = as_(store, "ada", "character new Bea Rogue Human")
    assert line.startswith("created Bea, Human Rogue")
    pc = sheet(store, "ada")
    assert (pc.name, pc.status, pc.expedition) == ("Bea", "alive", None)
    assert campaign_store(store).pc_campaigns("ada") == [CAMPAIGN]


def test_a_dead_character_in_an_open_expedition_must_leave_it_first(store):
    started(store, "ada", "bob")
    _kill(store, "ada")
    refusal = [
        'Ada is dead and still in expedition 0001; "!dnd expedition leave" first'
    ]
    assert as_(store, "ada", "character new Bea Rogue Human") == refusal
    assert sheet(store, "ada").name == "Ada"
    assert as_(store, "ada", "expedition leave") == [
        "Ada left expedition 0001 and is back in town with no xp from it"
    ]
    exp = campaign_store(store).expedition(CAMPAIGN, "0001")
    assert (exp.status, exp.party) == (expedition.ACTIVE, ("bob",))
    assert as_(store, "ada", "character new Bea Rogue Human")[0].startswith(
        "created Bea"
    )


def test_a_dead_character_in_a_proposed_expedition_must_leave_it_first(store):
    party(store, "ada", "bob")
    _kill(store, "ada")
    assert as_(store, "ada", "character new Bea Rogue Human") == [
        'Ada is dead and still in expedition 0001; "!dnd expedition leave" first'
    ]


def test_character_new_takes_any_case_for_class_and_race(store):
    open_campaign(store)
    assert as_(store, "ada", "character new Ada fighter hill dwarf")[0].startswith(
        "created Ada, Hill Dwarf Fighter"
    )


def test_expedition_list_propose_join(store):
    roster(store, "ada", "bob")
    assert as_(store, "ada", "expedition") == ["no open expeditions"]
    assert as_(store, "ada", "expedition propose find the tower") == [
        'proposed expedition 0001: find the tower; others "!dnd expedition join 1"'
    ]
    assert as_(store, "bob", "expedition join 1") == ["Bob joined expedition 0001"]
    assert as_(store, "ada", "expedition list") == [
        "0001: find the tower [proposed] Ada, Bob"
    ]
    assert campaign_store(store).expedition(CAMPAIGN, "0001").party == ("ada", "bob")


def test_expedition_refusals(store):
    roster(store, "ada", "bob")
    as_(store, "ada", "expedition propose find the tower")
    assert as_(store, "ada", "expedition propose again") == [
        "Ada is already in expedition 0001"
    ]
    assert as_(store, "bob", "expedition join 9") == [
        'no expedition 9; "!dnd expedition list" shows them'
    ]
    assert as_(store, "bob", "expedition join x") == ['bad id "x"; ids are numbers']
    assert as_(store, "bob", "expedition propose mail me at a@b.co") == [
        "a goal cannot carry a personal identifier"
    ]
    assert as_(store, "ada", "expedition join 1") == [
        "Ada is already in expedition 0001"
    ]


def test_propose_without_a_character_names_character_new(store):
    open_campaign(store)
    assert "character new" in as_(store, "zed", "expedition propose x")[0]
    assert "character new" in as_(store, "zed", "expedition join 1")[0]


NOT_ALLOWED_TO_START = "only the owner or the expedition's leader can start it"


def test_start_marks_party_away(store):
    party(store, "ada", "bob")
    assert as_(store, "bob", "expedition start") == [NOT_ALLOWED_TO_START]
    assert run_dnd(store, CONFIG, LOCAL, "expedition start").lines == [
        "expedition 0001 started"
    ]
    exp = campaign_store(store).expedition(CAMPAIGN, "0001")
    assert exp.status == expedition.ACTIVE
    assert exp.started is not None
    assert sheet(store, "ada").expedition == "0001"
    assert as_(store, "ada", "expedition list") == [
        "0001: find the tower [active] Ada, Bob"
    ]


def test_the_leader_starts_their_own_expedition_and_the_owner_any(store):
    roster(store, "ada", "bob", "cy")
    arrive(store)
    as_(store, "ada", "expedition propose a")
    as_(store, "bob", "expedition propose b")
    assert as_(store, "ada", "expedition start 2") == [NOT_ALLOWED_TO_START]
    assert as_(store, "cy", "expedition start 1") == [NOT_ALLOWED_TO_START]
    assert as_(store, "cy", "expedition start") == [
        'multiple proposed expeditions; use "!dnd expedition start <id>"'
    ]
    assert as_(store, "bob", "expedition start") == ["expedition 0002 started"]
    assert sheet(store, "bob").expedition == "0002"
    assert as_(store, "ada", "expedition start") == [
        'expedition 0002 is active; "!dnd expedition list" shows it'
    ]
    assert run_dnd(store, CONFIG, LOCAL, "expedition end").ok
    assert run_dnd(store, CONFIG, LOCAL, "expedition start 1").lines == [
        "expedition 0001 started"
    ]


def test_a_bystander_cannot_start_the_only_proposal(store):
    party(store, "ada", "bob")
    as_(store, "cy", "character new Cy Fighter Human")
    assert as_(store, "cy", "expedition start") == [NOT_ALLOWED_TO_START]
    assert as_(store, "ada", "expedition start") == ["expedition 0001 started"]


def test_start_succeeds_while_camosur_is_away(store):
    party(store, "ada")
    ask(store, "presence away")
    assert run_dnd(store, CONFIG, LOCAL, "expedition start").lines == [
        "expedition 0001 started"
    ]
    assert (
        campaign_store(store).expedition(CAMPAIGN, "0001").status == expedition.ACTIVE
    )


def test_start_refusals_and_id_selection(store):
    roster(store, "ada", "bob")
    arrive(store)
    assert run_dnd(store, CONFIG, LOCAL, "expedition start").lines == [
        'no proposed expeditions; "!dnd expedition propose <goal...>" makes one'
    ]
    as_(store, "ada", "expedition propose a")
    as_(store, "bob", "expedition propose b")
    assert run_dnd(store, CONFIG, LOCAL, "expedition start").lines == [
        'multiple proposed expeditions; use "!dnd expedition start <id>"'
    ]
    assert run_dnd(store, CONFIG, LOCAL, "expedition start 1").lines == [
        "expedition 0001 started"
    ]
    assert run_dnd(store, CONFIG, LOCAL, "expedition start 2").lines == [
        'expedition 0001 is active; "!dnd expedition list" shows it'
    ]


def test_leave_before_start_just_leaves(store):
    party(store, "ada", "bob")
    assert as_(store, "ada", "expedition leave") == ["Ada left expedition 0001"]
    exp = campaign_store(store).expedition(CAMPAIGN, "0001")
    assert (exp.party, exp.leader, exp.status) == (("bob",), "bob", expedition.PROPOSED)
    assert as_(store, "bob", "expedition leave") == ["Bob left expedition 0001"]
    assert campaign_store(store).expedition(CAMPAIGN, "0001").status == expedition.DONE
    assert as_(store, "bob", "expedition leave") == [
        'you are in no expedition; "!dnd expedition propose <goal...>" makes one'
    ]


def test_leave_after_start_returns_to_town_with_no_xp_and_the_rest_play_on(store):
    started(store, "ada", "bob")
    put(
        campaign_store(store),
        CAMPAIGN,
        replace(campaign_store(store).expedition(CAMPAIGN, "0001"), xp=300),
    )
    assert as_(store, "ada", "expedition leave") == [
        "Ada left expedition 0001 and is back in town with no xp from it"
    ]
    ada = sheet(store, "ada")
    assert (ada.expedition, ada.xp) == (None, 0)
    exp = campaign_store(store).expedition(CAMPAIGN, "0001")
    assert (exp.status, exp.party, exp.leader) == (expedition.ACTIVE, ("bob",), "bob")
    assert sheet(store, "bob").expedition == "0001"


def test_the_last_member_leaving_brings_the_expedition_home(store):
    started(store, "ada")
    as_(store, "ada", "expedition leave")
    exp = campaign_store(store).expedition(CAMPAIGN, "0001")
    assert exp.status == expedition.DONE
    assert (sheet(store, "ada").expedition, sheet(store, "ada").xp) == (None, 0)
    (entry,) = campaign_store(store).journal(CAMPAIGN, 5)
    assert entry["author"] == "camosur"


@pytest.mark.parametrize("party", [("ada",), ("ada", "bob")])
def test_a_dying_member_who_leaves_wakes_with_1_hp(store, party):
    started(store, *party)
    put(
        campaign_store(store),
        CAMPAIGN,
        campaign_store(store).expedition(CAMPAIGN, "0001"),
        {"ada": replace(sheet(store, "ada"), status=DYING, hp=0)},
    )

    as_(store, "ada", "expedition leave")

    ada = sheet(store, "ada")
    assert (ada.status, ada.hp, ada.expedition) == (ALIVE, 1, None)


def test_end_brings_the_party_home_by_any_member(store):
    started(store, "ada", "bob")
    reply = as_(store, "bob", "expedition end")
    saved = campaign_store(store).expedition(CAMPAIGN, "0001")
    assert saved.status == expedition.DONE
    assert reply == [
        "expedition 0001 ended; the party is back in town",
        expedition.summary(saved),
    ]
    assert sheet(store, "ada").expedition is None
    assert [e["author"] for e in campaign_store(store).journal(CAMPAIGN, 5)] == [
        "camosur"
    ]
    assert as_(store, "bob", "expedition end") == [
        'you are in no active expedition; "!dnd expedition list" shows them'
    ]


def pause(store):
    gs = campaign_store(store)
    exp = gs.expedition(CAMPAIGN, "0001")
    put(gs, CAMPAIGN, replace(exp, paused=True))
    assert gs.expedition(CAMPAIGN, "0001").paused


def test_a_member_can_leave_a_paused_expedition(store):
    started(store, "ada", "bob")
    pause(store)
    assert as_(store, "ada", "expedition leave") == [
        "Ada left expedition 0001 and is back in town with no xp from it"
    ]
    exp = campaign_store(store).expedition(CAMPAIGN, "0001")
    assert (exp.status, exp.party) == (expedition.ACTIVE, ("bob",))


def test_a_member_can_end_a_paused_expedition(store):
    started(store, "ada", "bob")
    pause(store)
    assert as_(store, "bob", "expedition end")[0] == (
        "expedition 0001 ended; the party is back in town"
    )
    assert campaign_store(store).expedition(CAMPAIGN, "0001").status == expedition.DONE
    assert sheet(store, "ada").expedition is None


def test_the_owner_ends_the_active_expedition_while_in_a_proposed_one(store):
    started(store, "ada", "bob")
    as_(store, "erin", "character new Erin Fighter Human")
    assert as_(store, "erin", "expedition propose elsewhere")[0].startswith("proposed")
    reply = as_(store, "erin", "expedition end")
    assert reply[0] == "expedition 0001 ended; the party is back in town"
    assert campaign_store(store).expedition(CAMPAIGN, "0001").status == expedition.DONE


def test_the_owner_can_end_a_paused_expedition(store):
    started(store, "ada", "bob")
    pause(store)
    assert run_dnd(store, CONFIG, LOCAL, "expedition end").lines[0] == (
        "expedition 0001 ended; the party is back in town"
    )
    assert campaign_store(store).expedition(CAMPAIGN, "0001").status == expedition.DONE


def test_status_says_a_paused_expedition_is_paused(store):
    started(store, "ada", "bob")
    pause(store)
    assert as_(store, "bob", "status")[1] == (
        "Bob: level 1 Human Fighter, hp 12/12, 0 xp, "
        "on expedition 1 (find the tower), paused."
    )


def test_end_refuses_an_expedition_that_has_not_started(store):
    party(store, "ada")
    assert as_(store, "ada", "expedition end") == [
        'expedition 0001 has not started; "!dnd expedition leave" leaves it'
    ]


def test_map_summarizes_around_the_town_without_grid(store):
    roster(store, "ada")
    lines = as_(store, "ada", "map")
    assert len(lines) == 2
    assert lines[0].startswith("At ") and "0 hexes explored." in lines[0]
    assert lines[1].startswith("Around: ") and "(- unexplored)" in lines[1]
    assert all(len(line.encode()) < 400 for line in lines)


def test_map_shows_the_party_on_expedition(store):
    exp = started(store, "ada")
    discover_hex(campaign_store(store), CAMPAIGN, 1, 0, {"terrain": "F", "feature": ""})
    put(
        campaign_store(store),
        CAMPAIGN,
        replace(exp, hex=(1, 0)),
    )
    lines = as_(store, "ada", "map")
    assert lines[0] == "Party at 1,0: forest, ring 1; town 1 hex w. 1 hex explored."
    assert "w town" in lines[1]


def test_map_appends_url_when_configured(store):
    from dataclasses import replace

    from camosur.brain.config import Pages

    roster(store, "ada")
    cfg = replace(CONFIG, pages=Pages(url="https://example.com"))
    run_dnd(store, cfg, LOCAL, "character new Brom fighter human")
    lines = run_dnd(store, cfg, LOCAL, "map").lines
    assert len(lines) == 3
    assert (
        lines[2]
        == f"Map: https://example.com/map/{CONFIG.default_network}/{CAMPAIGN}/map.html"
    )


def test_journal_shows_the_last_five_and_add_appends(store):
    roster(store, "ada")
    assert as_(store, "ada", "journal") == ["the journal is empty"]
    for i in range(7):
        campaign_store(store).add_journal(
            CAMPAIGN,
            1_700_000_000.0 + i,
            {"author": "camosur", "text": f"entry {i}", "expedition": None},
        )
    lines = as_(store, "ada", "journal")
    assert [line.partition(": ")[2] for line in lines] == [
        f"entry {i}" for i in (6, 5, 4, 3, 2)
    ]
    assert as_(store, "ada", "journal add we found a well") == ["added to the journal"]
    assert as_(store, "ada", "journal")[0].endswith("Ada: we found a well")


def test_journal_add_records_the_open_expedition_and_refuses_identifiers(store):
    started(store, "ada")
    as_(store, "ada", "journal add on the road")
    assert campaign_store(store).journal(CAMPAIGN, 1)[0]["expedition"] == "0001"
    assert as_(store, "ada", "journal add write me at ada@example.com") == [
        "journal text carries a personal identifier"
    ]
    assert as_(store, "ada", "journal add " + "x" * 301)[0].startswith(
        "journal text is over"
    )
    assert len(campaign_store(store).journal(CAMPAIGN, 5)) == 1


def test_town_shows_name_services_and_rumors(store):
    roster(store, "ada")
    lines = as_(store, "ada", "town")
    assert lines[0].startswith("Oakby: inn 50 cp, temple 500 cp")
    assert as_(store, "ada", "town show") == lines
    assert len(lines) > 1
    assert all(len(line.encode()) < 400 for line in lines)


def test_inn_temple_buy_and_sell(store):
    roster(store, "ada")
    assert as_(store, "ada", "town inn") == [
        "Ada rests at the inn for 50 cp; 950 cp left"
    ]
    assert as_(store, "ada", "town temple") == [
        "Ada is healed at the temple for 500 cp; 450 cp left"
    ]
    (bought,) = as_(store, "ada", "town buy dagger")
    assert bought == "Ada buys Dagger for 200 cp; 250 cp left"
    assert sheet(store, "ada").gear["Dagger"] >= 1
    (sold,) = as_(store, "ada", "town sell dagger")
    assert sold == "Ada sells Dagger for 100 cp; 350 cp left"


def test_town_refusals(store):
    roster(store, "ada")
    assert as_(store, "ada", "town buy unobtainium") == [
        "nothing in town sells unobtainium"
    ]
    assert as_(store, "ada", "town sell Longbow") == ["Ada does not carry 1 of Longbow"]
    campaign_store(store).put_pc(
        CAMPAIGN, "ada", {**campaign_store(store).pc(CAMPAIGN, "ada"), "money": 3}
    )
    assert as_(store, "ada", "town inn") == ["Ada cannot afford 50 cp"]
    assert as_(store, "ada", "town buy") == ["usage: !dnd town buy <item...>"]


def test_town_is_refused_on_an_active_expedition(store):
    started(store, "ada")
    for verb in ("", "inn", "temple", "buy dagger", "sell dagger"):
        assert as_(store, "ada", f"town {verb}".strip()) == [
            "Ada is on expedition 0001; the town waits until the party returns"
        ]


def test_every_player_reply_fits_one_line(store):
    started(store, "ada", "bob")
    texts = [
        "character",
        "map",
        "journal",
        "town",
        "board",
        "expedition",
        "help",
        "town inn",
    ]
    for text in texts:
        for line in as_(store, "bob", text):
            assert line.isascii()
            assert 0 < len(line.encode()) < 400


def holders(db, handle):
    """The campaign items whose key or body names the handle."""
    rows = db.conn.execute(
        "SELECT pk, sk, body FROM items WHERE pk LIKE 'CAMPAIGN#%'"
    ).fetchall()
    # A journal key ends in random hex, which can spell a handle.
    return [
        (pk, sk)
        for pk, sk, body in rows
        if handle in f"{re.sub('#[0-9a-f]{8}$', '', sk)} {body}"
    ]


def test_holders_ignores_the_random_end_of_a_journal_key(store, db, monkeypatch):
    monkeypatch.setattr(uuid, "uuid4", lambda: uuid.UUID("0ada0000" + "0" * 24))
    open_campaign(store)
    campaign_store(store).add_journal(CAMPAIGN, 0.0, {"text": "quiet"})
    assert holders(db, "ada") == []


def seed_world(store, db):
    """A done expedition and an active one holding ada and bob, with logs, notes and
    entries that name ada."""
    open_campaign(store)
    ask(store, "person add ada *!~ada@198.51.100.9")
    for handle in ("ada", "bob", "cy"):
        as_(store, handle, f"character new {handle.title()} Fighter Human")
    as_(store, "ada", "expedition propose the first")
    arrive(store)
    run_dnd(store, CONFIG, LOCAL, "expedition start")
    as_(store, "ada", "expedition end")
    as_(store, "ada", "expedition propose the second")
    as_(store, "bob", "expedition join 2")
    run_dnd(store, CONFIG, LOCAL, "expedition start")
    exp = campaign_store(store).expedition(CAMPAIGN, "0002")
    logged = replace(exp, log=(*exp.log, "ada hp 3/12", "the party rests"))
    put(campaign_store(store), CAMPAIGN, logged)
    discover_hex(
        campaign_store(store),
        CAMPAIGN,
        1,
        0,
        {"terrain": "F", "notes": ["ada found a well"]},
    )
    as_(store, "ada", "journal add ada was here")
    as_(store, "bob", "journal add bob was here")


def test_person_rm_leaves_no_campaign_item_holding_the_handle(store, db):
    seed_world(store, db)
    assert holders(db, "ada")
    assert ask(store, "person rm ada") == [
        "removed ada and everything stored about them",
        "deleted character Ada in west",
    ]
    assert holders(db, "ada") == []
    shared = campaign_store(store).expedition(CAMPAIGN, "0002")
    assert (shared.status, shared.party, shared.leader) == (
        expedition.ACTIVE,
        ("bob",),
        "bob",
    )
    assert shared.log == ("the party rests",)
    assert campaign_store(store).expedition(CAMPAIGN, "0001").party == ()
    assert "bob" in campaign_store(store).campaign_pcs(CAMPAIGN)
    assert [
        e["text"]
        for e in campaign_store(store).journal(CAMPAIGN, 9)
        if e["author"] == "Bob"
    ] == ["bob was here"]
    assert sheet(store, "bob").expedition == "0002"


def test_forgetting_the_last_member_ends_the_expedition_with_a_journal_line(store, db):
    started(store, "ada")
    ask(store, "person add ada *!~ada@198.51.100.9")
    ask(store, "person rm ada")
    assert holders(db, "ada") == []
    exp = campaign_store(store).expedition(CAMPAIGN, "0001")
    assert exp.status == expedition.DONE
    (entry,) = campaign_store(store).journal(CAMPAIGN, 5)
    assert entry["author"] == "GM"
    assert "ada" not in entry["text"]


def test_west_marches_registry_recognises_game_nouns():
    for noun in ("status", "character", "expedition", "map", "journal", "town", "help"):
        assert DND_REGISTRY.has_noun(noun)
    assert not DND_REGISTRY.has_noun("person")
    assert not DND_REGISTRY.has_noun("more")


NO_CHARACTER = (
    'you have no character; "!dnd character new <name> <class> <race...>" makes one'
)


@pytest.mark.parametrize(
    "text",
    [
        "status",
        "map",
        "journal",
        "journal show",
        "town",
        "town show",
        "expedition",
        "expedition list",
    ],
)
def test_a_command_that_only_reads_answers_a_sender_with_no_character(store, text):
    open_campaign(store)
    result = run_dnd(store, CONFIG, LOCAL, text, sender="zed")
    assert result.ok, result.lines
    assert result.lines != [NO_CHARACTER]


@pytest.mark.parametrize(
    "text",
    [
        "character",
        "expedition propose find the tower",
        "expedition join 1",
        "journal add hello",
        "town inn",
        "town buy dagger",
    ],
)
def test_a_command_that_acts_as_a_character_needs_one(store, text):
    open_campaign(store)
    assert as_(store, "zed", text) == [NO_CHARACTER]


def test_status_for_a_sender_with_no_registered_identity(store):
    open_campaign(store)
    assert as_(store, GUEST, "status") == [
        "Campaign west: town Oakby, 0 hexes explored.",
        "Next: ask the owner to register your IRC hostmask (person add / mask add)",
    ]


def test_status_for_a_registered_sender_with_no_character(store):
    open_campaign(store)
    lines = as_(store, "zed", "status")
    assert lines[1] == "You have no character yet."
    assert lines[2].startswith("Next: !dnd character new <name> <class> <race...>")
    assert len(lines) == 3


def test_status_in_town_shows_the_sheet_and_the_next_step(store):
    roster(store, "ada")
    assert as_(store, "ada", "status") == [
        "Campaign west: town Oakby, 0 hexes explored.",
        "Ada: level 1 Human Fighter, hp 12/12, 0 xp, in town.",
        "Next: !dnd board | !dnd expedition propose <goal...>",
    ]


def test_status_after_an_expedition_recalls_its_outcome_and_the_two_newest_entries(
    store,
):
    started(store, "ada")
    gs = campaign_store(store)
    for age, text in ((3600, "first"), (1800, "second"), (900, "third")):
        gs.add_journal(
            CAMPAIGN,
            LOCAL.timestamp() - age,
            journal.entry("Ada", text, "0001", author_handle="ada", policy=TEXT),
        )
    as_(store, "ada", "expedition end")
    log = len(gs.expedition(CAMPAIGN, "0001").log)
    lines = as_(store, "ada", "status")
    assert lines[1].startswith("Ada: level 1 Human Fighter, hp 12/12, 0 xp, in town")
    assert lines[2] == (
        "Your last expedition: Expedition 0001: find the tower. "
        f"1 in the party, {log} log entries, 0 xp. Returned 2026-11-20."
    )
    assert lines[3:5] == [
        f"Journal: 11-20 20:00 camosur: {expedition.summary(gs.expedition(CAMPAIGN, '0001'))}",
        "Journal: 11-20 19:45 Ada: third",
    ]
    assert lines[-1].startswith("Next: !dnd board | !dnd expedition propose")


def test_status_says_where_the_sender_stands_in_an_open_expedition(store):
    party(store, "ada", "bob")
    for handle, name in (("ada", "Ada"), ("bob", "Bob")):
        assert as_(store, handle, "status")[1] == (
            f"{name}: level 1 Human Fighter, hp 12/12, 0 xp, "
            "in town, in proposed expedition 1 (find the tower)."
        )
    assert not any(
        line.startswith("Your last expedition") for line in as_(store, "ada", "status")
    )
    run_dnd(store, CONFIG, LOCAL, "expedition start")
    lines = as_(store, "bob", "status")
    assert lines[1] == (
        "Bob: level 1 Human Fighter, hp 12/12, 0 xp, on expedition 1 (find the tower)."
    )
    assert not any(line.startswith("Your last expedition") for line in lines)


def test_status_names_the_map_when_one_is_configured(store):
    from dataclasses import replace

    from camosur.brain.config import Pages

    roster(store, "ada")
    cfg = replace(CONFIG, pages=Pages(url="https://example.com"))
    lines = run_dnd(store, cfg, LOCAL, "status", sender="ada").lines
    assert lines[0] == (
        "Campaign west: town Oakby, 0 hexes explored. "
        f"Map: https://example.com/map/{CONFIG.default_network}/{CAMPAIGN}/map.html"
    )


def test_status_lines_fit_one_irc_line(store):
    started(store, "ada", "bob")
    for handle in ("ada", "bob", "zed", GUEST):
        for line in as_(store, handle, "status"):
            assert line.isascii()
            assert 0 < len(line.encode()) < 400


BOARD = [
    "1. Hollow Shrine 1 hex sw: bounty 200 xp and 700 cp; !dnd expedition accept 1",
    "2. Hollow Lair 2 hexes w: bounty 200 xp and 700 cp; !dnd expedition accept 2",
    "3. Broken Ruins 2 hexes se: bounty 200 xp and 700 cp; !dnd expedition accept 3",
]


def clear_every_site(store):
    gs = campaign_store(store)
    for q in range(-6, 7):
        for r in range(-6, 7):
            if sites.site(7, q, r):
                item = hexmap.hex_item(7, q, r, "2026-11-20", "0001")
                gs.put_hex(CAMPAIGN, q, r, {**item, "stage": len(sites.KINDS)})


def test_board_lists_three_numbered_contracts_without_a_character(store):
    open_campaign(store)
    assert as_(store, "zed", "board") == BOARD
    assert as_(store, GUEST, "board") == BOARD


def test_board_lines_stay_short_with_the_longest_names(store):
    open_campaign(store)
    for line in as_(store, "zed", "board"):
        assert line.isascii()
        assert len(line.encode()) < 400


def test_board_says_so_in_one_line_when_nothing_is_left(store):
    open_campaign(store)
    clear_every_site(store)
    assert as_(store, "zed", "board") == ["no contracts on the board"]


def test_accept_proposes_the_contract_led_by_the_sender_and_names_join_and_start(store):
    roster(store, "ada")
    assert as_(store, "ada", "expedition accept 2") == [
        "proposed expedition 0001: Clear the Hollow Lair, 2 hexes w, "
        "bounty 200 xp and 700 cp; "
        'others "!dnd expedition join 1", then the leader runs "!dnd expedition start"'
    ]
    exp = campaign_store(store).expedition(CAMPAIGN, "0001")
    assert (exp.leader, exp.party, exp.status) == ("ada", ("ada",), "proposed")
    assert exp.goal == "Clear the Hollow Lair"
    assert exp.target == (-2, 0)


def test_an_accepted_contract_leaves_the_board_while_it_is_open(store):
    roster(store, "ada")
    as_(store, "ada", "expedition accept 1")
    assert [line.split()[1:3] for line in as_(store, "zed", "board")] == [
        ["Hollow", "Lair"],
        ["Broken", "Ruins"],
        ["Iron", "Ruins"],
    ]
    as_(store, "ada", "expedition leave")
    assert as_(store, "zed", "board") == BOARD


def test_accept_goes_through_the_proposal_path(store):
    roster(store, "ada", "bob")
    as_(store, "ada", "expedition accept 1")
    assert as_(store, "bob", "expedition join 1") == ["Bob joined expedition 0001"]
    arrive(store)
    assert as_(store, "ada", "expedition start") == ["expedition 0001 started"]
    exp = campaign_store(store).expedition(CAMPAIGN, "0001")
    assert exp.target == (-1, 1)


def test_accept_refusals_reuse_the_proposal_wording(store):
    roster(store, "ada", "bob")
    assert as_(store, "zed", "expedition accept 1") == as_(
        store, "zed", "expedition propose x"
    )
    as_(store, "ada", "expedition accept 1")
    assert as_(store, "ada", "expedition accept 2") == [
        "Ada is already in expedition 0001"
    ]
    _kill(store, "bob")
    assert as_(store, "bob", "expedition accept 2") == ["Bob is dead"]


def test_accept_refuses_a_bad_number_and_a_stale_board(store):
    roster(store, "ada")
    for n in ("0", "4"):
        assert as_(store, "ada", f"expedition accept {n}") == [
            'no contract on the board with that number; "!dnd board" lists them'
        ]
    assert as_(store, "ada", "expedition accept x") == ['bad id "x"; ids are numbers']
    clear_every_site(store)
    assert as_(store, "ada", "expedition accept 1") == [
        'no contract on the board with that number; "!dnd board" lists them'
    ]


def test_a_dead_character_cannot_propose_either(store):
    roster(store, "ada")
    _kill(store, "ada")
    assert as_(store, "ada", "expedition propose find the tower") == ["Ada is dead"]


def test_a_contract_whose_site_was_cleared_meanwhile_cannot_start(store):
    roster(store, "ada")
    as_(store, "ada", "expedition accept 1")
    name = sites.site(7, -1, 1).name
    clear_every_site(store)
    assert as_(store, "ada", "expedition start") == [
        f'the {name} is already cleared; "!dnd expedition leave", then "!dnd board"'
    ]
    assert campaign_store(store).expedition(CAMPAIGN, "0001").status == "proposed"


def hirelings(store):
    return campaign_store(store).expedition(CAMPAIGN, "0001").hirelings


def test_town_hire_pays_the_wage_for_one_expedition(store):
    party(store, "ada")
    (line,) = as_(store, "ada", "town hire Bram wizard")
    assert "Bram" in line and "200 cp" in line and "one expedition" in line
    assert sheet(store, "ada").money == 800
    (hire,) = hirelings(store).values()
    assert (hire["name"], hire["class"], hire["hirer"]) == ("Bram", "Wizard", "ada")
    assert as_(store, "ada", "expedition list") == [
        "0001: find the tower [proposed] Ada, Bram (hired)"
    ]


def test_town_dismiss_refunds_the_wage(store):
    party(store, "ada")
    as_(store, "ada", "town hire Bram Fighter")
    (line,) = as_(store, "ada", "town dismiss bram")
    assert "Bram" in line
    assert hirelings(store) == {}
    assert sheet(store, "ada").money == 1000
    assert "Bram" not in as_(store, "ada", "expedition list")[0]


def test_town_dismiss_refuses_an_unknown_hireling(store):
    party(store, "ada")
    (line,) = as_(store, "ada", "town dismiss Zed")
    assert "Zed" in line
    assert sheet(store, "ada").money == 1000


def test_town_hire_needs_a_proposed_expedition(store):
    roster(store, "ada")
    (line,) = as_(store, "ada", "town hire Bram Fighter")
    assert "expedition" in line and "propose" in line
    assert sheet(store, "ada").money == 1000


def test_town_hire_and_dismiss_wait_on_an_active_expedition(store):
    started(store, "ada")
    for verb in ("hire Bram Fighter", "dismiss Bram"):
        assert as_(store, "ada", f"town {verb}") == [
            "Ada is on expedition 0001; the town waits until the party returns"
        ]


def test_town_hire_refuses_a_third_hireling(store):
    party(store, "ada")
    as_(store, "ada", "town hire Bram Fighter")
    as_(store, "ada", "town hire Cora Fighter")
    (line,) = as_(store, "ada", "town hire Dane Fighter")
    assert str(expedition.MAX_HIRELINGS) in line
    assert len(hirelings(store)) == 2
    assert sheet(store, "ada").money == 600


def test_town_hire_refuses_the_poor(store):
    party(store, "ada")
    campaign_store(store).put_pc(
        CAMPAIGN, "ada", {**campaign_store(store).pc(CAMPAIGN, "ada"), "money": 199}
    )
    assert as_(store, "ada", "town hire Bram Fighter") == ["Ada cannot afford 200 cp"]
    assert hirelings(store) == {}


def test_town_hire_refuses_bad_names_taken_names_and_classes(store):
    party(store, "ada", "bob")
    assert as_(store, "ada", "town hire B@d Fighter") == [
        "a name is 1 to 24 letters, digits, ' or -"
    ]
    for taken in ("bob", "ADA"):
        (line,) = as_(store, "ada", f"town hire {taken} Fighter")
        assert taken.lower() in line.lower()
    as_(store, "ada", "town hire Bram Fighter")
    assert as_(store, "bob", "town hire bram Fighter")[0] != ""
    assert len(hirelings(store)) == 1
    assert "unknown class" in as_(store, "ada", "town hire Cora Jester")[0]
    assert as_(store, "ada", "town hire") != []
    assert sheet(store, "ada").money == 800


def test_leaving_a_proposed_expedition_refunds_the_hirelings(store):
    party(store, "ada", "bob")
    as_(store, "ada", "town hire Bram Fighter")
    as_(store, "ada", "town hire Cora Fighter")
    as_(store, "ada", "expedition leave")
    assert sheet(store, "ada").money == 1000
    assert hirelings(store) == {}


def test_leaving_an_active_expedition_does_not_refund_the_hirelings(store):
    party(store, "ada", "bob")
    as_(store, "ada", "town hire Bram Fighter")
    assert run_dnd(store, CONFIG, LOCAL, "expedition start").lines
    as_(store, "ada", "expedition leave")
    assert sheet(store, "ada").money == 800
    assert hirelings(store) == {}


def test_town_help_lines_stay_under_400_bytes_with_hire_and_dismiss(store):
    lines = as_(store, "ada", "help town")
    assert any("town hire" in line for line in lines)
    assert any("town dismiss" in line for line in lines)
    assert all(len(line.encode()) < 400 for line in lines)


def test_town_hire_refuses_a_party_handle_as_a_name(store):
    roster(store, "bob")
    assert as_(store, "cy", "character new Dane Fighter Human")
    as_(store, "bob", "expedition propose find the tower")
    as_(store, "cy", "expedition join 1")
    assert as_(store, "bob", "town hire CY Fighter") == ["the name CY is taken"]
    assert hirelings(store) == {}


@pytest.mark.parametrize(
    "handle,name,taken",
    [
        ("cy", "bRAM", "bRAM"),  # character name equals a hireling's
        ("bram", "Dane", "bram"),  # handle equals a hireling's
        ("cy", "ADA", None),  # two players may share a character name
        ("bob2", "Dane", None),
    ],
)
def test_join_refuses_a_name_or_handle_a_hireling_holds(store, handle, name, taken):
    party(store, "ada", "bob")
    as_(store, "ada", "town hire Bram Fighter")
    as_(store, handle, f"character new {name} Fighter Human")

    (line,) = as_(store, handle, "expedition join 1")

    seated = campaign_store(store).expedition(CAMPAIGN, "0001").party
    if taken is None:
        assert handle in seated
    else:
        assert line == f"the name {taken} is taken in expedition 0001"
        assert seated == ("ada", "bob")


@pytest.mark.parametrize(
    "members,verbs",
    [
        (("ada", "bob"), ("town dismiss Zorin",)),
        (("ada", "bob"), ("expedition leave",)),
        (("ada", "bob"), ("start", "expedition leave")),
        (("ada",), ("start", "expedition leave")),
    ],
)
def test_forget_removes_a_hireling_name_after_the_hireling_is_gone(
    store, db, members, verbs
):
    party(store, *members)
    ask(store, "person add ada *!~ada@198.51.100.9")
    as_(store, "ada", "town hire Zorin Fighter")
    for verb in verbs:
        if verb == "start":
            assert run_dnd(store, CONFIG, LOCAL, "expedition start").lines
            gs = campaign_store(store)
            exp = gs.expedition(CAMPAIGN, "0001")
            put(gs, CAMPAIGN, replace(exp, log=(*exp.log, "Zorin hits")))
        else:
            as_(store, "ada", verb)
    discover_hex(
        campaign_store(store),
        CAMPAIGN,
        1,
        0,
        {"terrain": "F", "notes": ["Zorin dug a well"]},
    )
    campaign_store(store).add_journal(
        CAMPAIGN, 0.0, {"author": "Bob", "text": "Zorin sang"}
    )

    ask(store, "person rm ada")

    assert holders(db, "Zorin") == []
