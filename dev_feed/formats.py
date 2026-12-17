"""How dev-feed writes times and short texts."""

from datetime import UTC, datetime


def iso(value: str) -> str:
    """Normalise a host timestamp to UTC `YYYY-MM-DDTHH:MM:SSZ`."""
    return datetime.fromisoformat(value).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def first_line(text: str | None) -> str:
    return (text or "").strip().splitlines()[0] if (text or "").strip() else ""
