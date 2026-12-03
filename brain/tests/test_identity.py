import pytest

from brain.config import Budget, Config, NetworkConfig, Owner, Route
from brain.identity import (
    CERTAIN,
    NONE,
    PROBABLE,
    claim_mask,
    effective_owner,
    generate_claim_code,
    is_owner,
    matches,
    owner_notice,
    probable_key,
    resolve,
    suggest_mask,
    verify_claim_code,
)

NOW = 1_800_000_000.0
OWNER = Owner("erin", ("*!*erin@2001:db8:754:3c??:*",))
OWNER_PREFIX = "daVE|!~erin@2001:db8:754:3c00:1:2:3:4"
GRACE = "grace!~grace@2001:db8:c500:2d:aaaa::1"
MASKS = {"grace": ["*!*grace@2001:db8:c500:2d:*"]}


def seen(prefix, connected=True, confidence=CERTAIN, age=60):
    return {
        "prefix": prefix,
        "connected": connected,
        "confidence": confidence,
        "seen_at": NOW - age,
    }


def test_matches_is_an_irc_glob_over_casefolded_text():
    assert matches("*!*erin@2001:db8:754:3c??:*", OWNER_PREFIX)
    assert matches("NICK[!*@*", "nick{!u@h")
    assert not matches("*!*erin@2001:db8:754:3c??:*", "x!erin@2001:db8:754:3c0:1")
    assert not matches("a.b", "axb")


def test_owner_mask_is_certain():
    assert resolve(OWNER_PREFIX, OWNER, {}, {}, NOW) == ("erin", CERTAIN)
    assert is_owner(OWNER_PREFIX, OWNER)


def test_table_mask_is_certain():
    assert resolve(GRACE, OWNER, MASKS, {}, NOW) == ("grace", CERTAIN)


def test_other_masks_never_grant_owner():
    assert not is_owner(GRACE, OWNER)


def test_nick_continuity_is_certain():
    prefix = "newnick!~zed@host.example.net"
    seens = {"zed": seen(prefix)}
    assert resolve(prefix, OWNER, {}, seens, NOW) == ("zed", CERTAIN)


def test_quit_breaks_continuity_and_leaves_a_probable_reconnect():
    prefix = "zed!~zed@host.example.net"
    seens = {"zed": seen(prefix, connected=False)}
    assert resolve(prefix, OWNER, {}, seens, NOW) == ("zed", PROBABLE)


def test_probable_seen_does_not_give_continuity():
    prefix = "zed!~zed@203.0.113.9"
    seens = {"zed": seen(prefix, confidence=PROBABLE)}
    assert resolve(prefix, OWNER, {}, seens, NOW).confidence == PROBABLE


def test_reconnect_same_ipv4_slash_24_is_probable():
    seens = {"zed": seen("zed!~zed@203.0.113.9", connected=False)}
    got = resolve("zed_!zed@203.0.113.200", OWNER, {}, seens, NOW)
    assert got == ("zed", PROBABLE)


def test_reconnect_same_ipv6_slash_64_is_probable():
    seens = {"grace": seen(GRACE, connected=False)}
    got = resolve("grace_!~grace@2001:db8:c500:2d:bbbb::2", OWNER, {}, seens, NOW)
    assert got == ("grace", PROBABLE)


def test_reconnect_by_hostname_when_not_an_ip():
    seens = {"zed": seen("zed!~zed@cust.isp.example", connected=False)}
    assert resolve("z!zed@cust.isp.example", OWNER, {}, seens, NOW).handle == "zed"


@pytest.mark.parametrize(
    "prefix, age",
    [
        ("zed!~other@203.0.113.9", 60),
        ("zed!~zed@203.0.114.9", 60),
        ("zed!~zed@203.0.113.9", 8 * 86400),
    ],
)
def test_reconnect_rejected(prefix, age):
    seens = {"zed": seen("zed!~zed@203.0.113.9", connected=False, age=age)}
    got = resolve(prefix, OWNER, {}, seens, NOW)
    assert got.confidence == NONE


def test_unknown_is_a_guest_keyed_by_userhost():
    got = resolve("Bob!~Bob@Host.Example", OWNER, {}, {}, NOW)
    assert got == ("GUEST#~bob@host.example", NONE)


def test_probable_owner_reconnect_is_refused_owner_authority():
    travelling = "daVE|!~erin@203.0.113.9"
    away = "daVE|!~erin@203.0.113.77"
    seens = {"erin": seen(travelling, connected=False)}
    assert resolve(away, OWNER, {}, seens, NOW) == ("erin", PROBABLE)
    assert not is_owner(away, OWNER)


def test_probable_key_ignores_tilde():
    assert probable_key("a!~zed@203.0.113.9") == "zed@203.0.113"
    assert probable_key(GRACE) == "grace@2001:db8:c500:2d"


def test_suggest_mask_ipv6_and_ipv4():
    line = suggest_mask("grace", "grace_!~grace@2001:db8:c500:2d:bbbb::2")
    assert line == (
        "grace_ (~grace@2001:db8:c500:2d) looks like grace; "
        "reply: mask add grace *!*grace@2001:db8:c500:2d:*"
    )
    assert suggest_mask("zed", "z!~zed@203.0.113.9").endswith(
        "mask add zed *!*zed@203.0.113.*"
    )


def test_owner_notice_targets_the_owner_nick_and_is_ascii():
    members = {"dave|": OWNER_PREFIX, "bob": "bob!u@h"}
    notice = owner_notice("grace", GRACE, members, OWNER)
    assert notice["target"] == "daVE|"
    assert notice["kind"] == "notice"
    assert notice["text"].isascii()


def test_owner_notice_skipped_while_owner_offline():
    assert owner_notice("grace", GRACE, {"bob": "bob!u@h"}, OWNER) is None


def test_claim_code_generation_verification_and_effective_owner():
    code, code_hash = generate_claim_code()
    assert len(code) == 14 and code.count("-") == 2
    assert verify_claim_code(code, code_hash)
    assert verify_claim_code(f"  {code.lower()} ", code_hash)
    assert not verify_claim_code("WRONG-CODE-HERE", code_hash)

    assert claim_mask("alice!~alice@203.0.113.9") == "*!*alice@203.0.113.*"
    cfg = Config(
        timezone="America/Los_Angeles",
        bedrock_region="us-west-2",
        owner_handle="owner",
        networks={
            "efnet": NetworkConfig("efnet", ("camosur",), ()),
            "tilde": NetworkConfig("tilde", ("camosur",), ()),
        },
        routes={
            "banter": Route("m", True, 300, 1.0, 4.0),
            "guard": Route("g", False, 5, 0.1, 0.4),
            "reflection": Route("r", False, 4000, 1.0, 4.0),
        },
        budget=Budget(1.0, 20.0, 0.8, 30),
    )
    merged = effective_owner(
        cfg,
        {"owner_handle": "alice"},
        {"owner_masks": ["*!*alice@203.0.113.*"]},
        "efnet",
    )
    assert merged == Owner("alice", ("*!*alice@203.0.113.*",))
    assert effective_owner(
        cfg,
        {"owner_handle": "alice"},
        {},
        "tilde",
    ) == Owner("owner", ())


def test_seen_continuity_and_reconnect_are_scoped_to_network():
    seens = {
        "alice": {
            **seen("alice!~alice@203.0.113.9", connected=True),
            "channel": "CHAN#efnet##lobby",
        }
    }
    assert resolve(
        "alice!~alice@203.0.113.9", OWNER, {}, seens, NOW, network="efnet"
    ) == ("alice", CERTAIN)
    assert (
        resolve(
            "alice!~alice@203.0.113.9", OWNER, {}, seens, NOW, network="tilde"
        ).confidence
        == NONE
    )


def test_owner_account_auth_and_hostmask_fallback():
    owner = Owner("erin", ("*!*erin@trusted.example",), ("ErinAcct",))
    other_host = "daVE|!~erin@198.51.100.99"

    # Account match authenticates even from an unmatching hostmask (case-insensitive).
    assert is_owner(other_host, owner, account="erinacct")
    assert resolve(other_host, owner, {}, {}, NOW, account="erinacct") == (
        "erin",
        CERTAIN,
    )

    # Account mismatch does NOT fall back to hostmask, even if hostmask matches.
    assert not is_owner(
        OWNER_PREFIX,
        Owner("erin", ("*!*erin@2001:db8:754:3c??:*",), ("ErinAcct",)),
        account="other_acct",
    )

    # Absent or '*' account does NOT fall back to hostmask when owner.accounts is non-empty.
    assert not is_owner("p!~erin@trusted.example", owner, account="")
    assert not is_owner("p!~erin@trusted.example", owner, account="*")
    assert not is_owner("p!~erin@trusted.example", owner, account=None)
    assert not is_owner(other_host, owner, account="")

    # Hostmask-only owner (empty accounts) still authenticates via hostmask.
    mask_only = Owner("erin", ("*!*erin@trusted.example",), ())
    assert is_owner("p!~erin@trusted.example", mask_only, account="")
    assert is_owner("p!~erin@trusted.example", mask_only, account="*")
    assert not is_owner(other_host, mask_only, account="")


def test_effective_owner_merges_configured_and_claimed_accounts():
    cfg = Config(
        timezone="America/Los_Angeles",
        bedrock_region="us-west-2",
        owner_handle="owner",
        networks={
            "libera": NetworkConfig(
                "libera", ("camosur",), (), owner_accounts=("alice_acct",)
            ),
            "tilde": NetworkConfig("tilde", ("camosur",), ()),
        },
        routes={
            "banter": Route("m", True, 300, 1.0, 4.0),
            "guard": Route("g", False, 5, 0.1, 0.4),
            "reflection": Route("r", False, 4000, 1.0, 4.0),
        },
        budget=Budget(1.0, 20.0, 0.8, 30),
    )
    assert effective_owner(cfg, {}, {}, "libera") == Owner("owner", (), ("alice_acct",))
    assert effective_owner(
        cfg,
        {"owner_handle": "bob"},
        {"owner_accounts": ["bob_acct"]},
        "tilde",
    ) == Owner("bob", (), ("bob_acct",))
