import time
from uuid import UUID

import pytest

from foundation.domain.errors import InvalidInput
from products.claim_tracker.domain.claims import read_rulings, ruling
from products.claim_tracker.domain.differences import conflicts
from products.claim_tracker.domain.extraction import AiClaim, AiClaims, by_rules, verify
from products.claim_tracker.domain.matching import (
    Finding,
    FoundClaim,
    Judgement,
    Match,
    Matcher,
    add_meaning,
    settle,
)
from products.claim_tracker.domain.text import is_latin, numbers, sentences
from products.claim_tracker.module import DATA

DEBATE = (DATA / "debate.txt").read_text()
IDS = [UUID(int=n) for n in range(10)]


def test_rules_keep_facts_and_skip_opinions_questions_and_promises() -> None:
    found, _ = by_rules(DEBATE)
    text = " ".join(c.text for c in found)
    assert "30 percent" in text and "highest jobless" in text and "$3 million" in text
    assert "beautiful" not in text and "remember" not in text and "400 homes" not in text
    assert all(c.reasons for c in found)


def test_sentences_keep_quotes_and_abbreviations() -> None:
    text = 'He said "It cost $5." Then Dr. Lee left. J. Smith paid 3.5 million.\n\nno capital here'
    assert sentences(text) == [
        'He said "It cost $5."', "Then Dr. Lee left.", "J. Smith paid 3.5 million.", "no capital here",
    ]


def test_bullets_and_speakers_start_a_sentence() -> None:
    text = "Speaker 1: we built 40 homes\nSpeaker 2: no, 30\nMayor Orlo: crime rose\nand fell\n- first point\n- second"
    assert sentences(text) == [
        "we built 40 homes", "no, 30", "Mayor Orlo: crime rose and fell", "first point", "second",
    ]


def test_scripts_that_are_not_read() -> None:
    assert is_latin("La criminalité a baissé de 5 %") and is_latin("5")
    assert not is_latin("Преступность в Aldmoor выросла на 5%")


def test_numbers_have_one_form() -> None:
    assert numbers("1.2 million") == numbers("1,200,000") == {"1200000"}
    assert numbers("forty percent") == numbers("40%") == {"40%"}
    assert numbers("$2 trillion") != numbers("$2") and numbers("one of them") == set()


@pytest.mark.parametrize(("a", "b"), [
    ("Crime rose 5%", "Crime fell 5%"), ("Cameras reduce deaths", "Cameras do not reduce deaths"),
    ("Cameras reduce deaths", "Cameras don’t reduce deaths"), ("It cost $5", "It cost $6"),
    ("Crime in Aldmoor fell by 30%", "Crime in Brinford fell by 30%"),
    ("Aldmoor has the most crime", "Brinford has the most crime"),
    ("The clinic closed in March", "The clinic closed in April"), ("It cost $5 million", "It cost €5 million"),
    ("Aldmoor has the highest unemployment", "Aldmoor has the lowest unemployment"),
    ("Unemployment halved", "Unemployment doubled"), ("Crime is rising", "Crime is falling"),
    ("Aldmoor pays more tax than Brinford", "Brinford pays more tax than Aldmoor"),
    ("Crime in Aldmoor fell 5%", "Crime fell 5%"),
])
def test_conflicts(a: str, b: str) -> None:
    assert conflicts(a, b)


@pytest.mark.parametrize(("a", "b"), [
    ("Crime dropped by 5%", "Crime fell 5 percent"), ("In Aldmoor, crime fell", "Crime in Aldmoor fell"),
    ("Aldmoor's crime fell", "Crime fell in Aldmoor"), ("Joblessness in Aldmoor rose", "Unemployment rose in Aldmoor"),
    ("The new stadium cost $5", "That new stadium cost 5 dollars"),
])
def test_other_words_for_the_same_claim_are_no_conflict(a: str, b: str) -> None:
    assert conflicts(a, b) == [] == conflicts(b, a)


def test_a_claim_about_another_place_is_never_called_checked() -> None:
    matcher = Matcher([(IDS[1], "Crime in Aldmoor fell by 30% last year")])
    assert matcher.find("Crime in Brinford fell by 30% last year")[0].status == "possible"


def test_matching_by_words() -> None:
    rulings, skipped = read_rulings((DATA / "verified_claims.csv").read_bytes())
    assert len(rulings) == 5 and not skipped
    matcher = Matcher([(IDS[n], r.text) for n, r in enumerate(rulings.values())])
    status = {c.text: (matcher.find(c.text) or [None])[0] for c in by_rules(DEBATE)[0]}
    by = {part: next(m.status if m else "new" for t, m in status.items() if part in t)
          for part in ("30 percent", "stadium", "jobless", "7 libraries", "$3 million")}
    assert by == {"30 percent": "repeat", "stadium": "repeat", "jobless": "repeat", "7 libraries": "possible",
                  "$3 million": "new"}
    assert Matcher([]).find("Crime fell 5%") == []


def test_meaning_alone_is_only_a_possible_match() -> None:
    near = [(IDS[1], "Aldmoor has the highest unemployment", 0.8), (IDS[2], "Something else", 0.7)]
    [match] = add_meaning("Nobody works in Aldmoor", [], near)
    assert match.status == "possible" and match.judged_by == "meaning"
    known = [Match(IDS[1], near[0][1], 0.9, "repeat", [])]
    assert [m.similarity for m in add_meaning("x", known, near)] == [0.8]


def test_ai_claims_need_a_real_quote_and_the_same_numbers() -> None:
    text = "Hello there. Bus fares rose 12% because of fuel prices."
    quote = "Bus fares rose 12% because of fuel prices"
    reply = AiClaims(claims=[
        AiClaim(quote=quote, claim=quote, why="cost"), AiClaim(quote=quote, claim="Bus fares rose 21%", why="x"),
        AiClaim(quote="Train fares are the highest", claim="Train fares are the highest", why="x"),
        AiClaim(quote="Hello there. Bus fares rose", claim="Bus fares rose", why="x"),
        AiClaim(quote=quote, claim="Bus fares never rose 12%", why="x"),
        AiClaim(quote=quote, claim="Bus fares in Brinford rose 12%", why="x"),
    ])
    good, notes = verify(reply, text)
    assert [c.text for c in good] == [quote] and len(notes) == 5


def test_the_ai_cannot_choose_unknown_claims_or_overrule_a_conflict() -> None:
    clash = Finding(FoundClaim("7 libraries closed", "7 libraries closed", []), [
        Match(IDS[1], "5 libraries closed", 0.9, "possible", ["numbers differ (7 and 5)"]),
        Match(IDS[2], "Libraries closed", 0.5, "possible", []),
    ])
    same, note = settle(clash, Judgement(number=1, match=1, reason="same"))
    assert same is clash and "person must decide" in note
    assert settle(clash, Judgement(number=1, match=9, reason="same"))[0] is clash
    settled, note = settle(clash, Judgement(number=1, match=2, reason="same event"))
    assert settled.status == "repeat" and settled.matches[0].id == IDS[2] and len(settled.matches) == 2 and not note
    assert settle(clash, Judgement(number=1, match=None, reason="no"))[0].status == "new"


def test_import_reports_bad_rows() -> None:
    good, skipped = read_rulings(
        b"claim,verdict,explanation,source_url,checked_on\nA new claim here,maybe,x,https://a.example,\n"
        b"Good one,TRUE,x,https://a.example,2026-01-02\ngood one!,true,x,https://a.example,\n"
        b"Another,true,x,javascript:alert(1),\nDated,true,x,https://a.example,soon\n"
    )
    assert list(good) == [3] and len(skipped) == 4
    with pytest.raises(InvalidInput):
        read_rulings(b"a,b\n1,2")
    with pytest.raises(InvalidInput):
        ruling("Привет мир", "true", "x", "https://a.example")


@pytest.mark.parametrize("unit", [
    "a", "1", "1,", "1 ", '."', "\n", "\n ", "A. ", "Ab: \n", "x'", "one ", "Crime rose 5%. ", "n't", "ab ",
])
def test_hostile_text_is_read_quickly(unit: str) -> None:
    text = (unit * 200_000)[:200_000]
    started = time.process_time()
    found, _ = by_rules(text)
    Matcher([(IDS[0], text[:2000])]).find(text[:2000])
    assert len(found) <= 200 and time.process_time() - started < 3


def test_a_large_library_is_matched_quickly() -> None:
    claims = [(UUID(int=n), f"The city spent ${n} million on road repairs in district {n % 97}") for n in range(5000)]
    started = time.process_time()
    matcher = Matcher(claims)
    for n in range(20):
        assert matcher.find(claims[n * 100][1])[0].id == claims[n * 100][0]
    assert time.process_time() - started < 8
