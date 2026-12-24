"""Checking a text: find its claims, match them, and record where each was seen. The work runs in a job."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import asdict, replace
from typing import Any, TypeGuard
from uuid import UUID

from foundation.application.ports import Embedder, LanguageModel
from foundation.domain.errors import Conflict, InvalidInput, LimitReached, NotFound, Unavailable
from foundation.domain.plans import PLANS
from products.claim_tracker.domain.claims import Document, DocumentInfo, DocumentStatus
from products.claim_tracker.domain.extraction import (
    INSTRUCTIONS,
    MAX_AI_TEXT,
    AiClaims,
    FoundClaim,
    build_prompt,
    by_rules,
    verify,
)
from products.claim_tracker.domain.matching import (
    JUDGE_INSTRUCTIONS,
    SHOWN,
    Finding,
    Judgements,
    Matcher,
    add_meaning,
    judge_prompt,
    settle,
    undecided,
)
from products.claim_tracker.domain.text import is_latin, normal

from .library import Library
from .ports import ClaimUnit, ClaimUnits, SeenClaim

PRODUCT = "claim-tracker"
CHECK_JOB = "claim_tracker.check"
NO_DOCUMENT = "There is no such text."


class Checking:
    def __init__(self, units: ClaimUnits, library: Library, embedder: Embedder, model: LanguageModel):
        self._units, self._library, self._embedder, self._model = units, library, embedder, model

    async def start(self, org_id: UUID, actor: str, title: str, text: str, use_ai: bool) -> Document:
        if not text.strip():
            raise InvalidInput("Paste a speech, an article or a transcript first.")
        if not is_latin(text):
            raise InvalidInput("This text is not in Latin letters. The claim tracker reads English.")
        if use_ai:
            _check_length(text)
        async with self._units(org_id) as unit:
            await unit.store.lock()
            limit = PLANS[await unit.store.plan()].storage_items
            if await unit.store.count_documents() >= limit:
                raise LimitReached(f"Your plan keeps {limit:,} texts. Delete some or upgrade.")
            document_id = await unit.store.add_document(" ".join(title.split()) or "Untitled", text, use_ai, actor)
            await unit.jobs.add(CHECK_JOB, {"document_id": str(document_id), "run": 1}, org_id)
        return await self.get(org_id, document_id)

    async def start_again(self, org_id: UUID, document_id: UUID, use_ai: bool) -> Document:
        """For a text whose check failed or had no AI. The text of a complete check is no longer stored."""
        document = await self.get(org_id, document_id)
        if use_ai:
            _check_length(document.text)
        async with self._units(org_id) as unit:
            run = await unit.store.start_again(document_id, use_ai)
            if run is None:
                raise Conflict("This text is being checked, or its check is complete.")
            await unit.jobs.add(CHECK_JOB, {"document_id": str(document_id), "run": run}, org_id)
        return await self.get(org_id, document_id)

    async def get(self, org_id: UUID, document_id: UUID) -> Document:
        async with self._units(org_id) as unit:
            document = await unit.store.document(document_id)
        if document is None:
            raise NotFound(NO_DOCUMENT)
        return document

    async def documents(self, org_id: UUID, before: UUID | None, limit: int) -> list[DocumentInfo]:
        async with self._units(org_id) as unit:
            return await unit.store.documents(before, limit)

    async def delete(self, org_id: UUID, document_id: UUID) -> None:
        async with self._units(org_id) as unit:
            await unit.store.lock()
            await unit.store.forget_sightings(document_id)
            if not await unit.store.delete_document(document_id):
                raise NotFound(NO_DOCUMENT)

    async def check(self, org_id: UUID, document_id: UUID, run: int) -> None:
        async with self._units(org_id) as unit:
            document, plan = await unit.store.document(document_id), await unit.store.plan()
        if not _is_current(document, run):
            return
        await self._library.index(org_id)
        found, notes, error = await self._find(org_id, plan, document)
        findings = await self._match(org_id, found)
        if document.use_ai and error is None:
            findings, more, error = await self._judge(org_id, plan, findings)
            notes += more
        await self._record(org_id, document, findings, notes, error)

    async def give_up(self, org_id: UUID, document_id: UUID, run: int) -> None:
        async with self._units(org_id) as unit:
            await unit.store.fail_document(document_id, run, "The app failed while checking this text.")

    async def _find(
        self, org_id: UUID, plan: str, document: Document
    ) -> tuple[list[FoundClaim], list[str], str | None]:
        error = None
        if document.use_ai:
            try:
                reply = await self._model.structured(
                    org_id=org_id, plan=plan, product=PRODUCT, system=INSTRUCTIONS,
                    prompt=build_prompt(document.text), schema=AiClaims,
                )
                return *await asyncio.to_thread(verify, reply, document.text), None
            except (LimitReached, Unavailable) as e:
                error = e.message
        return *await asyncio.to_thread(by_rules, document.text), error

    async def _match(self, org_id: UUID, found: Sequence[FoundClaim]) -> list[Finding]:
        if not found:
            return []
        async with self._units(org_id) as unit:
            known = await unit.store.claim_texts()
        if not known:
            return [Finding(claim) for claim in found]
        by_words = await asyncio.to_thread(_find_all, known, [c.text for c in found])
        vectors = await self._embedder.embed([c.text for c in found])
        findings = []
        for claim, matches, vector in zip(found, by_words, vectors, strict=True):
            async with self._units(org_id) as unit:
                near = await unit.store.nearest(vector, SHOWN)
            findings.append(Finding(claim, add_meaning(claim.text, matches, near)))
        return findings

    async def _judge(
        self, org_id: UUID, plan: str, findings: list[Finding]
    ) -> tuple[list[Finding], list[str], str | None]:
        places = undecided(findings)
        if not places:
            return findings, [], None
        try:
            reply = await self._model.structured(
                org_id=org_id, plan=plan, product=PRODUCT, system=JUDGE_INSTRUCTIONS,
                prompt=judge_prompt(findings, places), schema=Judgements,
            )
        except (LimitReached, Unavailable) as e:
            return findings, [], e.message
        settled, notes = list(findings), []
        for number, judgement in {j.number: j for j in reply.judgements}.items():
            if 1 <= number <= len(places):
                place = places[number - 1]
                settled[place], note = settle(findings[place], judgement)
                notes += [note] if note else []
        return settled, notes, None

    async def _record(
        self, org_id: UUID, document: Document, findings: list[Finding], notes: list[str], error: str | None
    ) -> None:
        digest = hashlib.sha256(normal(document.text).encode()).hexdigest()
        async with self._units(org_id) as unit:
            await unit.store.lock()
            if not _is_current(await unit.store.document(document.id), document.run):
                return
            rulings = await unit.store.rulings([m.id for f in findings for m in f.matches])
            # A claim that was deleted since the comparison is no longer a match.
            findings = [replace(f, matches=[m for m in f.matches if m.id in rulings]) for f in findings]
            new_text = not await unit.store.recorded_before(document.id, digest)
            await unit.store.forget_sightings(document.id)
            if new_text:
                left_out = await self._file(unit, document.id, findings)
                if left_out:
                    notes = [*notes, f"The queue is full, so {left_out} new claims were not added to it."]
            await unit.store.finish_document(
                document.id, document.run, digest=digest, recorded=new_text, keep_text=error is not None, error=error,
                result={"results": [_plain(f, rulings) for f in findings], "notes": notes},
            )

    async def _file(self, unit: ClaimUnit, document_id: UUID, findings: Sequence[Finding]) -> int:
        """Link repeats to their checked claim, and put everything else in the queue once."""
        room = PLANS[await unit.store.plan()].storage_items - await unit.store.count_open()
        others = [f for f in findings if f.status != "repeat"]
        waiting = await unit.store.open_texts() if others else []
        repeats = await asyncio.to_thread(_find_all, waiting, [f.claim.text for f in others])
        seen = [SeenClaim(f.claim.quote, claim_id=f.matches[0].id) for f in findings if f.status == "repeat"]
        added: list[tuple[UUID, str]] = []
        left_out = 0
        for finding, matches in zip(others, repeats, strict=True):
            same = next((m.id for m in matches if m.status == "repeat"), None)
            if same is None and added:
                again = await asyncio.to_thread(Matcher(added).find, finding.claim.text)
                same = next((m.id for m in again if m.status == "repeat"), None)
            if same is None:
                if len(added) >= room:
                    left_out += 1
                    continue
                similar = [m.id for m in finding.matches]
                same = await unit.store.enqueue(finding.claim.text, "; ".join(finding.claim.reasons), similar)
                added.append((same, finding.claim.text))
            seen.append(SeenClaim(finding.claim.quote, queue_id=same))
        await unit.store.add_sightings(document_id, seen)
        return left_out


def _is_current(document: Document | None, run: int) -> TypeGuard[Document]:
    return document is not None and document.status is DocumentStatus.WORKING and document.run == run


def _check_length(text: str) -> None:
    if len(text) > MAX_AI_TEXT:
        raise InvalidInput(f"The AI reads up to {MAX_AI_TEXT:,} characters. Split the text, or use the rules.")


def _find_all(known: Sequence[tuple[UUID, str]], texts: Sequence[str]) -> list[Any]:
    matcher = Matcher(known)
    return [matcher.find(text) for text in texts]


def _plain(finding: Finding, rulings: Mapping[UUID, Mapping[str, Any]]) -> dict[str, Any]:
    claim = finding.claim
    return {
        "claim": claim.text, "quote": claim.quote, "reasons": claim.reasons, "found_by": claim.found_by,
        "status": finding.status,
        "matches": [{**asdict(m), **rulings[m.id], "id": str(m.id)} for m in finding.matches],
    }
