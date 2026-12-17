"""Spend counters, reserved and settled in transactions."""

from camosur.brain.store.base import Base
from camosur.shared.keys import SELF


class Spend(Base):
    def spend(self, day: str, month: str) -> tuple[float, float]:
        return self._usd_at(f"SPEND#{day}"), self._usd_at(f"SPEND#{month}")

    def reserve(
        self, day: str, month: str, amount: float, day_cap: float, month_cap: float
    ) -> bool:
        """Adds `amount` to both counters unless either would pass its cap."""
        amount = round(amount, 6)
        if amount > day_cap or amount > month_cap:
            return False
        with self.db.transaction():
            if self._usd_at(f"SPEND#{day}") > day_cap - amount:
                return False
            if self._usd_at(f"SPEND#{month}") > month_cap - amount:
                return False
            self._add(f"SPEND#{day}", amount)
            self._add(f"SPEND#{month}", amount)
        return True

    def settle(self, day: str, month: str, reserved: float, actual: float) -> None:
        delta = actual - round(reserved, 6)
        with self.db.transaction():
            self._add(f"SPEND#{day}", delta)
            self._add(f"SPEND#{month}", delta)

    def _usd_at(self, sk: str) -> float:
        item = self.db.get(SELF, sk)
        return float(item["usd"]) if item else 0.0

    def _add(self, sk: str, amount: float) -> None:
        self.db.put(SELF, sk, {"usd": round(self._usd_at(sk) + amount, 6)})
