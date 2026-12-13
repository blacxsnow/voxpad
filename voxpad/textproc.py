# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Deterministic post-processing for dictated text.

This module deliberately does not invent content: it fixes spacing,
capitalization, and a conservative set of spoken number/date/time forms. It
never adds a terminal period and never deletes a dictated segment.
"""

from __future__ import annotations

import re
from typing import Optional

# ---------------------------------------------------------------------------
# Command normalisation
# ---------------------------------------------------------------------------


def normalize_command_text(text: str) -> str:
    """Lowercase words only, so 'Next line.' matches the command table."""
    key = re.sub(r"[^a-z ]+", " ", text.lower())
    return re.sub(r"\s+", " ", key).strip()


# ---------------------------------------------------------------------------
# Number vocabulary
# ---------------------------------------------------------------------------

_UNITS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "oh": 0,
}

_TENS = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}

_SCALES = {"hundred": 100, "thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000}

_ORDINALS = {
    "first": 1,
    "second": 2,
    "third": 3,
    "fourth": 4,
    "fifth": 5,
    "sixth": 6,
    "seventh": 7,
    "eighth": 8,
    "ninth": 9,
    "tenth": 10,
    "eleventh": 11,
    "twelfth": 12,
    "thirteenth": 13,
    "fourteenth": 14,
    "fifteenth": 15,
    "sixteenth": 16,
    "seventeenth": 17,
    "eighteenth": 18,
    "nineteenth": 19,
    "twentieth": 20,
    "thirtieth": 30,
}

_MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]

_NUMBER_WORDS = set(_UNITS) | set(_TENS) | set(_SCALES)
_NUM_WORD_ALT = "|".join(sorted(map(re.escape, _NUMBER_WORDS), key=len, reverse=True))
_NUM = f"(?:{_NUM_WORD_ALT})"
# A phrase must start with a number word; "and" is only allowed between words,
# so "₹500 and 20%" keeps its conjunction.
_NUM_PHRASE = (
    rf"(?:(?:minus|negative)[\s-]+)?{_NUM}"
    rf"(?:[\s-]+(?:and[\s-]+)?{_NUM})*"
    rf"(?:[\s-]+point[\s-]+{_NUM}(?:[\s-]+{_NUM})*)?"
)
_CURRENCY = {
    "rupee": "₹",
    "rupees": "₹",
    "dollar": "$",
    "dollars": "$",
    "euro": "€",
    "euros": "€",
    "pound": "£",
    "pounds": "£",
}


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z]+", text.lower())


def _parse_int(tokens: list[str]) -> Optional[int]:
    if not tokens:
        return None
    total = 0
    current = 0
    for token in tokens:
        if token == "and":
            continue
        if token in _UNITS:
            current += _UNITS[token]
        elif token in _TENS:
            current += _TENS[token]
        elif token == "hundred":
            current = (current or 1) * 100
        elif token in ("thousand", "million", "billion"):
            total += (current or 1) * _SCALES[token]
            current = 0
        else:
            return None
    return total + current


def _parse_number(text: str) -> Optional[float]:
    tokens = _tokens(text)
    if not tokens:
        return None
    sign = 1.0
    if tokens[0] in ("minus", "negative"):
        sign = -1.0
        tokens = tokens[1:]
    if not tokens:
        return None
    if "point" in tokens:
        index = tokens.index("point")
        integer_part = _parse_int(tokens[:index]) if index else 0
        if integer_part is None:
            return None
        fraction_digits: list[str] = []
        for token in tokens[index + 1 :]:
            if token in _UNITS and _UNITS[token] <= 9:
                fraction_digits.append(str(_UNITS[token]))
            else:
                return None
        if not fraction_digits:
            return None
        return sign * float(f"{integer_part}.{''.join(fraction_digits)}")
    value = _parse_int(tokens)
    return None if value is None else sign * value


def _numeric_token_count(text: str) -> int:
    return sum(1 for token in _tokens(text) if token in _UNITS or token in _TENS or token in _SCALES)


def _format_number(value: float) -> str:
    if value.is_integer():
        return f"{int(value):,}"
    return f"{value:g}"


# ---------------------------------------------------------------------------
# Dates and years
# ---------------------------------------------------------------------------


def _day_alternatives() -> str:
    phrases: set[str] = set()
    for number in range(1, 32):
        cardinal = _int_to_words(number)
        ordinal = _int_to_ordinal(number)
        for phrase in (cardinal, ordinal):
            phrases.add(re.escape(phrase).replace(r"\ ", r"[\s-]+"))
    # Longest first so "twenty first" wins over "twenty".
    return "|".join(sorted(phrases, key=len, reverse=True))


def _int_to_words(number: int) -> str:
    if number < 20:
        return {v: k for k, v in _UNITS.items()}.get(number, str(number))
    tens, unit = divmod(number, 10)
    tens_word = {v: k for k, v in _TENS.items()}[tens * 10]
    return tens_word if unit == 0 else f"{tens_word} {_int_to_words(unit)}"


def _int_to_ordinal(number: int) -> str:
    irregular = {
        1: "first",
        2: "second",
        3: "third",
        4: "fourth",
        5: "fifth",
        6: "sixth",
        7: "seventh",
        8: "eighth",
        9: "ninth",
        10: "tenth",
        11: "eleventh",
        12: "twelfth",
        13: "thirteenth",
        14: "fourteenth",
        15: "fifteenth",
        16: "sixteenth",
        17: "seventeenth",
        18: "eighteenth",
        19: "nineteenth",
        20: "twentieth",
        30: "thirtieth",
    }
    if number in irregular:
        return irregular[number]
    tens, unit = divmod(number, 10)
    tens_word = {v: k for k, v in _TENS.items()}[tens * 10]
    return f"{tens_word} {irregular[unit]}"


_DAY_ALT = _day_alternatives()
_YEAR_WORDS_ALT = (
    r"(?:nineteen|twenty)[\s-]+"
    r"(?:(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
    r"(?:[\s-]+(?:one|two|three|four|five|six|seven|eight|nine))?"
    r"|oh|zero[\s-]+(?:one|two|three|four|five|six|seven|eight|nine))"
    r"|two[\s-]+thousand"
    r"(?:[\s-]+(?:and[\s-]+)?"
    r"(?:(?:one|two|three|four|five|six|seven|eight|nine)[\s-]+)?"
    r"(?:hundred|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
    r"(?:[\s-]+(?:one|two|three|four|five|six|seven|eight|nine))?)?"
)
_YEAR_ALT = rf"(?:\d{{4}}|{_YEAR_WORDS_ALT})"

_MONTH_FIRST_RE = re.compile(
    rf"\b({'|'.join(_MONTHS)})\s+(?:the\s+)?({_DAY_ALT})"
    rf"(?:,?\s+(?:of\s+)?({_YEAR_ALT}))?",
    re.IGNORECASE,
)
_DAY_OF_MONTH_RE = re.compile(
    rf"\b(?:the\s+)?({_DAY_ALT})\s+of\s+({'|'.join(_MONTHS)})"
    rf"(?:,?\s+({_YEAR_ALT}))?",
    re.IGNORECASE,
)
_YEAR_RE = re.compile(rf"\b({_YEAR_ALT})\b", re.IGNORECASE)


def _parse_day(text: str) -> Optional[int]:
    tokens = _tokens(text)
    if not tokens:
        return None
    if len(tokens) == 1 and tokens[0] in _ORDINALS:
        return _ORDINALS[tokens[0]]
    if len(tokens) == 2 and tokens[0] in _TENS and tokens[1] in _ORDINALS:
        # "twenty first"
        return _TENS[tokens[0]] + _ORDINALS[tokens[1]]
    value = _parse_int(tokens)
    if value is None:
        return None
    return value if 1 <= value <= 31 else None


def _parse_year(text: str) -> Optional[int]:
    tokens = _tokens(text)
    if not tokens:
        return None
    if tokens[0] in ("nineteen", "twenty") and len(tokens) > 1:
        base = 1900 if tokens[0] == "nineteen" else 2000
        if tokens[1] in ("oh", "zero") and len(tokens) == 2:
            remainder = _UNITS[tokens[1]]
        else:
            remainder = _parse_int(tokens[1:])
        if remainder is None:
            return None
        year = base + remainder
        return year if 1900 <= year <= 2099 else None
    value = _parse_int(tokens)
    if value is None:
        return None
    return value if 1900 <= value <= 2099 else None


def _date_replacement(day_text: str, month: str, year_text: Optional[str]) -> Optional[str]:
    day = _parse_day(day_text)
    if day is None:
        return None
    result = f"{month} {day}"
    if year_text:
        year = _parse_year(year_text)
        if year is not None:
            result += f", {year}"
    return result


def _replace_dates(text: str) -> str:
    def month_first(match: re.Match[str]) -> str:
        replacement = _date_replacement(match.group(2), match.group(1), match.group(3))
        return replacement or match.group(0)

    def day_first(match: re.Match[str]) -> str:
        replacement = _date_replacement(match.group(1), match.group(2), match.group(3))
        return replacement or match.group(0)

    text = _DAY_OF_MONTH_RE.sub(day_first, text)
    return _MONTH_FIRST_RE.sub(month_first, text)


# ---------------------------------------------------------------------------
# Times, currency, percent, years, generic numbers
# ---------------------------------------------------------------------------


def _time_value(text: str) -> Optional[tuple[int, int]]:
    tokens = _tokens(text)
    if not tokens:
        return None
    hour = _parse_int([tokens[0]])
    if hour is None or not 1 <= hour <= 12:
        return None
    if len(tokens) == 1:
        return hour, 0
    minutes = _parse_int(tokens[1:])
    if minutes is None or not 0 <= minutes <= 59:
        return None
    return hour, minutes


def _replace_times(text: str) -> str:
    def with_ampm(match: re.Match[str]) -> str:
        value = _time_value(match.group(1))
        if value is None:
            return match.group(0)
        hour, minutes = value
        suffix = "AM" if match.group(2).lower().startswith("a") else "PM"
        clock = f"{hour}:{minutes:02d}" if minutes else str(hour)
        return f"{clock} {suffix}"

    text = re.sub(
        rf"\b({_NUM_PHRASE})\s*"
        r"(a\.?m\.?|p\.?m\.?)\b",
        with_ampm,
        text,
        flags=re.IGNORECASE,
    )

    def with_oclock(match: re.Match[str]) -> str:
        value = _time_value(match.group(1))
        if value is None:
            return match.group(0)
        hour, minutes = value
        clock = f"{hour}:{minutes:02d}" if minutes else str(hour)
        return f"{clock} o'clock"

    text = re.sub(
        rf"\b({_NUM_PHRASE})\s+o'?clock\b",
        with_oclock,
        text,
        flags=re.IGNORECASE,
    )
    # Normalise already-numeric forms: "5pm", "5 p.m." -> "5 PM".
    return re.sub(
        r"\b(\d{1,2}(?::\d{2})?)\s*(a\.?m\.?|p\.?m\.?)\b",
        lambda m: f"{m.group(1)} {'AM' if m.group(2).lower().startswith('a') else 'PM'}",
        text,
        flags=re.IGNORECASE,
    )


def _replace_currency(text: str) -> str:
    def convert(match: re.Match[str]) -> str:
        number = _parse_number(match.group(1))
        symbol = _CURRENCY.get(match.group(2).lower())
        if number is None or symbol is None:
            return match.group(0)
        return f"{symbol}{_format_number(number)}"

    text = re.sub(
        rf"\b({_NUM_PHRASE})\s+"
        r"(rupees?|dollars?|euros?|pounds?)\b",
        convert,
        text,
        flags=re.IGNORECASE,
    )

    def convert_numeric(match: re.Match[str]) -> str:
        symbol = _CURRENCY.get(match.group(2).lower())
        if symbol is None:
            return match.group(0)
        return f"{symbol}{match.group(1)}"

    return re.sub(
        r"\b(\d[\d,]*(?:\.\d+)?)\s+(rupees?|dollars?|euros?|pounds?)\b",
        convert_numeric,
        text,
        flags=re.IGNORECASE,
    )


def _replace_percent(text: str) -> str:
    def convert(match: re.Match[str]) -> str:
        number = _parse_number(match.group(1))
        if number is None:
            return match.group(0)
        return f"{_format_number(number)}%"

    text = re.sub(
        rf"\b((?:point[\s-]+)?{_NUM_PHRASE})\s+"
        r"(?:percent|per\s+cent)\b",
        convert,
        text,
        flags=re.IGNORECASE,
    )
    return re.sub(
        r"\b(\d+(?:\.\d+)?)\s+(?:percent|per\s+cent)\b",
        lambda m: f"{m.group(1)}%",
        text,
        flags=re.IGNORECASE,
    )


def _replace_years(text: str) -> str:
    def convert(match: re.Match[str]) -> str:
        year = _parse_year(match.group(1))
        return str(year) if year is not None else match.group(0)

    text = _YEAR_RE.sub(convert, text)
    # "two thousand twenty-six" is not covered by the two-part pattern.
    return re.sub(
        r"\btwo[\s-]+thousand(?:[\s-]+(?:and[\s-]+)?"
        r"(?:(?:one|two|three|four|five|six|seven|eight|nine)[\s-]+)?"
        r"(?:hundred|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
        r"(?:[\s-]+(?:one|two|three|four|five|six|seven|eight|nine))?)?\b",
        lambda m: str(_parse_year(m.group(0)) or m.group(0)),
        text,
        flags=re.IGNORECASE,
    )


def _replace_generic_numbers(text: str) -> str:
    pattern = re.compile(
        rf"\b{_NUM_PHRASE}\b",
        re.IGNORECASE,
    )

    def convert(match: re.Match[str]) -> str:
        phrase = match.group(0)
        if _numeric_token_count(phrase) < 2:
            return phrase
        number = _parse_number(phrase)
        if number is None:
            return phrase
        return _format_number(number)

    return pattern.sub(convert, text)


# ---------------------------------------------------------------------------
# Spacing / capitalization
# ---------------------------------------------------------------------------

_ABBREVIATIONS = {"e.g", "i.e", "etc", "vs", "mr", "mrs", "ms", "dr", "prof", "st", "no", "ave", "rd"}


def _space_punctuation(text: str) -> str:
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"[ \t]*\n[ \t]*", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    # No space before closing punctuation.
    text = re.sub(r"\s+([,.;:!?%)\]])", r"\1", text)
    # No space just inside brackets/quotes.
    text = re.sub(r"([(\[{])\s+", r"\1", text)
    text = re.sub(r"\s+([)\]}])", r"\1", text)
    # One space after these when a word follows.
    text = re.sub(r"([,;:])(?=[A-Za-z])", r"\1 ", text)
    # Remove spaces before an apostrophe/quote closing a word.
    text = re.sub(r"\s+([’”])", r"\1", text)
    text = re.sub(r"([‘“])\s+", r"\1", text)
    # Strip trailing whitespace per line.
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return text.strip()


def _previous_word(prefix: str) -> str:
    match = re.search(r"([A-Za-z][A-Za-z.]*)$", prefix)
    if not match:
        return ""
    return match.group(1).lower().rstrip(".")


def _capitalize_sentences(text: str, capitalize_start: bool = True) -> str:
    if not text:
        return text

    chars = list(text)
    capitalize_next = capitalize_start
    for index, char in enumerate(chars):
        if capitalize_next and char.isalpha():
            chars[index] = char.upper()
            capitalize_next = False
        elif char in ".!?":
            # Do not treat common abbreviations or initialisms as sentence ends.
            prefix = "".join(chars[max(0, index - 12) : index])
            previous = _previous_word(prefix)
            if previous in _ABBREVIATIONS or (len(previous) == 1 and previous.isalpha()):
                continue
            capitalize_next = True
        elif char == "\n":
            capitalize_next = True
        elif char == "•":
            capitalize_next = True
        elif not char.isspace():
            capitalize_next = False
    text = "".join(chars)
    text = re.sub(r"\bi\b", "I", text)
    text = re.sub(
        r"\bi(['’])(m|ll|ve|d)\b",
        lambda m: "I" + m.group(1) + m.group(2),
        text,
        flags=re.IGNORECASE,
    )
    return text


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def finalize_text(
    text: str,
    *,
    smart_punctuation: bool = True,
    normalize_numbers: bool = True,
    capitalize_start: bool = True,
) -> str:
    """Clean a finalized utterance without inventing a terminal period."""
    if not text.strip():
        return ""
    if normalize_numbers:
        text = _replace_dates(text)
        text = _replace_times(text)
        text = _replace_currency(text)
        text = _replace_percent(text)
        text = _replace_years(text)
        text = _replace_generic_numbers(text)
    if smart_punctuation:
        text = _space_punctuation(text)
        text = _capitalize_sentences(text, capitalize_start=capitalize_start)
    return text.strip()
