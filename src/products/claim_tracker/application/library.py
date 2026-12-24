"""Checked claims, and the queue of claims that wait for a check."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from uuid import UUID

from foundation.application.ports import Embedder
from foundation.domain.errors import Conflict, LimitReached, NotFound
from foundation.domain.files import write_table
from foundation.domain.plans import PLANS
from products.claim_tracker.domain.claims import (
    COLUMNS,
    CheckedClaim,
    QueuedClaim,
    Ruling,
    Sighting,
    read_rulings,
)

from .ports import ClaimUnit, ClaimUnits

INDEX_JOB = "claim_tracker.index"
BATCH = 64
NO_CLAIM, NO_ENTRY = "There is no such checked claim.", "There is no such claim in the queue."
HANDLED = "Someone already handled this claim."
EXISTS = "This claim is already among your checked claims."


class Library:
    def __init__(self, units: ClaimUnits, embedder: Embedder):
        self._units, self._embedder = units, embedder

    async def add(self, org_id: UUID, actor: str, ruling: Ruling) -> CheckedClaim:
        async with self._units(org_id) as unit:
            claim_id = await _add(unit, org_id, ruling, actor)
        return await self.get(org_id, claim_id)

    async def import_csv(self, org_id: UUID, actor: str, data: bytes) -> tuple[int, list[str]]:
        rulings, skipped = await asyncio.to_thread(read_rulings, data)
        async with self._units(org_id) as unit:
            await unit.store.lock()
            added = await unit.store.add_claims(list(rulings.values()), actor)
            await _check_limit(unit)
            if added:
                await unit.jobs.add(INDEX_JOB, {}, org_id)
        skipped += [f"Row {n}: this claim is already checked." for n, r in rulings.items() if r.key not in added]
        return len(added), skipped

    async def export_csv(self, org_id: UUID) -> str:
        async with self._units(org_id) as unit:
            rulings = await unit.store.all_rulings()
        rows = ((r.text, r.verdict.value, r.explanation, r.source_url, r.checked_on.isoformat()) for r in rulings)
        return await asyncio.to_thread(write_table, [COLUMNS, *rows])

    async def get(self, org_id: UUID, claim_id: UUID) -> CheckedClaim:
        async with self._units(org_id) as unit:
            claim = await unit.store.claim(claim_id)
        if claim is None:
            raise NotFound(NO_CLAIM)
        return claim

    async def list(self, org_id: UUID, query: str, before: UUID | None, limit: int) -> list[CheckedClaim]:
        async with self._units(org_id) as unit:
            return await unit.store.claims(query.strip(), before, limit)

    async def correct(self, org_id: UUID, claim_id: UUID, version: int, actor: str, ruling: Ruling) -> CheckedClaim:
        await self.get(org_id, claim_id)
        async with self._units(org_id) as unit:
            await unit.store.lock()
            changed = await unit.store.correct(claim_id, version, ruling, actor)
            if changed is None:
                raise Conflict("Another checked claim already has this text.")
            if not changed:
                raise Conflict("Someone changed this claim. Open it again to see the new version.")
            await unit.jobs.add(INDEX_JOB, {}, org_id)
        return await self.get(org_id, claim_id)

    async def delete(self, org_id: UUID, claim_id: UUID) -> None:
        async with self._units(org_id) as unit:
            await unit.store.lock()
            if not await unit.store.delete_claim(claim_id):
                raise NotFound(NO_CLAIM)

    async def sightings(self, org_id: UUID, claim_id: UUID, before: UUID | None, limit: int) -> Sequence[Sighting]:
        await self.get(org_id, claim_id)
        async with self._units(org_id) as unit:
            return await unit.store.sightings(claim_id, before, limit)

    # Queue

    async def queue(self, org_id: UUID, before: UUID | None, limit: int) -> Sequence[QueuedClaim]:
        async with self._units(org_id) as unit:
            return await unit.store.queue(before, limit)

    async def resolve(self, org_id: UUID, queue_id: UUID, actor: str, ruling: Ruling) -> CheckedClaim:
        """Move a queued claim, and everywhere it was seen, to the checked claims."""
        async with self._units(org_id) as unit:
            await _find_entry(unit, queue_id)
            claim_id = await _add(unit, org_id, ruling, actor)
            if not await unit.store.close_queued(queue_id, "checked", claim_id, actor):
                raise Conflict(HANDLED)
        return await self.get(org_id, claim_id)

    async def link(self, org_id: UUID, queue_id: UUID, claim_id: UUID, actor: str) -> None:
        """A person decided that a queued claim repeats a checked one."""
        async with self._units(org_id) as unit:
            await _find_entry(unit, queue_id)
            await unit.store.lock()
            if await unit.store.claim(claim_id) is None:
                raise NotFound(NO_CLAIM)
            if not await unit.store.close_queued(queue_id, "checked", claim_id, actor):
                raise Conflict(HANDLED)

    async def dismiss(self, org_id: UUID, queue_id: UUID, actor: str) -> None:
        async with self._units(org_id) as unit:
            await _find_entry(unit, queue_id)
            if not await unit.store.close_queued(queue_id, "dismissed", None, actor):
                raise Conflict(HANDLED)

    async def index(self, org_id: UUID) -> None:
        """Safe to repeat: only claims without an embedding are left to do."""
        while True:
            async with self._units(org_id) as unit:
                waiting = await unit.store.without_embedding(BATCH)
            if not waiting:
                return
            vectors = await self._embedder.embed([text for _, text in waiting])
            async with self._units(org_id) as unit:
                await unit.store.save_embeddings(
                    [(key, text, vector) for (key, text), vector in zip(waiting, vectors, strict=True)]
                )


async def _add(unit: ClaimUnit, org_id: UUID, ruling: Ruling, actor: str) -> UUID:
    await unit.store.lock()
    added = await unit.store.add_claims([ruling], actor)
    if not added:
        raise Conflict(EXISTS)
    await _check_limit(unit)
    await unit.jobs.add(INDEX_JOB, {}, org_id)
    return added[ruling.key]


async def _check_limit(unit: ClaimUnit) -> None:
    """After adding, in the same transaction, so that nothing is kept above the limit."""
    limit = PLANS[await unit.store.plan()].storage_items
    if await unit.store.count_claims() > limit:
        raise LimitReached(f"Your plan keeps {limit:,} checked claims. Delete some or upgrade.")


async def _find_entry(unit: ClaimUnit, queue_id: UUID) -> None:
    if not await unit.store.queued_exists(queue_id):
        raise NotFound(NO_ENTRY)
