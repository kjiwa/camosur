from camosur.brain.review.proposal import propose
from camosur.brain.review.share import Share


def room(bot, low=0.03, median=0.05, high=0.07, people=4):
    return Share(bot, median, low, high, people)


def test_a_share_above_the_band_proposes_one_level_down():
    (got,) = propose({"efnet/#lobby": room(0.09)})

    assert got["network"] == "efnet"
    assert got["channel"] == "#lobby"
    assert (got["knob"], got["step"]) == ("chattiness", -1)
    assert got["share"] == 0.09
    assert got["band"] == [0.03, 0.07]
    assert got["reason"] == "I made 9% of lines, a typical person 5% (3-7%) over 7d"


def test_a_share_below_the_band_proposes_one_level_up():
    (got,) = propose({"efnet/#lobby": room(0.01)})

    assert got["step"] == 1
    assert got["reason"] == "I made 1% of lines, a typical person 5% (3-7%) over 7d"


def test_a_share_inside_the_band_or_on_its_edge_proposes_nothing():
    got = propose({"a/#x": room(0.05), "a/#y": room(0.03), "a/#z": room(0.07)})

    assert got == []


def test_a_room_without_people_or_without_a_word_from_camosur_proposes_nothing():
    got = propose(
        {
            "a/#empty": room(0.5, 0, 0, 0, people=0),
            "a/#mute": room(0.0),
        }
    )

    assert got == []


def test_a_room_with_one_human_proposes_nothing_but_two_humans_outside_the_band_do():
    one = room(0.56, 0.44, 0.44, 0.44, people=1)
    two = room(0.56, 0.22, 0.2, 0.24, people=2)

    got = propose({"a/#pair": one, "a/#trio": two})

    assert [(p["channel"], p["step"]) for p in got] == [("#trio", -1)]
