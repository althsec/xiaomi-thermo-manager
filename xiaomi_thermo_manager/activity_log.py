"""Progress log shared by every operation; the terminal app redirects it into its log pane."""

import time
from collections.abc import Callable

LogSink = Callable[[str], None]
TIMESTAMP_FORMAT = "%H:%M:%S"


def print_with_timestamp(message: str) -> None:
    print(time.strftime(TIMESTAMP_FORMAT), message, flush=True)


_active_sinks: list[LogSink] = [print_with_timestamp]


def log(message: str) -> None:
    _active_sinks[-1](message)


def set_log_sink(sink: LogSink) -> None:
    _active_sinks.append(sink)
