"""Request and response shapes."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from foundation.api.text import Text
from products.claim_tracker.domain.claims import (
    MAX_CLAIM,
    MAX_EXPLANATION,
    MAX_LINK,
    Document,
    DocumentStatus,
    Ruling,
    Verdict,
    ruling,
)


class RulingIn(BaseModel):
    text: Text = Field(min_length=1, max_length=MAX_CLAIM)
    verdict: Verdict
    explanation: Text = Field(min_length=1, max_length=MAX_EXPLANATION)
    source_url: Text = Field(min_length=1, max_length=MAX_LINK)

    def ruling(self) -> Ruling:
        return ruling(self.text, self.verdict, self.explanation, self.source_url)


class CorrectionIn(RulingIn):
    version: int = Field(ge=1, le=2**31 - 1, description="The version you read. A newer one gives 409")


class ClaimOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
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


class SightingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    document_id: UUID
    title: str
    seen_at: datetime
    quote: str


class ImportOut(BaseModel):
    added: int
    skipped: list[str] = Field(description="Why rows were skipped, up to 50 of them")
    skipped_count: int


class SimilarOut(BaseModel):
    id: UUID
    text: str
    verdict: Verdict


class QueuedOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    text: str
    reasons: str
    created_at: datetime
    sightings: int = Field(description="Number of texts it was seen in")
    last_seen: datetime | None
    documents: list[str] = Field(description="Titles of the latest texts")
    similar: list[SimilarOut] = Field(description="Checked claims that may be the same")


class LinkIn(BaseModel):
    claim_id: UUID


class DocumentIn(BaseModel):
    title: Text = Field(default="", max_length=300)
    text: Text = Field(min_length=1, max_length=200_000)
    use_ai: bool = Field(default=False, description="Sends the text to Anthropic")


class AgainIn(BaseModel):
    use_ai: bool = False


class DocumentInfoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    status: DocumentStatus
    created_by: str
    created_at: datetime


class MatchOut(BaseModel):
    id: UUID
    text: str
    status: Literal["repeat", "possible"]
    score: float = Field(description="Word similarity, 0 to 1")
    similarity: float | None = Field(description="Similarity of meaning, if it is among the nearest claims")
    judged_by: Literal["rules", "meaning", "ai"]
    reason: str
    cautions: list[str]
    verdict: Verdict
    explanation: str
    source_url: str
    checked_on: date


class ResultOut(BaseModel):
    claim: str
    quote: str
    reasons: list[str]
    found_by: Literal["rules", "ai"]
    status: Literal["repeat", "possible", "new"]
    matches: list[MatchOut]


class DocumentOut(DocumentInfoOut):
    use_ai: bool
    error: str | None = Field(description="Why the check failed or worked without AI")
    can_check_again: bool
    results: list[ResultOut] = []
    notes: list[str] = []
    recorded: bool | None = Field(default=None, description="False if this exact text was counted before")

    @classmethod
    def of(cls, document: Document) -> DocumentOut:
        again = document.status is not DocumentStatus.WORKING and bool(document.text)
        return cls(**{**vars(document), **document.result, "can_check_again": again})
