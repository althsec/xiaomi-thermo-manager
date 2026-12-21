"""Progress log shared by every operation; the terminal app redirects it into its log pane.

Every message passes through `printable()`: whatever a device managed to get into a message, a log line stays one
line with no terminal escape sequences. Call sites still wrap device text in `quoted()` to mark and shorten it.
"""

import time
from collections.abc import Callable

from xiaomi_thermo_manager.safe_text import printable

LogSink = Callable[[str], None]
TIMESTAMP_FORMAT = "%H:%M:%S"


def print_with_timestamp(message: str) -> None:
    print(time.strftime(TIMESTAMP_FORMAT), message, flush=True)


_active_sinks: list[LogSink] = [print_with_timestamp]


def log(message: str) -> None:
    _active_sinks[-1](printable(message))


def set_log_sink(sink: LogSink) -> None:
    _active_sinks.append(sink)
