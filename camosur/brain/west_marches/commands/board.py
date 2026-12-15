"""the nearest contracts and what clearing their sites pays"""

from camosur.brain.commands.registry import PLAYER, Context
from camosur.brain.west_marches import table, town
from camosur.brain.west_marches.commands import DND_REGISTRY, typed_as
from camosur.brain.west_marches.commands.play import campaign_of
from camosur.brain.west_marches.store import campaign_store
from camosur.brain.west_marches.table import srd


def _contract_line(n: int, contract: town.Contract) -> str:
    paid = town.bounty(srd(), contract.hex)
    return (
        f"{n}. {contract.site} {contract.bearing}: {town.bounty_text(paid)}; "
        f"{typed_as('expedition', 'accept', n)}"
    )


@DND_REGISTRY.command(
    "board",
    "",
    "",
    "contracts for the nearest sites, each with its bounty",
    audience=PLAYER,
)
def board(ctx: Context) -> list[str]:
    contracts = table.contracts(campaign_store(ctx.store), campaign_of(ctx))
    if not contracts:
        return ["no contracts on the board"]
    return [_contract_line(n, c) for n, c in enumerate(contracts, 1)]
