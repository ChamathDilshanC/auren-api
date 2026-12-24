"""
Module: logging.py

Description:
    Logging setup with a compact key=value formatter so request and error events
    stay greppable. Only safe context is ever attached (method, path, status,
    duration, error type) — never headers, tokens or bodies.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-24
"""

import logging
import sys
from datetime import UTC, datetime

_STANDARD_ATTRS = frozenset(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}


class KeyValueFormatter(logging.Formatter):
    """Render records as `ts=… level=… logger=… event=… key=value…` lines."""

    def format(self, record: logging.LogRecord) -> str:
        """Format one record, appending any `extra=` fields as key=value pairs.

        Args:
            record: The log record to render.

        Returns:
            The formatted single-line message (plus traceback when present).
        """
        timestamp = datetime.fromtimestamp(record.created, tz=UTC).isoformat(
            timespec="milliseconds"
        )
        parts = [
            f"ts={timestamp}",
            f"level={record.levelname}",
            f"logger={record.name}",
            f"event={record.getMessage()}",
        ]
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                parts.append(f"{key}={value}")
        line = " ".join(parts)
        if record.exc_info:
            line = f"{line}\n{self.formatException(record.exc_info)}"
        return line


def configure_logging(level: str) -> None:
    """Install the key=value formatter on the `auren` logger hierarchy.

    Args:
        level: Minimum level name, for example "INFO".
    """
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(KeyValueFormatter())
    root = logging.getLogger("auren")
    root.handlers = [handler]
    root.setLevel(level)
    root.propagate = False
