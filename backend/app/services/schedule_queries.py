from __future__ import annotations

import base64
import binascii
import json
from datetime import datetime


class InvalidScheduleCursor(ValueError):
    pass


class InvalidScheduleRange(ValueError):
    pass


def validate_aware_range(
    start: datetime | None,
    end: datetime | None,
    start_name: str,
    end_name: str,
) -> None:
    for value, name in ((start, start_name), (end, end_name)):
        if value is not None and value.utcoffset() is None:
            raise InvalidScheduleRange(f"{name} must include a timezone offset")
    if start is not None and end is not None and start >= end:
        raise InvalidScheduleRange(f"{start_name} must be before {end_name}")


def encode_cursor(payload: dict[str, str | bool | None]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str, expected_kind: str) -> dict:
    try:
        padding = "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(cursor + padding))
        if not isinstance(payload, dict) or payload.get("kind") != expected_kind:
            raise ValueError
        return payload
    except (ValueError, TypeError, json.JSONDecodeError, binascii.Error, UnicodeDecodeError) as exc:
        raise InvalidScheduleCursor("Invalid pagination cursor") from exc


def cursor_datetime(value: object) -> datetime:
    if not isinstance(value, str):
        raise InvalidScheduleCursor("Invalid pagination cursor")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise InvalidScheduleCursor("Invalid pagination cursor") from exc
    if parsed.utcoffset() is None:
        raise InvalidScheduleCursor("Invalid pagination cursor")
    return parsed
