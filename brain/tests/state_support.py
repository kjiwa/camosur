RUNTIME_FIELDS = ("served", "reflected_night", "claim_hash", "owner_handle")
BUDGET_FIELDS = ("hard_until", "signed_off")
PRESENCE_FIELDS = ("here", "until", "window_end", "rested_until", "since")
PK_MAP_FIELDS = (
    "answered",
    "opened",
    "caught_up",
    "signoff_pending",
    "rhythm",
    "reflected",
)


def put_state(store, state: dict, network: str = "efnet") -> None:
    runtime = {k: state[k] for k in RUNTIME_FIELDS if k in state}
    budget = {k: state[k] for k in BUDGET_FIELDS if k in state}
    presence = {k: state[k] for k in PRESENCE_FIELDS if k in state}
    if runtime:
        store.update_runtime(runtime)
    if budget:
        store.update_budget_state(budget)
    if presence:
        store.update_presence(network, presence)
    for field in PK_MAP_FIELDS:
        for pk, val in (state.get(field) or {}).items():
            store.update_pk_state(pk, {field: val})
