"""The event item the relay writes for channel, private and CTCP lines."""

from dataclasses import dataclass

SAY = "say"
ACT = "act"
NOTICE = "notice"
OUTBOX_KINDS = (SAY, ACT, NOTICE)


@dataclass(frozen=True)
class Event:
    kind: str
    source: str
    text: str | None = None
    target: str | None = None
    command: str | None = None
    new_nick: str | None = None
    self_line: bool = False
    activity: str | None = None
    account: str | None = None
    reply_to: str | None = None
    opener: bool = False

    def to_item(self) -> dict:
        item = {"kind": self.kind, "source": self.source}
        for name in (
            "text",
            "target",
            "command",
            "new_nick",
            "activity",
            "account",
            "reply_to",
        ):
            value = getattr(self, name)
            if value is not None:
                item[name] = value
        if self.self_line:
            item["self"] = True
        if self.opener:
            item["opener"] = True
        return item
