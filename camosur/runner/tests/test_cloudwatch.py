import ast
import logging
import sys
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

from camosur.runner.cloudwatch import (
    EVENT_OVERHEAD,
    LOGGERS,
    MAX_BACKOFF,
    MAX_BATCH_BYTES,
    MAX_MESSAGE,
    CloudWatchHandler,
    RedactedFormatter,
    metric_publisher,
    ship_logs,
)


class FakeLogs:
    def __init__(self):
        self.streams = []
        self.batches = []
        self.fail = 0
        self.code = "ThrottlingException"

    def create_log_stream(self, logGroupName, logStreamName):
        self.streams.append((logGroupName, logStreamName))

    def put_log_events(self, logGroupName, logStreamName, logEvents):
        if self.fail:
            self.fail -= 1
            raise ClientError({"Error": {"Code": self.code}}, "PutLogEvents")
        self.batches.append((logGroupName, logStreamName, logEvents))


def detach(side, shipper):
    for name in LOGGERS[side]:
        logging.getLogger(name).removeHandler(shipper)
    shipper.close()


def record(message, created=1_800_000_000.0):
    made = logging.LogRecord("relay", logging.INFO, __file__, 1, message, None, None)
    made.created = created
    return made


@pytest.fixture
def client():
    return FakeLogs()


def handler_for(client):
    handler = CloudWatchHandler(client, "/x/relay", "host/1", interval=0.01)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    return handler


def test_close_ships_buffered_records_in_order(client):
    handler = handler_for(client)
    handler.handle(record("one", 1_800_000_001.0))
    handler.handle(record("two", 1_800_000_002.0))
    handler.close()
    assert client.streams == [("/x/relay", "host/1")]
    ((group, stream, events),) = client.batches
    assert (group, stream) == ("/x/relay", "host/1")
    assert [e["message"] for e in events] == ["INFO one", "INFO two"]
    assert events[0]["timestamp"] == 1_800_000_001_000


def test_long_message_is_truncated(client):
    handler = handler_for(client)
    handler.handle(record("x" * (MAX_MESSAGE * 2)))
    handler.close()
    assert len(client.batches[0][2][0]["message"]) == MAX_MESSAGE


def test_truncation_keeps_both_ends_of_a_long_message(client):
    handler = handler_for(client)
    handler.handle(record("first" + "x" * (MAX_MESSAGE * 2) + "last"))
    handler.close()
    message = client.batches[0][2][0]["message"]
    assert len(message) == MAX_MESSAGE
    assert message.startswith("INFO first") and message.endswith("last")
    assert "\n...\n" in message


def test_failed_put_is_retried_with_the_next_batch(client):
    client.fail = 1
    handler = handler_for(client)
    handler.handle(record("kept"))
    handler._flush()
    assert client.batches == []
    handler.handle(record("later"))
    handler.close()
    messages = [e["message"] for batch in client.batches for e in batch[2]]
    assert messages == ["INFO kept", "INFO later"]


def test_an_unreachable_service_never_raises_into_the_caller(client):
    client.fail = 100
    handler = handler_for(client)
    handler.handle(record("lost"))
    handler.close()
    assert client.batches == []


def test_no_records_means_no_calls(client):
    handler_for(client).close()
    assert client.streams == [] and client.batches == []


def test_batches_stay_under_the_byte_limit(client):
    handler = handler_for(client)
    for number in range(300):
        handler.handle(record("x" * MAX_MESSAGE, 1_800_000_000.0 + number))
    handler.close()
    assert len(client.batches) >= 2
    for _, _, events in client.batches:
        size = sum(len(e["message"].encode()) + EVENT_OVERHEAD for e in events)
        assert size <= MAX_BATCH_BYTES
    assert sum(len(batch[2]) for batch in client.batches) == 300


def test_a_rejected_batch_is_dropped_not_retried(client, capsys):
    client.fail = 1
    client.code = "InvalidParameterException"
    handler = handler_for(client)
    handler.handle(record("bad"))
    handler._flush()
    handler.handle(record("good"))
    handler.close()
    messages = [e["message"] for batch in client.batches for e in batch[2]]
    assert messages == ["INFO good"]
    assert "InvalidParameterException" in capsys.readouterr().err


def test_failures_back_off_and_report_each_kind_once(client, capsys):
    client.fail = 100
    handler = handler_for(client)
    handler.handle(record("a"))
    handler._flush()
    handler._flush()
    handler._flush()
    assert handler.delay > handler.interval
    assert handler.delay <= MAX_BACKOFF
    assert capsys.readouterr().err.count("ThrottlingException") == 1
    client.fail = 0
    handler._flush()
    assert handler.delay == handler.interval
    handler.close()


def test_a_formatting_failure_goes_to_handle_error(client, monkeypatch):
    handler = handler_for(client)
    seen = []
    monkeypatch.setattr(handler, "handleError", seen.append)
    monkeypatch.setattr(handler, "format", lambda record: 1 / 0)
    handler.emit(record("x"))
    handler.close()
    assert len(seen) == 1


def test_each_side_ships_to_its_own_stream_under_the_host(monkeypatch):
    monkeypatch.setattr("socket.gethostname", lambda: "box")
    logs = FakeLogs()
    shippers = [ship_logs(logs, "/x/logs", side) for side in ("relay", "brain")]
    try:
        logging.getLogger("relay").error("from relay")
        logging.getLogger("brain.reflect").error("from reflect")
    finally:
        for side, shipper in zip(("relay", "brain"), shippers, strict=True):
            detach(side, shipper)
    sent = {
        stream: [e["message"] for e in events] for _, stream, events in logs.batches
    }
    assert sorted(stream.rsplit("/", 1)[0] for stream in sent) == [
        "box/brain",
        "box/relay",
    ]
    by_side = {stream.split("/")[1]: messages for stream, messages in sent.items()}
    assert len(by_side["relay"]) == 1 and by_side["relay"][0].endswith(
        "ERROR relay from relay"
    )
    assert by_side["brain"][0].endswith("ERROR brain.reflect from reflect")


def test_botocore_records_are_not_shipped(caplog):
    caplog.set_level("INFO")
    logs = FakeLogs()
    shipper = ship_logs(logs, "/x/logs", "relay")
    try:
        logging.getLogger("botocore.credentials").info("Found credentials")
        logging.getLogger("relay").info("kept")
    finally:
        detach("relay", shipper)
    messages = [e["message"] for batch in logs.batches for e in batch[2]]
    assert len(messages) == 1 and messages[0].endswith("kept")


def test_the_relay_ships_the_irc_client_records_and_the_brain_does_not():
    logs = FakeLogs()
    relay = ship_logs(logs, "/x/logs", "relay")
    brain = ship_logs(logs, "/x/logs", "brain")
    try:
        logging.getLogger("camosur.irc.client").warning("registered")
    finally:
        detach("relay", relay)
        detach("brain", brain)
    sent = {stream.split("/")[1]: events for _, stream, events in logs.batches}
    assert list(sent) == ["relay"]
    assert sent["relay"][0]["message"].endswith("WARNING camosur.irc.client registered")


def test_metric_publisher_puts_the_named_metric_in_the_camosur_namespace():
    from datetime import UTC, datetime

    calls = []

    class Client:
        def put_metric_data(self, **kwargs):
            calls.append(kwargs)

    metric_publisher(Client(), "SiteUp")(1, 1763683200.0)
    metric_publisher(Client(), "SpendToday")(0.25)
    assert calls == [
        {
            "Namespace": "camosur",
            "MetricData": [
                {
                    "MetricName": "SiteUp",
                    "Value": 1,
                    "Timestamp": datetime(2025, 11, 21, 0, 0, tzinfo=UTC),
                }
            ],
        },
        {
            "Namespace": "camosur",
            "MetricData": [{"MetricName": "SpendToday", "Value": 0.25}],
        },
    ]


class First(Exception):
    pass


class Second(Exception):
    pass


def raise_chain(inner, outer):
    try:
        raise First(inner)
    except First as error:
        raise Second(outer) from error


def caught(call, *args):
    try:
        call(*args)
    except Exception:  # noqa: BLE001 - the test formats whatever was raised
        return sys.exc_info()


def failure(exc_info, stack_info=None):
    return logging.LogRecord(
        "brain",
        logging.ERROR,
        __file__,
        1,
        "failed",
        None,
        exc_info,
        sinfo=stack_info,
    )


def qualified(kind):
    return f"{kind.__module__}.{kind.__qualname__}"


def test_redacted_tracebacks_keep_types_and_frames_without_messages():
    made = failure(caught(raise_chain, "secret-a", "secret-b"))
    plain = logging.Formatter().format(made)
    cached = made.exc_text

    text = RedactedFormatter().format(made)

    assert "secret-a" not in text and "secret-b" not in text
    assert text.index(qualified(First)) < text.index(qualified(Second))
    assert 'File "' in text and "in raise_chain" in text
    assert made.exc_text == cached
    assert "secret-a" in plain and "secret-b" in cached


def raise_while_handling(inner, outer):
    try:
        raise First(inner)
    except First:
        raise Second(outer)  # noqa: B904 - the implicit context is under test


@pytest.mark.parametrize(
    "raiser, phrase",
    [
        (raise_chain, "The above exception was the direct cause of the following"),
        (raise_while_handling, "During handling of the above exception, another"),
    ],
)
def test_redacted_tracebacks_have_the_interpreters_shape(raiser, phrase):
    exc_info = caught(raiser, "secret-a", "secret-b")
    plain = logging.Formatter().formatException(exc_info)
    (joint,) = [line for line in plain.splitlines() if line.startswith(phrase)]

    text = RedactedFormatter().formatException(exc_info)

    header = "Traceback (most recent call last):\n  File "
    inner, outer = text.split(f"\n\n{joint}\n\n")
    assert inner.startswith(header) and inner.endswith(qualified(First))
    assert outer.startswith(header) and outer.endswith(qualified(Second))


def test_redaction_ends_on_a_cause_cycle_and_keeps_the_stack():
    first, second = First("secret-a"), Second("secret-b")
    first.__cause__, second.__cause__ = second, first
    made = failure((Second, second, None), stack_info="Stack (kept)")

    text = RedactedFormatter().format(made)

    assert "secret-" not in text
    assert text.count(qualified(First)) == text.count(qualified(Second)) == 1
    assert text.endswith("Stack (kept)")


def test_redaction_drops_the_messages_inside_an_exception_group():
    group = ExceptionGroup("secret-group", [First("secret-a")])

    text = RedactedFormatter().format(failure((ExceptionGroup, group, None)))

    assert "secret-" not in text
    assert "builtins.ExceptionGroup" in text


def test_shipped_records_are_redacted():
    shipper = ship_logs(FakeLogs(), "/x/logs", "relay")
    detach("relay", shipper)
    assert isinstance(shipper.formatter, RedactedFormatter)


LOG_METHODS = {"debug", "info", "warning", "error", "exception", "critical", "log"}
# The server's ERROR reason is the diagnostic the line exists to carry.
ALLOWED = {
    ("camosur/relay/supervisor.py", "session ended network=%s error=%s detail=%s")
}


def mentions(node, name):
    if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "type":
        return False
    if isinstance(node, ast.Name) and node.id == name:
        return True
    return any(mentions(child, name) for child in ast.iter_child_nodes(node))


def logs_the_exception(call, name):
    return (
        isinstance(call, ast.Call)
        and getattr(call.func, "attr", None) in LOG_METHODS
        and any(mentions(passed, name) for passed in [*call.args, *call.keywords])
    )


def test_the_scan_sees_the_generic_log_method():
    call = ast.parse('LOG.log(10, "%s", error)').body[0].value
    assert logs_the_exception(call, "error")


def test_no_log_call_passes_a_caught_exception():
    """Does not follow values assigned from the exception."""
    root = Path(__file__).resolve().parents[3]
    found = {
        (path.relative_to(root).as_posix(), getattr(call.args[0], "value", None))
        for package in ("camosur",)
        for path in (root / package).rglob("*.py")
        for handler in ast.walk(ast.parse(path.read_text()))
        if isinstance(handler, ast.ExceptHandler) and handler.name
        for statement in handler.body
        for call in ast.walk(statement)
        if logs_the_exception(call, handler.name)
    }
    assert found - ALLOWED == set()


def logger_names(root):
    """Each module logger as (path, name); `__name__` resolves to the module's."""
    for path in sorted((root / "camosur").rglob("*.py")):
        if "tests" in path.parts:
            continue
        module = ".".join(path.relative_to(root).with_suffix("").parts)
        module = module.removesuffix(".__init__")
        for call in ast.walk(ast.parse(path.read_text())):
            if not (
                isinstance(call, ast.Call)
                and getattr(call.func, "attr", None) == "getLogger"
                and len(call.args) == 1
            ):
                continue
            arg = call.args[0]
            if isinstance(arg, ast.Name) and arg.id == "__name__":
                yield path.relative_to(root).as_posix(), module
            elif isinstance(arg, ast.Constant):
                yield path.relative_to(root).as_posix(), arg.value


def test_every_module_logger_is_one_the_sides_ship():
    """terraform-aws-camosur's metric filters match these names exactly."""
    root = Path(__file__).resolve().parents[3]
    sides = {name for names in LOGGERS.values() for name in names} - {"camosur"}
    stray = [
        f"{path}: {name}"
        for path, name in logger_names(root)
        if name.split(".")[0] not in sides and not name.startswith("camosur.irc")
    ]
    assert stray == []
