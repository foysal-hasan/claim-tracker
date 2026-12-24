"""Claims in Postgres. Row-level security limits every query to one organization, and every query names it."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from pgvector import Vector
from psycopg.types.json import Jsonb

from foundation.infrastructure.database import Database, Row
from foundation.infrastructure.jobs import PostgresJobs
from foundation.infrastructure.organization_store import OrganizationStore
from products.claim_tracker.application.ports import SeenClaim
from products.claim_tracker.domain.claims import (
    CheckedClaim,
    Document,
    DocumentInfo,
    DocumentStatus,
    QueuedClaim,
    Ruling,
    Sighting,
    Verdict,
)
from products.claim_tracker.domain.text import normal

SHOWN_TITLES = 5
CLAIM = """SELECT c.id, c.text, c.verdict, c.explanation, c.source_url, c.checked_on, c.version, c.updated_by,
             coalesce(s.n, 0) AS sightings, s.last_seen
           FROM claim_tracker_claims c LEFT JOIN LATERAL (
             SELECT count(*) AS n, max(d.created_at) AS last_seen FROM claim_tracker_sightings s
             JOIN claim_tracker_documents d ON d.id = s.document_id
             WHERE s.org_id = c.org_id AND s.claim_id = c.id) s ON true
           WHERE c.org_id = %(org)s"""
DOCUMENT = "id, title, status, created_by, created_at"


class PostgresClaims(OrganizationStore):
    async def lock(self) -> None:
        await self._one("SELECT pg_advisory_xact_lock(hashtextextended('claim_tracker:' || %(org)s::text, 0))")

    async def _count(self, table: str, condition: str = "") -> int:
        row = await self._one(f"SELECT count(*) AS n FROM {table} WHERE org_id = %(org)s {condition}")  # noqa: S608
        return row["n"] if row else 0

    # Checked claims

    async def count_claims(self) -> int:
        return await self._count("claim_tracker_claims")

    async def add_claims(self, rulings: Sequence[Ruling], actor: str) -> dict[str, UUID]:
        rows = await self._all(
            """INSERT INTO claim_tracker_claims
                 (org_id, text, key, verdict, explanation, source_url, checked_on, updated_by)
               SELECT %(org)s, t.*, %(actor)s FROM unnest(%(texts)s::text[], %(keys)s::text[], %(verdicts)s::text[],
                 %(explanations)s::text[], %(links)s::text[], %(days)s::date[]) t
               ON CONFLICT (org_id, key) DO NOTHING RETURNING key, id""",
            actor=actor, texts=[r.text for r in rulings], keys=[r.key for r in rulings],
            verdicts=[r.verdict.value for r in rulings], explanations=[r.explanation for r in rulings],
            links=[r.source_url for r in rulings], days=[r.checked_on for r in rulings],
        )
        return {r["key"]: r["id"] for r in rows}

    async def claim(self, claim_id: UUID) -> CheckedClaim | None:
        row = await self._one(f"{CLAIM} AND c.id = %(id)s", id=claim_id)
        return _claim(row) if row else None

    async def claims(self, query: str, before: UUID | None, limit: int) -> list[CheckedClaim]:
        matching = """ AND ((%(key)s <> '' AND position(%(key)s IN c.key) > 0)
                         OR position(lower(%(query)s) IN lower(c.explanation)) > 0)""" if query else ""
        older = " AND c.id < %(before)s" if before else ""
        rows = await self._all(
            f"{CLAIM}{matching}{older} ORDER BY c.id DESC LIMIT %(limit)s",
            query=query, key=normal(query), before=before, limit=limit,
        )
        return [_claim(r) for r in rows]

    async def all_rulings(self) -> list[Ruling]:
        rows = await self._all(
            """SELECT text, verdict, explanation, source_url, checked_on FROM claim_tracker_claims
               WHERE org_id = %(org)s ORDER BY id"""
        )
        return [Ruling(**{**r, "verdict": Verdict(r["verdict"])}) for r in rows]

    async def claim_texts(self) -> list[tuple[UUID, str]]:
        rows = await self._all("SELECT id, text FROM claim_tracker_claims WHERE org_id = %(org)s ORDER BY id")
        return [(r["id"], r["text"]) for r in rows]

    async def rulings(self, ids: Sequence[UUID]) -> dict[UUID, Mapping[str, Any]]:
        rows = await self._all(
            """SELECT id, verdict, explanation, source_url, checked_on::text FROM claim_tracker_claims
               WHERE org_id = %(org)s AND id = ANY(%(ids)s)""",
            ids=list(ids),
        )
        return {r.pop("id"): r for r in rows}

    async def correct(self, claim_id: UUID, version: int, ruling: Ruling, actor: str) -> bool | None:
        try:
            async with self._db.transaction():
                return await self._changed(
                    """UPDATE claim_tracker_claims SET text = %(text)s, key = %(key)s, verdict = %(verdict)s,
                         explanation = %(explanation)s, source_url = %(link)s, checked_on = %(day)s,
                         version = version + 1, updated_by = %(actor)s,
                         embedding = CASE WHEN text = %(text)s THEN embedding END
                       WHERE org_id = %(org)s AND id = %(id)s AND version = %(version)s""",
                    id=claim_id, version=version, text=ruling.text, key=ruling.key, verdict=ruling.verdict.value,
                    explanation=ruling.explanation, link=ruling.source_url, day=ruling.checked_on, actor=actor,
                )
        except psycopg.errors.UniqueViolation:
            return None

    async def delete_claim(self, claim_id: UUID) -> bool:
        return await self._changed(
            "DELETE FROM claim_tracker_claims WHERE org_id = %(org)s AND id = %(id)s", id=claim_id
        )

    async def sightings(self, claim_id: UUID, before: UUID | None, limit: int) -> list[Sighting]:
        older = " AND s.document_id < %(before)s" if before else ""
        rows = await self._all(
            f"""SELECT s.document_id, d.title, d.created_at AS seen_at, s.quote FROM claim_tracker_sightings s
                JOIN claim_tracker_documents d ON d.id = s.document_id
                WHERE s.org_id = %(org)s AND s.claim_id = %(id)s{older}
                ORDER BY s.document_id DESC, s.id LIMIT %(limit)s""",  # noqa: S608
            id=claim_id, before=before, limit=limit,
        )
        return [Sighting(**r) for r in rows]

    # Search by meaning. Plans limit claims per organization, so an exact scan is fast.

    async def without_embedding(self, limit: int) -> list[tuple[UUID, str]]:
        rows = await self._all(
            """SELECT id, text FROM claim_tracker_claims WHERE org_id = %(org)s AND embedding IS NULL
               ORDER BY id LIMIT %(limit)s""",
            limit=limit,
        )
        return [(r["id"], r["text"]) for r in rows]

    async def save_embeddings(self, rows: Sequence[tuple[UUID, str, list[float]]]) -> None:
        async with self._db.cursor() as cursor:
            await cursor.executemany(
                "UPDATE claim_tracker_claims SET embedding = %s WHERE org_id = %s AND id = %s AND text = %s",
                [(Vector(vector), self._org, key, text) for key, text, vector in rows],
            )

    async def nearest(self, embedding: list[float], limit: int) -> list[tuple[UUID, str, float]]:
        rows = await self._all(
            """SELECT id, text, 1 - (embedding <=> %(vector)s) AS similarity FROM claim_tracker_claims
               WHERE org_id = %(org)s AND embedding IS NOT NULL ORDER BY embedding <=> %(vector)s LIMIT %(limit)s""",
            vector=Vector(embedding), limit=limit,
        )
        return [(r["id"], r["text"], r["similarity"]) for r in rows]

    # Queue

    async def count_open(self) -> int:
        return await self._count("claim_tracker_queue", "AND status = 'open'")

    async def queue(self, before: UUID | None, limit: int) -> list[QueuedClaim]:
        """Most repeated first, then oldest first. `before` is the last entry of the page before."""
        after = "WHERE (-n, id) > (SELECT -n, id FROM counted WHERE id = %(before)s)" if before else ""
        rows = await self._all(
            f"""WITH counted AS (
                  SELECT q.id, (SELECT count(DISTINCT s.document_id) FROM claim_tracker_sightings s
                                WHERE s.org_id = q.org_id AND s.queue_id = q.id) AS n
                  FROM claim_tracker_queue q WHERE q.org_id = %(org)s AND q.status = 'open'),
                page AS (SELECT * FROM counted {after} ORDER BY -n, id LIMIT %(limit)s)
                SELECT q.id, q.text, q.reasons, q.created_at, p.n AS sightings,
                  (SELECT max(d.created_at) FROM claim_tracker_sightings s JOIN claim_tracker_documents d
                     ON d.id = s.document_id WHERE s.org_id = q.org_id AND s.queue_id = q.id) AS last_seen,
                  ARRAY(SELECT d.title FROM claim_tracker_documents d WHERE d.org_id = q.org_id AND d.id IN (
                      SELECT s.document_id FROM claim_tracker_sightings s
                      WHERE s.org_id = q.org_id AND s.queue_id = q.id)
                    ORDER BY d.id DESC LIMIT %(titles)s) AS documents,
                  (SELECT coalesce(jsonb_agg(jsonb_build_object('id', c.id, 'text', c.text, 'verdict', c.verdict)
                                             ORDER BY array_position(q.similar_claims, c.id)), '[]')
                   FROM claim_tracker_claims c WHERE c.org_id = q.org_id AND c.id = ANY(q.similar_claims)
                  ) AS similar
                FROM page p JOIN claim_tracker_queue q ON q.id = p.id ORDER BY -p.n, q.id""",  # noqa: S608
            before=before, limit=limit, titles=SHOWN_TITLES,
        )
        return [QueuedClaim(**r) for r in rows]

    async def queued_exists(self, queue_id: UUID) -> bool:
        return await self._one(
            "SELECT 1 AS found FROM claim_tracker_queue WHERE org_id = %(org)s AND id = %(id)s", id=queue_id
        ) is not None

    async def open_texts(self) -> list[tuple[UUID, str]]:
        rows = await self._all(
            "SELECT id, text FROM claim_tracker_queue WHERE org_id = %(org)s AND status = 'open' ORDER BY id"
        )
        return [(r["id"], r["text"]) for r in rows]

    async def enqueue(self, text: str, reasons: str, similar: Sequence[UUID]) -> UUID:
        row = await self._one(
            """INSERT INTO claim_tracker_queue (org_id, text, reasons, similar_claims)
               VALUES (%(org)s, %(text)s, %(reasons)s, %(similar)s::uuid[]) RETURNING id""",
            text=text, reasons=reasons, similar=list(similar),
        )
        assert row is not None  # noqa: S101
        return row["id"]

    async def close_queued(self, queue_id: UUID, status: str, claim_id: UUID | None, actor: str) -> bool:
        closed = await self._changed(
            """UPDATE claim_tracker_queue SET status = %(status)s, handled_by = %(actor)s, handled_at = now()
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'open'""",
            id=queue_id, status=status, actor=actor,
        )
        if closed and claim_id:
            await self._changed(
                """UPDATE claim_tracker_sightings SET claim_id = %(claim)s, queue_id = NULL
                   WHERE org_id = %(org)s AND queue_id = %(id)s""",
                id=queue_id, claim=claim_id,
            )
        return closed

    # Texts

    async def count_documents(self) -> int:
        return await self._count("claim_tracker_documents")

    async def add_document(self, title: str, text: str, use_ai: bool, actor: str) -> UUID:
        row = await self._one(
            """INSERT INTO claim_tracker_documents (org_id, title, text, use_ai, created_by)
               VALUES (%(org)s, %(title)s, %(text)s, %(ai)s, %(actor)s) RETURNING id""",
            title=title, text=text, ai=use_ai, actor=actor,
        )
        assert row is not None  # noqa: S101
        return row["id"]

    async def document(self, document_id: UUID) -> Document | None:
        row = await self._one(
            f"""SELECT {DOCUMENT}, text, use_ai, run, error, result FROM claim_tracker_documents
                WHERE org_id = %(org)s AND id = %(id)s""",  # noqa: S608
            id=document_id,
        )
        return Document(**_status(row)) if row else None

    async def documents(self, before: UUID | None, limit: int) -> list[DocumentInfo]:
        older = " AND id < %(before)s" if before else ""
        rows = await self._all(
            f"""SELECT {DOCUMENT} FROM claim_tracker_documents WHERE org_id = %(org)s{older}
                ORDER BY id DESC LIMIT %(limit)s""",  # noqa: S608
            before=before, limit=limit,
        )
        return [DocumentInfo(**_status(r)) for r in rows]

    async def start_again(self, document_id: UUID, use_ai: bool) -> int | None:
        row = await self._one(
            """UPDATE claim_tracker_documents SET status = 'working', run = run + 1, use_ai = %(ai)s, error = NULL
               WHERE org_id = %(org)s AND id = %(id)s AND status <> 'working' AND text <> '' RETURNING run""",
            id=document_id, ai=use_ai,
        )
        return row["run"] if row else None

    async def finish_document(
        self, document_id: UUID, run: int, *, digest: str, recorded: bool, keep_text: bool, error: str | None,
        result: Mapping[str, Any],
    ) -> bool:
        return await self._changed(
            """UPDATE claim_tracker_documents SET status = 'ready', digest = %(digest)s, recorded = %(recorded)s,
                 error = %(error)s, result = %(result)s, text = CASE WHEN %(keep)s THEN text ELSE '' END
               WHERE org_id = %(org)s AND id = %(id)s AND run = %(run)s AND status = 'working'""",
            id=document_id, run=run, digest=digest, recorded=recorded, keep=keep_text, error=error,
            result=Jsonb({**result, "recorded": recorded}),
        )

    async def fail_document(self, document_id: UUID, run: int, error: str) -> bool:
        return await self._changed(
            """UPDATE claim_tracker_documents SET status = 'failed', error = %(error)s
               WHERE org_id = %(org)s AND id = %(id)s AND run = %(run)s AND status = 'working'""",
            id=document_id, run=run, error=error,
        )

    async def recorded_before(self, document_id: UUID, digest: str) -> bool:
        return await self._one(
            """SELECT 1 AS found FROM claim_tracker_documents
               WHERE org_id = %(org)s AND digest = %(digest)s AND recorded AND id <> %(id)s LIMIT 1""",
            id=document_id, digest=digest,
        ) is not None

    async def forget_sightings(self, document_id: UUID) -> None:
        rows = await self._all(
            """DELETE FROM claim_tracker_sightings WHERE org_id = %(org)s AND document_id = %(id)s
               RETURNING queue_id""",
            id=document_id,
        )
        await self._changed(
            """DELETE FROM claim_tracker_queue q WHERE q.org_id = %(org)s AND q.id = ANY(%(ids)s::uuid[])
               AND q.status = 'open' AND NOT EXISTS (
                 SELECT 1 FROM claim_tracker_sightings s WHERE s.org_id = q.org_id AND s.queue_id = q.id)""",
            ids=[r["queue_id"] for r in rows if r["queue_id"]],
        )

    async def add_sightings(self, document_id: UUID, seen: Sequence[SeenClaim]) -> None:
        async with self._db.cursor() as cursor:
            await cursor.executemany(
                """INSERT INTO claim_tracker_sightings (org_id, document_id, quote, claim_id, queue_id)
                   VALUES (%s, %s, %s, %s, %s)""",
                [(self._org, document_id, s.quote, s.claim_id, s.queue_id) for s in dict.fromkeys(seen)],
            )

    async def delete_document(self, document_id: UUID) -> bool:
        return await self._changed(
            "DELETE FROM claim_tracker_documents WHERE org_id = %(org)s AND id = %(id)s", id=document_id
        )


def _claim(row: Row) -> CheckedClaim:
    values: Row = row | {"verdict": Verdict(row["verdict"])}
    return CheckedClaim(**values)


def _status(row: Row) -> Row:
    return row | {"status": DocumentStatus(row["status"])}


@dataclass(frozen=True)
class ClaimSession:
    store: PostgresClaims
    jobs: PostgresJobs


class PostgresClaimUnits:
    def __init__(self, database: Database):
        self._database = database

    @asynccontextmanager
    async def __call__(self, org_id: UUID) -> AsyncIterator[ClaimSession]:
        async with self._database.transaction(org_id) as connection:
            yield ClaimSession(PostgresClaims(connection, org_id), PostgresJobs(connection))
