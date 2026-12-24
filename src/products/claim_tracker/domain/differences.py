"""Differences that can make two similar sentences different claims. A match with one needs a person."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Set

from .lexicon import DOWNWARD, OPPOSITES, SYNONYMS, UPWARD
from .text import STOP, numbers, stem, words

_CONCEPTS = {stem(word): f"={row}" for row, group in enumerate(SYNONYMS) for word in group}
_FILLER = set(
    """a an the of in on at to for and or by with as is are was were be been has have had it its this that these those
we our they their he she his her said says than from""".split()
)
_NEGATION = re.compile(r"\b(?:not|no|never|none|nobody|without|false|\w+n't|cannot)\b", re.I)
_CAPITALISED = re.compile(r"\b[A-Z][a-zA-Z]+")
_OPENERS = " \"'“‘("
_CURRENCIES = (
    ("$", re.compile(r"\$|\bdollars?\b", re.I)), ("€", re.compile(r"€|\beuros?\b", re.I)),
    ("£", re.compile(r"£|\bpounds?\b", re.I)),
)


def _concept(word: str) -> str:
    return _CONCEPTS.get(stem(word), stem(word))


def bag(text: str) -> Counter[str]:
    """Words without their endings. Words that mean the same count as one."""
    return Counter(_concept(w) for w in words(text) if w not in _FILLER)


_PAIRS = [({_concept(w) for w in left}, {_concept(w) for w in right}) for left, right in OPPOSITES]
_UP, _DOWN = {_concept(w) for w in UPWARD}, {_concept(w) for w in DOWNWARD}


def conflicts(a: str, b: str) -> list[str]:
    """Everything in `contradictions`, and names that only one of them has, such as another place or month."""
    out, first, second = contradictions(a, b), _names(a), _names(b)
    known, other_known = _concepts(a), _concepts(b)
    opening, other_opening = _opening(a), _opening(b)
    if opening.keys() - other_known and other_opening.keys() - known:
        # Only then, because a common word that opens a sentence has a capital too.
        first, second = first | opening, second | other_opening
    ours, theirs = first.keys() - other_known, second.keys() - known
    if ours or theirs:
        left, right = (", ".join(names[k] for k in names if k in found) or "none"
                       for names, found in ((first, ours), (second, theirs)))
        out.append(f"names differ ({left} and {right})")
    elif re.search(r"\bthan\b", a, re.I):
        shared = _names(a).keys() | _opening(a).keys() | _names(b).keys() | _opening(b).keys()
        if _order(shared, a) != _order(shared, b):
            out.append("they compare in another order")
    return out


def contradictions(a: str, b: str) -> list[str]:
    """Differences in amount, currency, direction and negation."""
    out, (first, second) = [], (numbers(a), numbers(b))
    if first != second:
        ours, theirs = (", ".join(sorted(found)) or "none" for found in (first, second))
        out.append(f"numbers differ ({ours} and {theirs})")
    money, other_money = ({sign for sign, words_for in _CURRENCIES if words_for.search(t)} for t in (a, b))
    if money and other_money and money != other_money:
        out.append(f"currencies differ ({', '.join(sorted(money))} and {', '.join(sorted(other_money))})")
    if _negative(a) != _negative(b):
        out.append("only one of them is negative")
    here, there = bag(a).keys(), bag(b).keys()
    if _opposed(here, there, _UP, _DOWN):
        out.append("one says up and the other says down")
    for left, right in _PAIRS:
        if _opposed(here, there, left, right):
            out.append(f"one says “{_said(a, left | right)}” and the other says “{_said(b, left | right)}”")
    return out


def new_names(statement: str, source: str) -> list[str]:
    """Names in a statement that the source does not have."""
    known = _concepts(source)
    return sorted(name for concept, name in _names(statement).items() if concept not in known)


def _negative(text: str) -> bool:
    return _NEGATION.search(text.replace("’", "'")) is not None


def _opposed(here: Set[str], there: Set[str], left: set[str], right: set[str]) -> bool:
    one, other = (bool(here & left), bool(here & right)), (bool(there & left), bool(there & right))
    return {one, other} == {(True, False), (False, True)}


def _said(text: str, either: set[str]) -> str:
    return next(w for w in words(text) if _concept(w) in either)


def _plain(text: str) -> str:
    return re.sub(r"['’]s\b", "", text)


def _concepts(text: str) -> set[str]:
    return {_concept(w) for w in words(_plain(text))}


def _names(text: str) -> dict[str, str]:
    """Capitalised words after the first word, by concept."""
    plain = _plain(text)
    found = [m for m in _CAPITALISED.finditer(plain) if plain[: m.start()].strip(_OPENERS)]
    return {_concept(m[0].lower()): m[0] for m in found if m[0].lower() not in STOP | _FILLER}


def _opening(text: str) -> dict[str, str]:
    match = _CAPITALISED.match(_plain(text).lstrip(_OPENERS))
    return {_concept(match[0].lower()): match[0]} if match and match[0].lower() not in STOP | _FILLER else {}


def _order(names: Set[str], text: str) -> list[str]:
    return list(dict.fromkeys(c for w in words(_plain(text)) if (c := _concept(w)) in names))
