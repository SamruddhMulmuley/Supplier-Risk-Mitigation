"""Small helpers for the sentences the app writes (Batch 15): one date style everywhere, and real plurals."""
from __future__ import annotations

from datetime import date


def day(d) -> str:
    """A date in sentences and titles, the way the UI shows dates: 'Tue, Dec 8'."""
    if d is None:
        return "unknown"
    if isinstance(d, str):
        d = date.fromisoformat(d[:10])
    return f"{d:%a}, {d:%b} {d.day}"


def plural(n, word: str, many: str | None = None) -> str:
    """'1 part', '4 parts'; 'many' for irregular plurals."""
    num = f"{n:,}" if isinstance(n, int) else f"{n:,g}"
    return f"{num} {word if n == 1 else (many or word + 's')}"


def verb(n, one: str, many: str) -> str:
    """'is'/'are', 'runs'/'run' to agree with a count."""
    return one if n == 1 else many
