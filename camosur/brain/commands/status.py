"""the status page link"""

from camosur.brain import activities
from camosur.brain.commands.registry import Context, command


@command(
    "status",
    "",
    "",
    "whether the bot is here, the next window, and a 7-day status page link",
)
def status(ctx: Context) -> list[str]:
    lines: list[str] = []
    for activity in activities.activities():
        hook = getattr(activity, "status_lines", None)
        if hook:
            lines.extend(hook(ctx))
    page = ctx.links.status_page()
    return [*lines, *([page] if page else [])]
