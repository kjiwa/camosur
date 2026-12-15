"""The weekly windows the presence and turn tests run on."""

WEEK_ITEM = {
    "week": {
        **dict.fromkeys(
            ("mon", "tue", "wed", "thu", "fri"),
            ["07:30-08:15", "12:10-13:00", "19:30-23:45"],
        ),
        **dict.fromkeys(("sat", "sun"), ["10:00-13:00", "21:00-01:30"]),
    },
    "extra": [],
}
