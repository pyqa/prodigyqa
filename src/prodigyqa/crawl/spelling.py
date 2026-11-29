"""The spelling check: words on crawled pages that no dictionary knows.

Precision comes first, so every warning is worth reading. A word is checked
only when it is plain lower case, or capitalised at the start of a line or
sentence; capitalised words in the middle of a sentence are names, and
``MixedCase``, ``ALLCAPS`` and words with digits are code or product names.
Your own words go in ``words``.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

from prodigyqa.config import ConfigError
from prodigyqa.crawl.site import PageContent
from prodigyqa.nfr.visit import redact_url
from prodigyqa.results import Category, CheckResult, Finding, Severity, Status

MAX_WORDS = 50
"""Misspellings listed in the report, most frequent first."""

INSTALL_HINT = "The spelling check needs the crawl extra: pip install 'prodigyqa[crawl]'"

LANGUAGES = ("en", "es", "fr", "pt", "de", "it", "ru", "ar", "lv", "eu", "nl", "fa")
"""Languages the bundled dictionaries cover, by their two-letter code."""

_APOSTROPHE = "\u2019"
"""The typographic apostrophe, read as a plain one."""
_TOKEN = re.compile(r"[^\W\d_]+(?:['\u2019][^\W\d_]+)*|[.!?:\n]|\S")
_SENTENCE_END = frozenset(".!?:\n")


class Dictionary:
    """Knows which words are spelt right, in one language."""

    def __init__(self, language: str, extra: Iterable[str] = ()) -> None:
        from spellchecker import SpellChecker

        self._checker = SpellChecker(language=language)
        self._extra = {w.lower() for w in extra}

    def unknown(self, words: Iterable[str]) -> set[str]:
        """The words that aren't in the dictionary or the project's own list."""
        lowered = {w.lower() for w in words} - self._extra
        return set(self._checker.unknown(lowered))

    def suggest(self, word: str) -> str | None:
        """The likeliest intended word, if there is a close one."""
        found = self._checker.correction(word)
        return found if found and found != word else None


Dictionaries = Callable[[str], Dictionary | None]
"""Gets the dictionary for a language code, or None when there isn't one."""


def words_to_check(text: str) -> list[str]:
    """The words of ``text`` that are worth checking, as written."""
    out: list[str] = []
    sentence_start = True
    for token in _TOKEN.findall(text):
        if token in _SENTENCE_END:
            sentence_start = True
            continue
        if not token[0].isalpha():
            sentence_start = False
            continue
        word = token.replace(_APOSTROPHE, "'")
        if word.lower().endswith("'s"):
            word = word[:-2]
        starts = sentence_start
        sentence_start = False
        if len(word) < 3 or "'" in word:
            continue
        if word.islower() or (starts and word[0].isupper() and word[1:].islower()):
            out.append(word)
    return out


def read_words(entries: Sequence[str], base: Path) -> list[str]:
    """Words from ``words`` in the config: each entry is a word, or a ``.txt`` file of them."""
    found: list[str] = []
    for entry in entries:
        path = base / entry
        if entry.endswith(".txt"):
            if not path.is_file():
                msg = (
                    f"The word list {path} in crawl.words doesn't exist. Create it or fix the path."
                )
                raise ConfigError(msg)
            for line in path.read_text(encoding="utf-8").splitlines():
                word = line.split("#", 1)[0].strip()
                if word:
                    found.append(word)
        else:
            found.append(entry)
    return found


def language_of(lang: str) -> str:
    """``"en-GB"`` -> ``"en"``. Pages with no ``lang`` attribute are read as English."""
    return (lang or "en").split("-")[0].split("_")[0].lower()


def default_dictionaries(words: Iterable[str]) -> Dictionaries | None:
    """Dictionaries from the crawl extra, or None when it isn't installed."""
    try:
        import spellchecker  # noqa: F401
    except ImportError:
        return None
    extra = list(words)
    cache: dict[str, Dictionary | None] = {}

    def get(language: str) -> Dictionary | None:
        if language not in cache:
            cache[language] = Dictionary(language, extra) if language in LANGUAGES else None
        return cache[language]

    return get


def check_spelling(
    pages: Sequence[PageContent],
    dictionaries: Dictionaries | None,
    *,
    target: str = "",
) -> CheckResult:
    """Warn about words no dictionary knows. Never fails: spelling doesn't gate a release."""
    if dictionaries is None:
        return CheckResult(
            "spelling",
            Category.CONTENT,
            Status.SKIPPED,
            target=target,
            gate=False,
            message="No dictionary installed.",
            hint=INSTALL_HINT,
        )
    pages_by_word: dict[str, list[str]] = {}
    counts: dict[str, int] = {}
    suggestions: dict[str, Dictionary] = {}
    unsupported: set[str] = set()
    checked = 0
    for page in pages:
        language = language_of(page.lang)
        dictionary = dictionaries(language)
        if dictionary is None:
            unsupported.add(language)
            continue
        checked += 1
        words = words_to_check(page.text)
        unknown = dictionary.unknown(words)
        for word in words:
            key = word.lower()
            if key in unknown:
                counts[key] = counts.get(key, 0) + 1
                where = pages_by_word.setdefault(key, [])
                if page.url not in where:
                    where.append(page.url)
                suggestions.setdefault(key, dictionary)
    ranked = sorted(counts, key=lambda w: (-counts[w], w))
    findings: list[Finding] = []
    for word in ranked[:MAX_WORDS]:
        found_on = pages_by_word[word]
        guess = suggestions[word].suggest(word)
        more = f" and {len(found_on) - 3} more" if len(found_on) > 3 else ""
        findings.append(
            Finding(
                "spelling",
                f"{word!r} isn't in the dictionary ({counts[word]} time(s)).",
                Severity.MINOR,
                hint=f"Did you mean {guess!r}? If not, add it to words."
                if guess
                else "If it's right, add it to words in [tool.prodigyqa.crawl].",
                where=", ".join(redact_url(u) for u in found_on[:3]) + more,
            )
        )
    note = (
        f" Pages in {', '.join(sorted(unsupported))} weren't checked: no dictionary."
        if unsupported
        else ""
    )
    if checked == 0:
        return CheckResult(
            "spelling",
            Category.CONTENT,
            Status.SKIPPED,
            target=target,
            gate=False,
            message=f"No page was in a language with a dictionary.{note}",
        )
    return CheckResult(
        "spelling",
        Category.CONTENT,
        Status.WARNED if findings else Status.PASSED,
        target=target,
        gate=False,
        message=(
            f"{len(counts)} word(s) not in the dictionary on {checked} page(s).{note}"
            if findings
            else f"No unknown words on {checked} page(s).{note}"
        ),
        hint="Fix the typos; add names and product words to words in [tool.prodigyqa.crawl]."
        if findings
        else "",
        metrics={"pages": float(checked), "unknown_words": float(len(counts))},
        findings=findings,
    )
