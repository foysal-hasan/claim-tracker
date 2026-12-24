"""Connects the parts of the claim tracker and hands them to the service."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from foundation.infrastructure.jobs import Job
from foundation.services import ProductModule, Services

from .api.routes import build_router
from .application.checking import CHECK_JOB, PRODUCT, Checking
from .application.library import INDEX_JOB, Library
from .infrastructure.store import PostgresClaimUnits

DATA = Path(__file__).parent / "data"


def create(services: Services) -> ProductModule:
    units = PostgresClaimUnits(services.database)
    library = Library(units, services.embedder)
    checking = Checking(units, library, services.embedder, services.model)

    async def index(job: Job) -> None:
        await library.index(_org(job))

    async def check(job: Job) -> None:
        await checking.check(_org(job), UUID(job.payload["document_id"]), job.payload["run"])

    async def check_failed(job: Job) -> None:
        await checking.give_up(_org(job), UUID(job.payload["document_id"]), job.payload["run"])

    sample, example = (DATA / "verified_claims.csv").read_bytes(), (DATA / "debate.txt").read_text(encoding="utf-8")
    return ProductModule(
        slug=PRODUCT,
        name="Claim tracker",
        summary="Find the claims in a speech or article, see which you have already checked, and queue the new ones.",
        router=build_router(library, checking, sample, example),
        jobs={INDEX_JOB: index, CHECK_JOB: check},
        failed_jobs={CHECK_JOB: check_failed},
    )


def _org(job: Job) -> UUID:
    if job.org_id is None:
        raise ValueError(f"{job.kind} needs an organization")
    return job.org_id
