"""Checked claims, the queue of new ones, and the texts they were found in."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from foundation.domain.errors import InvalidInput
from foundation.domain.files import read_table

from .text import normal

MAX_CLAIM, MAX_EXPLANATION, MAX_LINK = 2000, 5000, 2000
MAX_ROWS = 5000
COLUMNS = ("claim", "verdict", "explanation", "source_url", "checked_on")
_LINK = re.compile(r"https?://[^\s/]+\S*")


class Verdict(StrEnum):
    TRUE = "true"
    MOSTLY_TRUE = "mostly true"
    MISLEADING = "misleading"
    FALSE = "false"
    UNPROVEN = "unproven"


@dataclass(frozen=True)
class Ruling:
    """What a person decided about a claim. Only `ruling` makes one."""

    text: str
    verdict: Verdict
    explanation: str
    source_url: str
    checked_on: date

    @property
    def key(self) -> str:
        return normal(self.text)


@dataclass(frozen=True)
class CheckedClaim:
    id: UUID
    text: str
    verdict: Verdict
    explanation: str
    source_url: str
    checked_on: date
    version: int
    updated_by: str
    sightings: int
    last_seen: datetime | None


@dataclass(frozen=True)
class Sighting:
    document_id: UUID
    title: str
    seen_at: datetime
    quote: str


@dataclass(frozen=True)
class QueuedClaim:
    id: UUID
    text: str
    reasons: str
    created_at: datetime
    sightings: int
    last_seen: datetime | None
    documents: Sequence[str]
    similar: Sequence[Mapping[str, Any]]  # checked claims that may be the same


class DocumentStatus(StrEnum):
    WORKING = "working"
    READY = "ready"
    FAILED = "failed"


@dataclass(frozen=True)
class DocumentInfo:
    id: UUID
    title: str
    status: DocumentStatus
    created_by: str
    created_at: datetime


@dataclass(frozen=True)
class Document(DocumentInfo):
    text: str  # Emptied when the check is complete.
    use_ai: bool
    run: int
    error: str | None
    result: Mapping[str, Any] = field(default_factory=dict)


def ruling(text: str, verdict: str, explanation: str, source_url: str, checked_on: str = "") -> Ruling:
    text, explanation, source_url = " ".join(text.split()), explanation.strip(), source_url.strip()
    if not normal(text):
        raise InvalidInput("The claim needs words in Latin letters.")
    if verdict.strip().lower() not in set(Verdict):
        raise InvalidInput(f"The verdict must be one of: {', '.join(Verdict)}.")
    if not explanation:
        raise InvalidInput("An explanation is required.")
    if not _LINK.fullmatch(source_url):
        raise InvalidInput("A source link that starts with http:// or https:// is required.")
    for name, value, limit in (
        ("claim", text, MAX_CLAIM), ("explanation", explanation, MAX_EXPLANATION), ("source link", source_url, MAX_LINK)
    ):
        if len(value) > limit:
            raise InvalidInput(f"The {name} is longer than {limit:,} characters.")
    try:
        day = date.fromisoformat(checked_on.strip()) if checked_on.strip() else date.today()
    except ValueError as e:
        raise InvalidInput("The date must look like 2026-03-14.") from e
    return Ruling(text, Verdict(verdict.strip().lower()), explanation, source_url, day)


def read_rulings(data: bytes) -> tuple[dict[int, Ruling], list[str]]:
    """Valid rows by their number, and why each other row was skipped."""
    columns, rows = read_table(data)
    if missing := [c for c in COLUMNS[:4] if c not in columns]:
        raise InvalidInput(f"The CSV needs these columns: {', '.join(missing)}.")
    good: dict[int, Ruling] = {}
    skipped, seen = [], set()
    for number, row in enumerate(rows, 2):
        if number > MAX_ROWS + 1:
            raise InvalidInput(f"Import at most {MAX_ROWS:,} rows at a time.")
        try:
            found = ruling(*(row.get(c, "") for c in COLUMNS))
        except InvalidInput as e:
            skipped.append(f"Row {number}: {e.message}")
            continue
        if found.key in seen:
            skipped.append(f"Row {number}: this claim is in the file twice.")
            continue
        seen.add(found.key)
        good[number] = found
    return good, skipped
