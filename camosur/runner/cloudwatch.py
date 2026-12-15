"""CloudWatch for the runner: log shipping from a background thread, and metrics."""

import logging
import queue
import socket
import sys
import threading
import time
import traceback
from collections.abc import Callable
from datetime import UTC, datetime

MAX_MESSAGE = 4000
CUT = "\n...\n"
MAX_BATCH = 1000
MAX_BATCH_BYTES = 1_048_576 - 16_384
EVENT_OVERHEAD = 26
FLUSH_SECONDS = 5.0
MAX_BACKOFF = 300.0
RETRY_CODES = {"ThrottlingException", "ServiceUnavailableException"}
JOIN_SECONDS = 10.0
FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
NAMESPACE = "camosur"


def _aws_errors():
    from botocore.exceptions import BotoCoreError, ClientError

    return BotoCoreError, ClientError


def _clip(message: str) -> str:
    """Cuts the middle: a traceback ends with the exception that was raised."""
    if len(message) <= MAX_MESSAGE:
        return message
    head = (MAX_MESSAGE - len(CUT)) // 2
    tail = MAX_MESSAGE - len(CUT) - head
    return f"{message[:head]}{CUT}{message[-tail:]}"


class CloudWatchHandler(logging.Handler):
    """Buffers records and puts them in batches. A batch lost to the network,
    throttling or a missing stream is retried with backoff; one the service
    rejects is dropped. Each new kind of failure is written once to stderr."""

    def __init__(
        self, client, group: str, stream: str, interval: float = FLUSH_SECONDS
    ):
        super().__init__()
        self.client = client
        self.group = group
        self.stream = stream
        self.interval = interval
        self.delay = interval
        self.reported: set[str] = set()
        self.incoming: queue.SimpleQueue = queue.SimpleQueue()
        self.pending: list[dict] = []
        self.stream_ready = False
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.incoming.put(
                {
                    "timestamp": int(record.created * 1000),
                    "message": _clip(self.format(record)),
                }
            )
        except Exception:  # noqa: BLE001 - logging must never raise
            self.handleError(record)

    def close(self) -> None:
        self.stopping.set()
        self.thread.join(JOIN_SECONDS)
        super().close()

    def _run(self) -> None:
        while not self.stopping.wait(self.delay):
            self._flush()
        while self._flush():
            pass

    def _flush(self) -> bool:
        """Sends one batch; True when it left the buffer, sent or dropped."""
        while True:
            try:
                self.pending.append(self.incoming.get_nowait())
            except queue.Empty:
                break
        if not self.pending:
            return False
        batch = self._take()
        _, client_error = _aws_errors()
        try:
            self._put(batch)
        except _aws_errors() as error:
            return self._failed(error, len(batch), client_error)
        self.reported.clear()
        self.delay = self.interval
        del self.pending[: len(batch)]
        return True

    def _take(self) -> list[dict]:
        self.pending.sort(key=lambda event: event["timestamp"])
        size = 0
        count = 0
        for event in self.pending[:MAX_BATCH]:
            size += len(event["message"].encode()) + EVENT_OVERHEAD
            if size > MAX_BATCH_BYTES:
                break
            count += 1
        return self.pending[: max(count, 1)]

    def _failed(self, error: Exception, taken: int, client_error=None) -> bool:
        if client_error is None:
            _, client_error = _aws_errors()
        code = (
            error.response["Error"]["Code"]
            if isinstance(error, client_error)
            else type(error).__name__
        )
        if code not in self.reported:
            self.reported.add(code)
            print(f"logship: {code}", file=sys.stderr)
        self.delay = min(self.delay * 2, MAX_BACKOFF)
        if code == "ResourceNotFoundException":
            self.stream_ready = False
        dropped = (
            isinstance(error, client_error)
            and code not in RETRY_CODES
            and code != "ResourceNotFoundException"
        )
        if dropped:
            del self.pending[:taken]
        del self.pending[:-MAX_BATCH]
        return dropped

    def _put(self, batch: list[dict]) -> None:
        if not self.stream_ready:
            self._create_stream()
        self.client.put_log_events(
            logGroupName=self.group, logStreamName=self.stream, logEvents=batch
        )

    def _create_stream(self) -> None:
        _, client_error = _aws_errors()
        try:
            self.client.create_log_stream(
                logGroupName=self.group, logStreamName=self.stream
            )
        except client_error as error:
            if error.response["Error"]["Code"] != "ResourceAlreadyExistsException":
                raise
        self.stream_ready = True


# Fixed names, not module paths: the metric filters in terraform-aws-camosur match them exactly.
LOGGERS = {"relay": ("relay", "camosur"), "brain": ("brain",)}
CAUSED = "The above exception was the direct cause of the following exception:"
DURING = "During handling of the above exception, another exception occurred:"


def _previous(error: BaseException) -> tuple[BaseException | None, str]:
    """The exception behind `error`, and the interpreter's phrase joining them."""
    if error.__cause__ is not None:
        return error.__cause__, CAUSED
    return None if error.__suppress_context__ else error.__context__, DURING


def _stripped(error: BaseException) -> str:
    frames = "".join(traceback.format_tb(error.__traceback__))
    if frames:
        frames = f"Traceback (most recent call last):\n{frames}"
    kind = type(error)
    return f"{frames}{kind.__module__}.{kind.__qualname__}"


class RedactedFormatter(logging.Formatter):
    """Drops exception messages, which can quote what a model was sent."""

    def formatException(self, exc_info) -> str:
        error = exc_info[1]
        seen: set[int] = set()
        text = joint = ""
        while error is not None and id(error) not in seen:
            seen.add(id(error))
            text = f"{_stripped(error)}{joint}{text}"
            error, phrase = _previous(error)
            joint = f"\n\n{phrase}\n\n"
        return text

    def format(self, record: logging.LogRecord) -> str:
        copy = logging.makeLogRecord(record.__dict__)
        copy.exc_text = None
        return super().format(copy)


def ship_logs(client, group: str, side: str) -> CloudWatchHandler:
    """Ships the side's loggers (`LOGGERS`) and their children to stream
    `<host>/<side>/<start>`; the relay side includes the IRC client's `camosur`."""
    start = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    handler = CloudWatchHandler(client, group, f"{socket.gethostname()}/{side}/{start}")
    handler.setFormatter(RedactedFormatter(FORMAT))
    for name in LOGGERS[side]:
        logging.getLogger(name).addHandler(handler)
    return handler


def metric_publisher(client, name: str) -> Callable[..., None]:
    def put(value: float, timestamp: float | datetime | None = None) -> None:
        datum: dict = {"MetricName": name, "Value": value}
        if timestamp is not None:
            datum["Timestamp"] = (
                timestamp
                if isinstance(timestamp, datetime)
                else datetime.fromtimestamp(timestamp, UTC)
            )
        client.put_metric_data(Namespace=NAMESPACE, MetricData=[datum])

    return put
