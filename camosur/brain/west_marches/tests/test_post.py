from camosur.brain import outbox


def test_every_command_step_is_the_one_in_outbox():
    import camosur.brain.activities  # noqa: F401 - breaks the help import cycle
    from camosur.brain.help import activity as help_activity
    from camosur.brain.turn import owner
    from camosur.brain.west_marches import post

    for module in (owner, help_activity, post):
        assert module.COMMAND_STEP is outbox.COMMAND_STEP
