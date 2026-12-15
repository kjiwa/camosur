import pytest

from camosur.brain.west_marches import hexmap, sites

DISC = [
    (q, r) for q in range(-8, 9) for r in range(-8, 9) if hexmap.distance((q, r)) <= 8
]
FEATURED = [h for h in DISC if hexmap.feature(7, *h)]


def test_a_hex_without_a_feature_has_no_site():
    bare = [h for h in DISC if not hexmap.feature(7, *h)]
    assert bare and FEATURED
    assert all(sites.site(7, *h) is None for h in bare)


def test_a_site_is_deterministic_per_seed_and_hex():
    first = [sites.site(7, *h) for h in FEATURED]
    assert first == [sites.site(7, *h) for h in FEATURED]
    assert first != [sites.site(8, *h) for h in FEATURED]


def test_a_site_has_a_plain_name_and_three_stages_that_fit_its_feature():
    for q, r in FEATURED:
        found = sites.site(7, q, r)
        assert found.name and found.name.isascii()
        assert len(found.stages) == 3 and all(found.stages)
        assert hexmap.feature(7, q, r).title() in found.name


def test_sites_are_not_all_named_alike():
    assert len({sites.site(7, *h).name for h in FEATURED}) > len(hexmap.FEATURES) * 2


def test_every_feature_has_three_stage_labels_and_name_words():
    assert set(sites.STAGES) == set(hexmap.FEATURES)
    assert all(len(labels) == 3 for labels in sites.STAGES.values())


@pytest.mark.parametrize(("severity", "dc"), [(1, 10), (2, 15), (3, 20)])
def test_the_approach_dc_climbs_with_severity(severity, dc):
    assert sites.dc(severity) == dc


@pytest.mark.parametrize(
    ("level", "dice"),
    [
        (1, ("1d10", "2d10", "4d10")),
        (4, ("1d10", "2d10", "4d10")),
        (5, ("2d10", "4d10", "10d10")),
        (10, ("2d10", "4d10", "10d10")),
        (11, ("4d10", "10d10", "18d10")),
        (16, ("4d10", "10d10", "18d10")),
        (17, ("10d10", "18d10", "24d10")),
        (20, ("10d10", "18d10", "24d10")),
    ],
)
def test_hazard_damage_is_the_srd_trap_table_by_level_and_severity(level, dice):
    assert tuple(sites.hazard(level, s) for s in (1, 2, 3)) == dice


def test_a_level_above_the_table_is_an_error():
    with pytest.raises(ValueError, match="level"):
        sites.hazard(21, 1)
