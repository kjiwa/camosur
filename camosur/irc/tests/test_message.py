import pytest

from camosur.irc import message


def test_parse_prefix_params_and_trailing():
    msg = message.parse(":nick!user@host PRIVMSG #chan :hello there world\r\n")
    assert msg.prefix == "nick!user@host"
    assert msg.command == "PRIVMSG"
    assert msg.params == ("#chan", "hello there world")
    assert msg.nick == "nick"
    assert msg.has_host


def test_parse_tags_and_uppercases_command():
    msg = message.parse("@time=2026-01-01T00:00:00Z :srv ping :token")
    assert msg.command == "PING"
    assert msg.params == ("token",)
    assert msg.tags == {"time": "2026-01-01T00:00:00Z"}
    assert not msg.has_host


def test_parse_tags_escaping_valueless_and_account():
    msg = message.parse(
        r"@account=alice;flag;empty=;msg=a\:b\sc\\d\r\n\x;foo=bar  :nick!u@h PRIVMSG #c :hi"
    )
    assert msg.tags["account"] == "alice"
    assert msg.tags["flag"] == ""
    assert msg.tags["empty"] == ""
    assert msg.tags["msg"] == "a;b c\\d\r\nx"
    assert msg.tags["foo"] == "bar"
    assert msg.account == "alice"

    assert message.parse("@account=* :n!u@h PRIVMSG #c :hi").account == ""
    assert message.parse(":n!u@h PRIVMSG #c :hi").account == ""
    assert message.parse("@a=1\\ :n!u@h PING :x").tags == {"a": "1"}


def test_parse_blank_line_has_no_command():
    assert message.parse("\r\n").command == ""


def test_build_adds_colon_only_when_needed():
    assert message.build("JOIN", "#chan") == "JOIN #chan"
    assert message.build("PRIVMSG", "#chan", "two words") == "PRIVMSG #chan :two words"
    assert message.build("PRIVMSG", "#chan", ":x") == "PRIVMSG #chan ::x"
    assert message.build("QUIT", "") == "QUIT :"


@pytest.mark.parametrize("bad", ["a\r\nQUIT", "a\nb", "a\0b"])
def test_build_rejects_control_characters(bad):
    with pytest.raises(ValueError):
        message.build("PRIVMSG", "#chan", bad)


@pytest.mark.parametrize("bad", ["#a b", ":x", ""])
def test_build_rejects_free_text_before_last_parameter(bad):
    with pytest.raises(ValueError):
        message.build("PRIVMSG", bad, "text")


@pytest.mark.parametrize("bad", ["", "PRIV MSG", ":PRIVMSG"])
def test_build_rejects_invalid_command(bad):
    with pytest.raises(ValueError):
        message.build(bad, "#chan")


def test_parse_then_build_round_trip():
    line = "PRIVMSG #chan :hello world"
    msg = message.parse(line)
    assert message.build(msg.command, *msg.params) == line


def test_casefold_rfc1459_maps_brackets():
    assert message.casefold("Nick[A]\\~") == "nick{a}|^"
    assert message.casefold("Nick[A]", "ascii") == "nick[a]"
    assert message.casefold("A~", "strict-rfc1459") == "a~"


def test_ctcp_decodes_action_and_ping():
    assert message.ctcp("\x01ACTION waves\x01") == ("ACTION", "waves")
    assert message.ctcp("\x01PING 123\x01") == ("PING", "123")
    assert message.ctcp("\x01VERSION") == ("VERSION", "")
    assert message.ctcp("plain") is None


def test_clean_strips_cr_lf_nul_and_ctcp_marker():
    assert message.clean("a\r\nb\0c\x01d") == "abcd"


def test_split_respects_byte_limit_and_words():
    text = " ".join(["word"] * 200)
    chunks = message.split(text, 100)
    assert all(len(c.encode()) <= 100 for c in chunks)
    assert " ".join(chunks) == text


def test_split_multibyte_never_cuts_a_character():
    text = "é" * 500
    chunks = message.split(text, 101)
    assert all(len(c.encode()) <= 101 for c in chunks)
    assert "".join(chunks) == text


def test_split_empty_and_short():
    assert message.split("   ") == []
    assert message.split("hi") == ["hi"]


def test_next_nick_walks_list_then_suffixes():
    nicks = ["camosur", "camosur_"]
    tried = {"camosur"}
    assert message.next_nick(nicks, tried) == "camosur_"
    tried.add("camosur_")
    assert message.next_nick(nicks, tried) == "camosur01"


def test_next_nick_cuts_to_nicklen():
    assert message.next_nick(["abcdefghij"], set(), nicklen=5) == "abcde"
    assert message.next_nick(["abcdefghij"], {"abcde"}, nicklen=5) == "abc01"


def test_next_nick_without_nicklen_preserves_long_nicks():
    assert (
        message.next_nick(["camosur_long", "camosur_alt"], {"camosur_long"})
        == "camosur_alt"
    )
    assert message.next_nick(["camosur_long"], {"camosur_long"}) == "camosur_long01"


def test_next_nick_respects_casemapping():
    assert (
        message.next_nick(["Nick[A]", "other"], {"nick[a]"}, casemapping="ascii")
        == "other"
    )
    assert (
        message.next_nick(["Nick[A]", "other"], {"nick[a]"}, casemapping="rfc1459")
        == "Nick[A]"
    )


def test_next_nick_exhausted():
    tried = {"a"} | {f"a{n:02d}" for n in range(1, 100)}
    assert message.next_nick(["a"], tried, nicklen=9) is None


def test_nick_of_splits_only_at_the_bang():
    assert message.nick_of("n!u@h") == "n"
    assert message.nick_of("user@host") == "user@host"
    assert message.nick_of("message.example.net") == "message.example.net"
