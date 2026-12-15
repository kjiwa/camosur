from camosur.shared.events import Event


def test_event_item_carries_only_set_fields():
    event = Event("CTCP", "a!~a@h", command="VERSION", target="camosur")
    assert event.to_item() == {
        "kind": "CTCP",
        "source": "a!~a@h",
        "command": "VERSION",
        "target": "camosur",
    }


def test_event_item_marks_the_relay_own_lines():
    item = Event("PRIVMSG", "camosur", text="hi", self_line=True).to_item()
    assert item == {"kind": "PRIVMSG", "source": "camosur", "text": "hi", "self": True}


def test_event_item_carries_account_when_set():
    item = Event("say", "a!~a@h", text="hi", account="alice").to_item()
    assert item == {
        "kind": "say",
        "source": "a!~a@h",
        "text": "hi",
        "account": "alice",
    }


def test_event_item_carries_opener_only_when_set():
    opener = Event("say", "camosur", text="hi", self_line=True, opener=True)

    assert opener.to_item()["opener"] is True
    assert "opener" not in Event("say", "camosur", text="hi").to_item()


def test_event_item_carries_reply_to_when_set():
    item = Event(
        "say", "camosur", text="hi", self_line=True, reply_to="frank"
    ).to_item()
    assert item == {
        "kind": "say",
        "source": "camosur",
        "text": "hi",
        "self": True,
        "reply_to": "frank",
    }
