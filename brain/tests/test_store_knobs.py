def test_moves_are_numbered_in_order_and_keep_what_changed(store):
    one = store.add_knob("efnet", "#lobby", 5, 4, "review", "why")
    two = store.add_knob("efnet", "#den", 3, 2, "owner", "")

    assert (one, two) == (1, 2)
    first = store.knob(1)
    assert (first["network"], first["channel"], first["knob"]) == (
        "efnet", "#lobby", "chattiness",
    )  # fmt: skip
    assert (first["old"], first["new"], first["source"]) == (5, 4, "review")
    assert first["reason"] == "why"
    assert first["undone"] is False
    assert [k["id"] for k in store.knobs()] == [1, 2]


def test_a_move_can_be_marked_undone(store):
    store.add_knob("efnet", "#lobby", 5, 4, "review", "why")

    store.undo_knob(1)

    assert store.knob(1)["undone"] is True


def test_the_last_review_run_is_per_channel_and_ignores_owner_moves(store):
    store.add_knob("efnet", "#lobby", 5, 4, "review", "why", run="2026-12-13")
    store.add_knob("efnet", "#lobby", 4, 3, "review", "why", run="2026-12-14")
    store.add_knob("efnet", "#lobby", 3, 2, "owner", "")
    store.add_knob("efnet", "#den", 3, 2, "review", "why", run="2026-12-20")

    assert store.last_review_run("efnet", "#LOBBY") == "2026-12-14"
    assert store.last_review_run("efnet", "#none") == ""


def test_pinning_is_kept_on_the_channel(store):
    store.put_channel("efnet", "#lobby", {"joined": True})

    store.pin_channel("efnet", "#lobby", True)
    assert store.channel_items()[0]["pinned"] is True

    store.pin_channel("efnet", "#lobby", False)
    assert "pinned" not in store.channel_items()[0]
