"""Sentences, words, numbers and quote checks. Fixed rules, so the same text always gives the same answer."""

from __future__ import annotations

import re
from decimal import Decimal

STOP = frozenset(
    """a about after again all also am an and any are as at be because been before being but by can
could did do does doing done down during each few for from further get got had has have having he
her here hers him his how i if in into is it its itself just like me more most my no nor not now of
off on once only or other our out over own said same say says she should so some such than that the
their them then there these they this those through to too under until up us very was we were what
when where which while who whom why will with would you your yes okay really going go well one thing
things much many lot know think mean right""".split()
)
_ABBREVIATION = re.compile(
    r"\b(Mr|Mrs|Ms|Dr|Prof|St|No|vs|etc|e\.g|i\.e|Inc|Ltd|Jr|Sr|Gen|Sen|Rep|approx)\.", re.I
)
_INITIAL = re.compile(r"\b([A-Z])\.(?=\s?[A-Z])")
_SENTENCE_END = re.compile(r"(?<=[.!?])[\"'”’)]*(\s+)(?=[\"'“‘(]?[A-Z0-9$€£])")
# A blank line, or a line that starts with a bullet or a speaker, as in "Mayor Orlo: we built homes".
_PARAGRAPH = re.compile(r"\n\s*\n|\n(?=[ \t]*[-*•] |[A-Z][\w .'’-]{0,40}: )")
_LABEL = re.compile(r"\s*(?:[-*•] |[A-Z]\w{0,20} \d{1,3}: )")  # The number of a speaker is no figure.
_DOT = "\u2024"  # Stands for a full stop that does not end a sentence.


def sentences(text: str) -> list[str]:
    """Blank lines, bullets and new speakers always end a sentence. Closing quote marks stay with their sentence."""
    out: list[str] = []
    for paragraph in _PARAGRAPH.split(text.replace("\r\n", "\n")):
        paragraph = _LABEL.sub("", paragraph, count=1) if _LABEL.match(paragraph) else paragraph
        safe = _ABBREVIATION.sub(lambda m: m[0].replace(".", _DOT), " ".join(paragraph.split()))
        safe = _INITIAL.sub(lambda m: m[1] + _DOT, safe)
        start = 0
        for end in _SENTENCE_END.finditer(safe):
            out.append(safe[start : end.start(1)])
            start = end.end()
        out.append(safe[start:])
    return [s.replace(_DOT, ".") for s in out if s]


def stem(word: str) -> str:
    """Light suffix stripping, enough to match plurals and simple verb forms."""
    for suffix, end in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3 and not word.endswith("ss"):
            word = word[: -len(suffix)] + end
            break
    if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "sl":
        word = word[:-1]
    return word[:-1] if len(word) > 4 and word.endswith("e") else word


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:'[a-z]+)?", text.lower().replace("’", "'"))


def terms(text: str) -> list[str]:
    """Stemmed content words."""
    return [stem(w) for w in words(text) if w not in STOP and len(w) > 1 and "'" not in w]


def normal(text: str) -> str:
    return " ".join(words(text))


def is_latin(text: str) -> bool:
    """Whether most letters are Latin. Words in other scripts are not read, so nothing would be found."""
    letters = [c for c in text if c.isalpha()]
    return 2 * sum(c < "\u0250" for c in letters) >= len(letters)


def quote_in(quote: str, source: str, min_words: int = 3) -> bool:
    """Whether the words of a quote are in the source in this order. Case and punctuation do not matter."""
    wanted = normal(quote)
    return len(wanted.split()) >= min_words and f" {wanted} " in f" {normal(source)} "


_UNITS = {
    word: value for value, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
        "seventeen eighteen nineteen".split()
    )
}
_TENS = {
    word: value * 10 for value, word in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)
}
_SCALES = {
    "hundred": 100, "thousand": 1000, "million": 10**6, "billion": 10**9, "bn": 10**9, "trillion": 10**12,
}
_NUMBER = re.compile(
    rf"(?<![\w.])(\d[\d,]*(?:\.\d+)?|(?:{'|'.join(_TENS)})(?:[- ](?:{'|'.join(_UNITS)}))?\b|(?:{'|'.join(_UNITS)})\b)"
    rf"(?:[\s-]*({'|'.join(_SCALES)})\b)?(?:[\s-]*(%|percent\b|per cent\b))?",
    re.I,
)


def numbers(text: str) -> set[str]:
    """Numbers in one form: "1.2 million" becomes "1200000" and "forty percent" becomes "40%".
    The word "one" alone is left out, because it is rarely a figure."""
    found = set()
    for match in _NUMBER.finditer(text):
        raw, scale, percent = match[1].lower(), match[2], match[3]
        if raw == "one" and not scale and not percent:
            continue
        if raw[0].isdigit():
            value = Decimal(raw.replace(",", ""))
        else:
            value = Decimal(sum(_TENS.get(part, _UNITS.get(part, 0)) for part in re.split(r"[- ]", raw)))
        value *= _SCALES[scale.lower()] if scale else 1
        found.add(format(value.normalize(), "f") + ("%" if percent else ""))
    return found
