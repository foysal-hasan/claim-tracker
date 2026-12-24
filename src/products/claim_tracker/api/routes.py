"""HTTP routes. They translate between JSON and the use cases, and nothing else."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Query, Response, UploadFile

from foundation.api.dependencies import PrincipalDep
from foundation.api.text import Text
from products.claim_tracker.application.checking import Checking
from products.claim_tracker.application.library import Library

from .schemas import (
    AgainIn,
    ClaimOut,
    CorrectionIn,
    DocumentIn,
    DocumentInfoOut,
    DocumentOut,
    ImportOut,
    LinkIn,
    QueuedOut,
    RulingIn,
    SightingOut,
)

Limit = Annotated[int, Query(ge=1, le=100)]
Before = Annotated[UUID | None, Query(description="The last id of the page before this one")]
SHOWN_ROWS = 50


def build_router(library: Library, checking: Checking, sample: bytes, example: str) -> APIRouter:
    router = APIRouter(tags=["Claim tracker"])

    @router.get("/example")
    async def example_text(_: PrincipalDep) -> str:
        """An invented debate, to try the product with."""
        return example

    @router.post("/documents", status_code=202)
    async def check_text(body: DocumentIn, who: PrincipalDep) -> DocumentOut:
        """Finds and matches the claims in the background. Read the text until its status is not `working`."""
        return DocumentOut.of(await checking.start(who.org_id, who.actor, body.title, body.text, body.use_ai))

    @router.get("/documents")
    async def list_texts(who: PrincipalDep, before: Before = None, limit: Limit = 50) -> list[DocumentInfoOut]:
        """Newest first, without their results."""
        return [DocumentInfoOut.model_validate(d) for d in await checking.documents(who.org_id, before, limit)]

    @router.get("/documents/{document_id}")
    async def get_text(document_id: UUID, who: PrincipalDep) -> DocumentOut:
        """The claims of a text, with the checked claims that match, as they were on the day of the check."""
        return DocumentOut.of(await checking.get(who.org_id, document_id))

    @router.post("/documents/{document_id}/check-again", status_code=202)
    async def check_again(document_id: UUID, body: AgainIn, who: PrincipalDep) -> DocumentOut:
        """For a text whose check failed or had no AI. The text of a complete check is no longer stored."""
        return DocumentOut.of(await checking.start_again(who.org_id, document_id, body.use_ai))

    @router.delete("/documents/{document_id}", status_code=204)
    async def delete_text(document_id: UUID, who: PrincipalDep) -> None:
        """Also removes where its claims were seen, and queued claims that were seen nowhere else."""
        await checking.delete(who.org_id, document_id)

    @router.get("/claims")
    async def list_claims(
        who: PrincipalDep, q: Annotated[Text, Query(max_length=200)] = "", before: Before = None, limit: Limit = 50
    ) -> list[ClaimOut]:
        """Newest first. `q` searches the claims and their explanations."""
        return [ClaimOut.model_validate(c) for c in await library.list(who.org_id, q, before, limit)]

    @router.post("/claims", status_code=201)
    async def add_claim(body: RulingIn, who: PrincipalDep) -> ClaimOut:
        """A claim that you checked. The same words twice give 409."""
        return ClaimOut.model_validate(await library.add(who.org_id, who.actor, body.ruling()))

    @router.post("/claims/import", status_code=201)
    async def import_claims(file: Annotated[UploadFile, File()], who: PrincipalDep) -> ImportOut:
        """A UTF-8 CSV with the columns claim, verdict, explanation, source_url and, if you like, checked_on."""
        added, skipped = await library.import_csv(who.org_id, who.actor, await file.read())
        return ImportOut(added=added, skipped=skipped[:SHOWN_ROWS], skipped_count=len(skipped))

    @router.post("/claims/sample", status_code=201)
    async def add_sample(who: PrincipalDep) -> ImportOut:
        """Checked claims about an invented town."""
        added, skipped = await library.import_csv(who.org_id, who.actor, sample)
        return ImportOut(added=added, skipped=skipped, skipped_count=len(skipped))

    @router.get("/claims/export", response_class=Response)
    async def export_claims(who: PrincipalDep) -> Response:
        """All checked claims as CSV, in the form that the import reads."""
        headers = {"Content-Disposition": 'attachment; filename="checked-claims.csv"'}
        return Response(await library.export_csv(who.org_id), media_type="text/csv; charset=utf-8", headers=headers)

    @router.get("/claims/{claim_id}")
    async def get_claim(claim_id: UUID, who: PrincipalDep) -> ClaimOut:
        """One checked claim, and in how many places it was seen."""
        return ClaimOut.model_validate(await library.get(who.org_id, claim_id))

    @router.put("/claims/{claim_id}")
    async def correct_claim(claim_id: UUID, body: CorrectionIn, who: PrincipalDep) -> ClaimOut:
        """Corrects the version you read. The date of the check becomes today."""
        claim = await library.correct(who.org_id, claim_id, body.version, who.actor, body.ruling())
        return ClaimOut.model_validate(claim)

    @router.delete("/claims/{claim_id}", status_code=204)
    async def delete_claim(claim_id: UUID, who: PrincipalDep) -> None:
        """Also removes where it was seen."""
        await library.delete(who.org_id, claim_id)

    @router.get("/claims/{claim_id}/sightings")
    async def list_sightings(
        claim_id: UUID, who: PrincipalDep, before: Before = None, limit: Limit = 50
    ) -> list[SightingOut]:
        """The texts that repeated this claim, newest first."""
        found = await library.sightings(who.org_id, claim_id, before, limit)
        return [SightingOut.model_validate(s) for s in found]

    @router.get("/queue")
    async def list_queue(who: PrincipalDep, before: Before = None, limit: Limit = 50) -> list[QueuedOut]:
        """Claims without a check, most repeated first."""
        return [QueuedOut.model_validate(q) for q in await library.queue(who.org_id, before, limit)]

    @router.post("/queue/{queue_id}/resolve")
    async def resolve(queue_id: UUID, body: RulingIn, who: PrincipalDep) -> ClaimOut:
        """Gives a queued claim a verdict and moves it to the checked claims, with everywhere it was seen."""
        return ClaimOut.model_validate(await library.resolve(who.org_id, queue_id, who.actor, body.ruling()))

    @router.post("/queue/{queue_id}/link", status_code=204)
    async def link(queue_id: UUID, body: LinkIn, who: PrincipalDep) -> None:
        """The queued claim repeats this checked claim."""
        await library.link(who.org_id, queue_id, body.claim_id, who.actor)

    @router.post("/queue/{queue_id}/dismiss", status_code=204)
    async def dismiss(queue_id: UUID, who: PrincipalDep) -> None:
        """Takes a claim out of the queue without a verdict. If a later text repeats it, it returns."""
        await library.dismiss(who.org_id, queue_id, who.actor)

    return router
