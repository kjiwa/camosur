"""Chat store wrapper: weekly and one-off schedule persistence."""

from datetime import datetime
from zoneinfo import ZoneInfo

from camosur.brain.chat.schedule import Week
from camosur.brain.store import Store
from camosur.brain.store.base import Base
from camosur.shared.keys import SCHEDULE_KEY, net_pk


class ChatStore(Base):
    """Chat-owned store wrapper over `Db` for schedule state."""

    def has_network_week(self, network: str) -> bool:
        return self.db.get(net_pk(network), "SCHEDULE") is not None

    def week(self, zone: ZoneInfo, network: str | None = None) -> Week:
        """The effective schedule for `network` (or global default); no item is no windows."""
        if network is not None:
            override = self.db.get(net_pk(network), "SCHEDULE")
            if override is not None:
                return Week.from_item(override, zone)
        return Week.from_item(self.db.get(*SCHEDULE_KEY) or {}, zone)

    def put_week(self, week: Week, now: datetime, network: str | None = None) -> None:
        """Stores the schedule without the one-offs that ended by `now`."""
        key = (net_pk(network), "SCHEDULE") if network is not None else SCHEDULE_KEY
        self.db.put(*key, week.pruned(now).to_item())

    def delete_network_week(self, network: str) -> bool:
        return self.db.delete(net_pk(network), "SCHEDULE")


def chat_store(store: Store) -> ChatStore:
    """Wraps `store`'s underlying `Db` in a `ChatStore`."""
    return ChatStore(store.db, store.clock)
