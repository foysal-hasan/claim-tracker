import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest

from foundation.domain.errors import Unavailable
from foundation.infrastructure.jobs import MAX_ATTEMPTS
from products.claim_tracker.module import DATA
from tests.conftest import World

pytestmark = [pytest.mark.anyio, pytest.mark.integration]
BASE = "/api/v1/claim-tracker"
DEBATE = (DATA / "debate.txt").read_text()
RADIO = (Path(__file__).parents[1] / "claim_tracker_radio.txt").read_text()
RULING = {"verdict": "true", "explanation": "The ledger agrees.", "source_url": "https://a.example/ledger"}
TABLES = ("claims", "documents", "queue", "sightings")


async def ready(world: World, email: str = "sam@example.com") -> httpx.AsyncClient:
    client = await world.sign_up(email, email)
    assert (await client.post(f"{BASE}/claims/sample")).json()["added"] == 5
    await world.work()
    return client


async def check(world: World, client: httpx.AsyncClient, text: str, **body: Any) -> dict[str, Any]:
    response = await client.post(f"{BASE}/documents", json={"text": text, **body})
    assert response.status_code == 202 and response.json()["status"] == "working", response.text
    await world.work()
    return (await client.get(f"{BASE}/documents/{response.json()['id']}")).json()


async def queue(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    return (await client.get(f"{BASE}/queue")).json()


async def queued(client: httpx.AsyncClient, words: str) -> dict[str, Any]:
    return next(q for q in await queue(client) if words in q["text"])


def result(document: dict[str, Any], words: str) -> dict[str, Any]:
    return next(r for r in document["results"] if words in r["claim"])


async def test_from_text_to_verdict_to_repeat(world: World) -> None:
    client = await ready(world)
    debate = await check(world, client, DEBATE, title="Debate")
    assert debate["status"] == "ready" and debate["recorded"] and debate["error"] is None
    assert result(debate, "stadium")["status"] == "repeat"
    assert result(debate, "stadium")["matches"][0]["verdict"] == "false"
    assert result(debate, "$3 million")["status"] == "new"
    again = await check(world, client, DEBATE + "\n", title="Debate again")
    assert again["recorded"] is False and again["results"]
    await check(world, client, RADIO, title="Radio")
    top = (await queue(client))[0]
    assert "$3 million" in top["text"] and top["sightings"] == 2 and top["documents"] == ["Radio", "Debate"]
    libraries = await queued(client, "7 libraries")
    assert libraries["similar"][0]["text"] == "The council closed 5 libraries since 2020"

    solved = await client.post(f"{BASE}/queue/{top['id']}/resolve", json={"text": top["text"], **RULING})
    assert solved.status_code == 200 and solved.json()["sightings"] == 2
    seen = (await client.get(f"{BASE}/claims/{solved.json()['id']}/sightings")).json()
    assert [s["title"] for s in seen] == ["Radio", "Debate"]
    await world.work()
    assert result(await check(world, client, "Yes. " + RADIO), "$3 million")["status"] == "repeat"


async def test_only_one_person_can_handle_a_claim(world: World) -> None:
    client = await ready(world)
    await check(world, client, DEBATE)
    entry, claims = await queued(client, "7 libraries"), (await client.get(f"{BASE}/claims?q=libraries")).json()
    url = f"{BASE}/queue/{entry['id']}"
    assert (await client.post(f"{url}/link", json={"claim_id": entry["id"]})).status_code == 404
    answers = await asyncio.gather(
        client.post(f"{url}/link", json={"claim_id": claims[0]["id"]}), client.post(f"{url}/dismiss"),
        client.post(f"{url}/resolve", json={"text": entry["text"], **RULING}), client.post(f"{url}/dismiss"),
    )
    assert sorted(r.status_code // 100 for r in answers) == [2, 4, 4, 4]
    assert {r.status_code for r in answers if r.status_code >= 400} == {409}
    assert entry["id"] not in {q["id"] for q in await queue(client)}


async def test_correcting_a_claim(world: World) -> None:
    client = await ready(world)
    claim = (await client.get(f"{BASE}/claims?q=crime")).json()[0]
    url = f"{BASE}/claims/{claim['id']}"
    body = {**RULING, "version": 1, "text": "Crime in Aldmoor fell by 4% last year"}
    answers = await asyncio.gather(*(client.put(url, json=body) for _ in range(3)))
    assert sorted(r.status_code for r in answers) == [200, 409, 409]
    taken = {**body, "version": 2, "text": "The new stadium cost taxpayers $90 million!"}
    assert (await client.put(url, json=taken)).status_code == 409
    assert (await client.put(url, json=body | {"source_url": "javascript:alert(1)"})).status_code == 422
    assert (await client.post(f"{BASE}/claims", json={**RULING, "text": body["text"]})).status_code == 409
    await world.work()
    assert result(await check(world, client, "Crime in Aldmoor dropped by 4% last year."), "4%")["status"] == "repeat"


async def test_meaning_suggests_but_does_not_decide(world: World) -> None:
    """The test embedder gives texts with the same words in another order the same vector."""
    client = await ready(world)
    text = "Stadium taxpayers cost $90 million, cost the new taxpayers stadium the most."
    found = (await check(world, client, text))["results"][0]
    assert found["matches"][0]["similarity"] and found["matches"][0]["similarity"] > 0.75


async def test_ai_claims_are_checked_and_settled(world: World) -> None:
    client = await ready(world)
    quote = "Aldmoor has the highest jobless rate in the region"
    world.model.answers = [
        {"claims": [
            {"quote": "The council has closed 7 libraries since 2020",
             "claim": "The council closed 7 libraries since 2020", "why": "services"},
            {"quote": quote, "claim": "Aldmoor is worst for work in the whole region", "why": "economy"},
            {"quote": "Taxes doubled", "claim": "Taxes doubled", "why": "x"},
        ]},
        {"judgements": [{"number": 1, "match": 1, "reason": "Same libraries."}]},
    ]
    done = await check(world, client, DEBATE, use_ai=True)
    libraries = result(done, "libraries")
    assert libraries["found_by"] == "ai" and libraries["status"] == "possible" and libraries["matches"][0]["cautions"]
    assert any("Taxes doubled" in n for n in done["notes"]) and any("person must decide" in n for n in done["notes"])
    assert done["error"] is None and not done["can_check_again"]
    assert "7 libraries" in world.model.prompts[1]


async def test_two_claims_from_one_sentence_are_both_counted(world: World) -> None:
    client = await ready(world)
    quote = "Bus fares rose 12% because of fuel prices"
    world.model.answers = [{"claims": [{"quote": quote, "claim": f"{s} rose 12%", "why": "x"}
                                       for s in ("Bus fares in Aldmoor", "Fuel prices for all drivers")]}]
    await check(world, client, RADIO, use_ai=True)
    assert [q["sightings"] for q in await queue(client)] == [1, 1]


async def test_without_ai_the_rules_answer_and_ai_can_follow(world: World) -> None:
    client = await ready(world)
    world.model.answers = [Unavailable("The AI service is busy.")]
    first = await check(world, client, DEBATE, use_ai=True)
    assert first["error"] == "The AI service is busy." and result(first, "stadium")["status"] == "repeat"
    assert first["can_check_again"] and len(await queue(client)) == 3
    world.model.answers = [{"claims": []}]
    url = f"{BASE}/documents/{first['id']}/check-again"
    answers = await asyncio.gather(*(client.post(url, json={"use_ai": True}) for _ in range(3)))
    assert sorted(r.status_code for r in answers) == [202, 409, 409]
    await world.work()
    after = (await client.get(f"{BASE}/documents/{first['id']}")).json()
    assert after["results"] == [] and after["recorded"] and await queue(client) == []
    assert (await client.post(url, json={"use_ai": False})).status_code == 409  # The text is no longer stored.


async def test_a_stale_or_failing_job(world: World) -> None:
    client = await ready(world)
    created = (await client.post(f"{BASE}/documents", json={"text": DEBATE, "use_ai": True})).json()
    world.model.answers = [RuntimeError("bug")] * MAX_ATTEMPTS
    for _ in range(MAX_ATTEMPTS):
        assert await world.worker.run_one()
        async with world.services.database.transaction() as db:
            await db.execute("UPDATE jobs SET run_at = now() WHERE failed_at IS NULL")
    failed = (await client.get(f"{BASE}/documents/{created['id']}")).json()
    assert failed["status"] == "failed" and failed["can_check_again"] and await queue(client) == []
    async with world.services.database.transaction() as db:
        await db.execute("UPDATE jobs SET failed_at = NULL, attempts = 0")
    await world.work()
    assert (await client.get(f"{BASE}/documents/{created['id']}")).json() == failed


async def test_deleting_a_text_takes_back_what_it_added(world: World) -> None:
    client = await ready(world)
    debate = await check(world, client, DEBATE)
    await check(world, client, RADIO)
    before = len(await queue(client))
    assert (await client.delete(f"{BASE}/documents/{debate['id']}")).status_code == 204
    left = await queue(client)
    assert len(left) < before and all(q["sightings"] == 1 for q in left)
    stadium = (await client.get(f"{BASE}/claims?q=stadium")).json()[0]
    assert stadium["sightings"] == 1
    assert (await client.delete(f"{BASE}/claims/{stadium['id']}")).status_code == 204


async def test_csv_in_and_out(world: World) -> None:
    client = await ready(world)
    await client.post(f"{BASE}/claims", json={**RULING, "text": "=HYPERLINK(1)"})
    exported = await client.get(f"{BASE}/claims/export")
    assert "'=HYPERLINK(1)" in exported.text and "attachment" in exported.headers["content-disposition"]
    files = {"file": ("claims.csv", exported.content, "text/csv")}
    again = (await client.post(f"{BASE}/claims/import", files=files)).json()
    assert again["added"] == 0 and again["skipped_count"] == 6
    broken = {"file": ("x.csv", b"\xff\xfe", "text/csv")}
    assert (await client.post(f"{BASE}/claims/import", files=broken)).status_code == 422


async def test_limits_and_paging(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    rows = "\n".join(f"Claim number {n} is here,true,x,https://a.example" for n in range(501))
    head = "claim,verdict,explanation,source_url\n"
    files = {"file": ("claims.csv", (head + rows).encode(), "text/csv")}
    assert (await client.post(f"{BASE}/claims/import", files=files)).status_code == 402
    assert (await client.get(f"{BASE}/claims")).json() == []
    things = enumerate(("roads", "parks", "ships"))
    text = "\n\n".join(f"Town {n} spent ${n} million on {thing} last year." for n, thing in things)
    await check(world, client, text)
    first = (await client.get(f"{BASE}/queue?limit=2")).json()
    rest = (await client.get(f"{BASE}/queue?limit=2&before={first[-1]['id']}")).json()
    assert len(first) == 2 and len(rest) == 1 and rest[0]["id"] not in {q["id"] for q in first}
    other_script = {"text": "犯罪が30%減った。"}
    long = {"text": "x" * 60_001, "use_ai": True}
    for body in (other_script, long, {"text": " "}, {"text": "a\x00b"}, {"text": "x" * 200_001}):
        assert (await client.post(f"{BASE}/documents", json=body)).status_code == 422
    assert (await client.get(f"{BASE}/claims", params={"q": "a\x00"})).status_code == 422


async def test_customers_cannot_reach_each_other(world: World) -> None:
    ann, bob = await ready(world, "ann@example.com"), await world.sign_up("bob@example.com")
    text, entry = await check(world, ann, DEBATE), (await queue(ann))[0]
    claim = (await ann.get(f"{BASE}/claims")).json()[0]
    document, waiting, known = (
        f"{BASE}/documents/{text['id']}", f"{BASE}/queue/{entry['id']}", f"{BASE}/claims/{claim['id']}"
    )
    ruling = {**RULING, "text": "Something new"}
    attempts = [
        bob.get(document), bob.delete(document), bob.post(f"{document}/check-again", json={}),
        bob.post(f"{waiting}/dismiss"), bob.post(f"{waiting}/link", json={"claim_id": claim["id"]}),
        bob.post(f"{waiting}/resolve", json=ruling), bob.get(known), bob.delete(known),
        bob.put(known, json={**ruling, "version": 1}), bob.get(f"{known}/sightings"),
    ]
    assert [r.status_code for r in await asyncio.gather(*attempts)] == [404] * len(attempts)
    for path in ("documents", "claims", "queue"):
        assert (await bob.get(f"{BASE}/{path}")).json() == []
    async with world.services.database.transaction() as db:
        for table in TABLES:
            row = await (await db.execute(f"SELECT count(*) AS n FROM claim_tracker_{table}")).fetchone()
            assert row["n"] == 0
