"""Global, per-network, and per-pk state items: runtime, budget, presence, auth, schedules, locks."""

import secrets

from camosur.brain.store.base import Base
from camosur.brain.store.common import LOCK_SECONDS, LockBusy, strip
from camosur.shared.keys import (
    BUDGET_KEY,
    COMMANDS_KEY,
    LINK_SK,
    NICK_SK,
    PAGE_KEY,
    RUNTIME_KEY,
    WAITING_SK,
    net_pk,
)


class State(Base):
    def runtime(self) -> dict:
        return strip(self.db.get(*RUNTIME_KEY))

    def update_runtime(self, fields: dict, remove: tuple[str, ...] = ()) -> None:
        self.db.update(*RUNTIME_KEY, fields, remove)

    def signing_key(self) -> bytes:
        """The key the local pages' links are signed with, made on first use."""
        with self.db.transaction():
            self.db.put_new(*PAGE_KEY, {"key": secrets.token_hex(32)})
            return self.db.get(*PAGE_KEY)["key"].encode()

    def budget_state(self) -> dict:
        return strip(self.db.get(*BUDGET_KEY))

    def update_budget_state(self, fields: dict, remove: tuple[str, ...] = ()) -> None:
        self.db.update(*BUDGET_KEY, fields, remove)

    def claim_signoff(self, day: str) -> bool:
        """Records the sign-off for `day`; False if it was already recorded."""
        with self.db.transaction():
            if self.budget_state().get("signed_off") == day:
                return False
            self.db.update(*BUDGET_KEY, {"signed_off": day})
        return True

    def presence(self, network: str) -> dict:
        return strip(self.db.get(net_pk(network), "PRESENCE"))

    def update_presence(
        self, network: str, fields: dict, remove: tuple[str, ...] = ()
    ) -> None:
        self.db.update(net_pk(network), "PRESENCE", fields, remove)

    def auth(self, network: str) -> dict:
        return strip(self.db.get(net_pk(network), "AUTH"))

    def update_auth(
        self, network: str, fields: dict, remove: tuple[str, ...] = ()
    ) -> None:
        self.db.update(net_pk(network), "AUTH", fields, remove)

    def active_nick(self, network: str) -> str | None:
        item = self.db.get(net_pk(network), NICK_SK)
        return item.get("nick") if item else None

    def link(self, network: str) -> dict:
        return strip(self.db.get(net_pk(network), LINK_SK))

    def waiting(self, network: str) -> frozenset[str]:
        """The folded channels the relay left until an owner is in them."""
        item = self.db.get(net_pk(network), WAITING_SK) or {}
        return frozenset(item.get("channels", ()))

    def commands(self) -> tuple[str, ...]:
        """Public activity command triggers published for the relay."""
        item = self.db.get(*COMMANDS_KEY)
        if not item:
            return ()
        return tuple(str(cmd) for cmd in item.get("commands", ()))

    def put_commands(self, commands: tuple[str, ...]) -> None:
        """Publishes public activity command triggers to `SELF/COMMANDS`."""
        self.db.put(*COMMANDS_KEY, {"commands": list(commands)})

    def pk_state(self, pk: str) -> dict:
        return strip(self.db.get(pk, "STATE"))

    def update_pk_state(
        self, pk: str, fields: dict, remove: tuple[str, ...] = ()
    ) -> None:
        self.db.update(pk, "STATE", fields, remove)

    def acquire_lock(self, pk: str, holder: str) -> None:
        now = int(self.clock())
        with self.db.transaction():
            held = self.db.get(pk, "LOCK")
            if held is not None and held["lock_until"] >= now:
                raise LockBusy
            self.db.put(
                pk,
                "LOCK",
                {"holder": holder, "lock_until": now + LOCK_SECONDS},
            )

    def renew_lock(self, pk: str, holder: str) -> bool:
        """Extends the lock; False when `holder` no longer holds it."""
        with self.db.transaction():
            held = self.db.get(pk, "LOCK")
            if held is None or held["holder"] != holder:
                return False
            self.db.put(
                pk,
                "LOCK",
                {"holder": holder, "lock_until": int(self.clock()) + LOCK_SECONDS},
            )
            return True

    def release_lock(self, pk: str, holder: str) -> bool:
        with self.db.transaction():
            held = self.db.get(pk, "LOCK")
            if held is None or held["holder"] != holder:
                return False
            return self.db.delete(pk, "LOCK")
