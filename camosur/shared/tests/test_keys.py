import ast
from pathlib import Path

import pytest

from camosur.shared.keys import (
    chan_pk,
    channel_id,
    ctcp_sk,
    event_sk,
    iso,
    net_pk,
    outbox_due_bound,
    outbox_sk,
    priv_pk,
    seen_sk,
    split_id,
    split_pk,
)


def test_iso_sorts_as_time_with_milliseconds():
    assert iso(1_800_000_000.1239) == "2027-01-15T08:00:00.123Z"
    assert iso(1_800_000_000) < iso(1_800_000_000.001) < iso(1_800_000_001)


def test_sort_keys_embed_the_timestamp():
    assert event_sk(1_800_000_000, 7) == "EV#2027-01-15T08:00:00.000Z#000007"
    assert outbox_sk(1_800_000_000, "abc") == "2027-01-15T08:00:00.000Z#abc"
    assert outbox_sk(1_800_000_000, "abc") <= outbox_due_bound(1_800_000_000)


@pytest.mark.parametrize("name", ["#lobby", "#a#b", "##", "##ada|", "nick", "#"])
def test_every_builder_round_trips_a_name_containing_hash(name):
    assert split_id(channel_id("efnet", name)) == ("efnet", name)
    assert split_pk(chan_pk("tilde-chat", name)) == ("tilde-chat", name)
    assert split_pk(priv_pk("net2", name)) == ("net2", name)


def test_network_is_in_the_key():
    assert chan_pk("efnet", "#lobby") == "CHAN#efnet##lobby"
    assert priv_pk("efnet", "bob") == "PRIV#efnet#bob"
    assert net_pk("efnet") == "NET#efnet"
    assert ctcp_sk(1_800_000_000, 3) == "CTCP#2027-01-15T08:00:00.000Z#000003"
    assert seen_sk("tilde") == "SEEN#tilde"
    assert channel_id("efnet", "#lobby") == "efnet##lobby"


@pytest.mark.parametrize("network", ["", "EFnet", "ef net", "ef#net", "ef_net", "é"])
def test_a_bad_network_name_is_rejected(network):
    with pytest.raises(ValueError, match="network"):
        channel_id(network, "#c")


ROOT = Path(__file__).parents[3]
LITERALS = (
    "CHAN#",
    "PRIV#",
    "NET#",
    "PERSON#",
    "GUEST#",
    "CAMPAIGN#",
    "EV#",
    "CTCP#",
    "SEEN#",
)
FIXED_PKS = ("SELF", "OUTBOX", "MASK")


def key_literals(path):
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value in FIXED_PKS or any(p in node.value for p in LITERALS):
                yield node.lineno, node.value


def test_key_formats_are_written_only_in_shared_keys():
    sources = [
        path
        for folder in ("camosur/brain", "camosur/relay", "camosur/shared", "scripts")
        for path in (ROOT / folder).rglob("*.py")
        if "tests" not in path.parts and path.name != "keys.py"
    ]
    found = [
        f"{path.relative_to(ROOT)}:{line} {value!r}"
        for path in sources
        for line, value in key_literals(path)
    ]
    assert found == []
