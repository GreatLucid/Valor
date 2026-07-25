"""
VALOR TIME SPEECH HELPERS

Human race-engineer phrasing for lap times and time deltas.
- Lap times: 1:31.200 -> "one minute thirty one seconds and two tenths"
- Lap times: 1:31.210 -> "one minute thirty one seconds point two one"
- Lap times: 59.717 -> "fifty nine seconds point seven one seven"
- Deltas: 0.20 -> "two tenths"; 0.05 -> "five hundredths"

No telemetry access. No side effects.
"""
from __future__ import annotations

import math
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Optional, Tuple

_ONES = [
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_DIGIT_WORDS = {str(i): w for i, w in enumerate(_ONES[:10])}


def number_words(value: Any) -> str:
    try:
        n = int(value)
    except Exception:
        return str(value)
    if n < 0:
        return "minus " + number_words(abs(n))
    if n < 20:
        return _ONES[n]
    if n < 100:
        tens, ones = divmod(n, 10)
        return _TENS[tens] if ones == 0 else f"{_TENS[tens]} {number_words(ones)}"
    if n < 1000:
        hundreds, rem = divmod(n, 100)
        return f"{number_words(hundreds)} hundred" if rem == 0 else f"{number_words(hundreds)} hundred {number_words(rem)}"
    return str(n)


def _decimal_from_value(value: Any) -> Optional[Decimal]:
    if value in [None, "", "--", "Unknown", "Unavailable", "None"]:
        return None
    try:
        if isinstance(value, Decimal):
            return value
        text = str(value).strip()
        if not text:
            return None
        text = text.replace("−", "-")
        # Strip common display suffixes, but do not destroy m:ss values.
        if text.lower().endswith("sec"):
            text = text[:-3].strip()
        if text.lower().endswith("seconds"):
            text = text[:-7].strip()
        if text.lower().endswith("s") and text.count(":") == 0:
            text = text[:-1].strip()
        if ":" in text:
            mins_s, secs_s = text.split(":", 1)
            mins = Decimal(str(int(float(mins_s.strip()))))
            secs = Decimal(secs_s.strip())
            return (mins * Decimal("60")) + secs
        return Decimal(text)
    except (InvalidOperation, ValueError, TypeError):
        try:
            return Decimal(str(float(value)))
        except Exception:
            return None


def parse_seconds(value: Any) -> Optional[float]:
    dec = _decimal_from_value(value)
    if dec is None:
        return None
    try:
        return float(dec)
    except Exception:
        return None


def _split_time_parts(value: Any) -> Optional[Tuple[int, int, int]]:
    """Return minutes, whole seconds, milliseconds, rounded to nearest ms."""
    dec = _decimal_from_value(value)
    if dec is None:
        return None
    try:
        if dec < 0:
            dec = abs(dec)
        total_ms = int((dec * Decimal("1000")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        total_seconds, ms = divmod(total_ms, 1000)
        mins, whole_secs = divmod(total_seconds, 60)
        return int(mins), int(whole_secs), int(ms)
    except Exception:
        return None


def _millisecond_decimal_phrase(ms: int) -> str:
    ms = int(ms)
    if ms <= 0:
        return ""
    if ms % 100 == 0:
        tenths = ms // 100
        unit = "tenth" if tenths == 1 else "tenths"
        return f"and {number_words(tenths)} {unit}"
    digits = f"{ms:03d}".rstrip("0")
    return "point " + " ".join(_DIGIT_WORDS.get(ch, ch) for ch in digits)


def lap_time_to_speech(value: Any, *, include_flat: bool = False, fallback: str = "unavailable") -> str:
    parts = _split_time_parts(value)
    if parts is None:
        return fallback if fallback is not None else str(value)
    mins, secs, ms = parts
    frac = _millisecond_decimal_phrase(ms)

    second_unit = "second" if secs == 1 else "seconds"
    if mins > 0:
        minute_unit = "minute" if mins == 1 else "minutes"
        # Race engineers normally still say the seconds after the minute.
        base = f"{number_words(mins)} {minute_unit} {number_words(secs)} {second_unit}"
    else:
        base = f"{number_words(secs)} {second_unit}"

    if frac:
        return f"{base} {frac}"
    if include_flat:
        return f"{base} flat"
    return base


def lap_time_to_display(value: Any, decimals: int = 3, fallback: str = "--") -> str:
    sec = parse_seconds(value)
    if sec is None:
        return fallback
    mins = int(sec // 60)
    rem = sec - mins * 60
    if mins > 0:
        return f"{mins}:{rem:06.{int(decimals)}f}"
    return f"{rem:.{int(decimals)}f}"


def delta_to_speech(value: Any, *, fallback: str = "unknown") -> str:
    sec = parse_seconds(value)
    if sec is None:
        return fallback
    sign = "minus " if sec < 0 else ""
    sec = abs(sec)
    # Race deltas under one second are best heard as tenths/hundredths.
    if sec < 0.995:
        hundredths = int(Decimal(str(sec * 100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        if hundredths <= 0:
            return "less than a hundredth"
        if hundredths % 10 == 0:
            tenths = hundredths // 10
            unit = "tenth" if tenths == 1 else "tenths"
            return f"{sign}{number_words(tenths)} {unit}"
        unit = "hundredth" if hundredths == 1 else "hundredths"
        return f"{sign}{number_words(hundredths)} {unit}"
    # Larger deltas should still be easy to hear.
    rounded = Decimal(str(sec)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    whole = int(rounded)
    tenths = int((rounded - Decimal(whole)) * Decimal(10))
    if tenths == 0:
        unit = "second" if whole == 1 else "seconds"
        return f"{sign}{number_words(whole)} {unit}"
    unit = "second" if whole == 1 else "seconds"
    tenth_unit = "tenth" if tenths == 1 else "tenths"
    return f"{sign}{number_words(whole)} {unit} and {number_words(tenths)} {tenth_unit}"


def clean_spoken_time_text(text: Any) -> str:
    """Last-mile cleanup for repeated suffixes and awkward time artifacts."""
    out = str(text or "")
    out = re.sub(r"\bseconds\s+seconds\b", "seconds", out, flags=re.IGNORECASE)
    out = re.sub(r"\bsecond\s+seconds\b", "seconds", out, flags=re.IGNORECASE)
    out = re.sub(r"\s+", " ", out).strip()
    return out


# ---------------------------------------------------------------------------
# Last-mile radio/UI normalization
# ---------------------------------------------------------------------------
_WORD_TO_NUM = {v: k for k, v in enumerate(_ONES[:20])}
_WORD_TO_NUM.update({v: i * 10 for i, v in enumerate(_TENS) if v})
_WORD_TO_NUM.update({"a": 1, "an": 1})
_DIGIT_WORD_TO_DIGIT = {v: k for k, v in _DIGIT_WORDS.items()}


def _words_to_int(text: Any) -> Optional[int]:
    raw = str(text or "").strip().lower().replace("-", " ")
    raw = re.sub(r"\band\b", " ", raw)
    raw = re.sub(r"\s+", " ", raw).strip()
    if not raw:
        return None
    try:
        return int(raw)
    except Exception:
        pass
    total = 0
    current = 0
    found = False
    for tok in raw.split():
        if tok in _WORD_TO_NUM:
            current += int(_WORD_TO_NUM[tok])
            found = True
        elif tok == "hundred":
            current = max(1, current) * 100
            found = True
        else:
            return None
    total += current
    return total if found else None


def _decimal_words_to_digits(text: Any) -> str:
    out = []
    for tok in re.sub(r"[^a-z0-9\s-]+", " ", str(text or "").lower()).replace("-", " ").split():
        if tok.isdigit():
            out.extend(list(tok))
        elif tok in _DIGIT_WORD_TO_DIGIT:
            out.append(_DIGIT_WORD_TO_DIGIT[tok])
    return "".join(out)


def _display_from_seconds_value(seconds: Any, decimals: int = 3, fallback: str = "--") -> str:
    return lap_time_to_display(seconds, decimals=decimals, fallback=fallback)


def normalize_time_text_for_speech(text: Any) -> str:
    """Convert display/raw lap-time artifacts into race-engineer speech.

    This is intentionally conservative for deltas. Full lap/pace time patterns are
    converted, while small delta phrases like "0.24 seconds" are left alone for
    delta-specific callers to phrase as tenths/hundredths.
    """
    out = str(text or "")
    if not out.strip():
        return out

    def repl_colon(m):
        raw = f"{m.group(1)}:{m.group(2)}"
        return lap_time_to_speech(raw, fallback=raw)

    out = re.sub(r"\b(\d{1,2}):(\d{2}(?:\.\d{1,3})?)\b", repl_colon, out)

    def repl_numeric_min(m):
        mins = int(float(m.group(1)))
        secs = Decimal(str(m.group(2)))
        total = Decimal(mins) * Decimal("60") + secs
        return lap_time_to_speech(total, fallback=m.group(0))

    out = re.sub(
        r"\b(\d+)\s*(?:minute|minutes|min|mins)\s+(\d{1,2}(?:\.\d{1,3})?)\s*(?:second|seconds|sec|secs|s)?\b",
        repl_numeric_min,
        out,
        flags=re.IGNORECASE,
    )

    def repl_big_seconds(m):
        raw_num = m.group(1)
        sec = parse_seconds(raw_num)
        if sec is None or sec < 10.0:
            return m.group(0)
        return lap_time_to_speech(sec, fallback=m.group(0))

    out = re.sub(r"\b(\d{2,3}(?:\.\d{1,3})?)\s*(?:second|seconds|sec|secs)\b", repl_big_seconds, out, flags=re.IGNORECASE)
    return clean_spoken_time_text(out)


def normalize_time_text_for_display(text: Any, decimals: int = 3) -> str:
    """Convert spoken/raw lap-time phrases into numeric display text.

    UI/overlays/comm-log should be fast to read while driving, so lap times are
    shown numerically, always with the requested decimal precision.
    """
    out = str(text or "")
    if not out.strip():
        return out
    decimals = max(0, min(6, int(decimals)))

    def repl_colon(m):
        raw = f"{m.group(1)}:{m.group(2)}"
        return _display_from_seconds_value(raw, decimals=decimals, fallback=raw)

    out = re.sub(r"\b(\d{1,2}):(\d{2}(?:\.\d{1,6})?)\b", repl_colon, out)

    def repl_numeric_min(m):
        mins = int(float(m.group(1)))
        secs = Decimal(str(m.group(2)))
        total = Decimal(mins) * Decimal("60") + secs
        return _display_from_seconds_value(total, decimals=decimals, fallback=m.group(0))

    out = re.sub(
        r"\b(\d+)\s*(?:minute|minutes|min|mins)\s+(\d{1,2}(?:\.\d{1,6})?)\s*(?:second|seconds|sec|secs|s)?\b",
        repl_numeric_min,
        out,
        flags=re.IGNORECASE,
    )

    num_word = r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|and|a|an|\d+)"
    point_digit = r"(?:zero|one|two|three|four|five|six|seven|eight|nine|oh|\d)"

    def repl_word_min(m):
        mins = _words_to_int(m.group("mins"))
        secs = _words_to_int(m.group("secs"))
        if mins is None or secs is None:
            return m.group(0)
        ms = 0
        point = m.group("point")
        tenths = m.group("tenths")
        if point:
            digits = _decimal_words_to_digits(point.replace("oh", "zero"))[:3]
            if digits:
                ms = int((digits + "000")[:3])
        elif tenths:
            tv = _words_to_int(tenths)
            if tv is not None:
                ms = max(0, min(9, tv)) * 100
        total = mins * 60 + secs + (ms / 1000.0)
        return _display_from_seconds_value(total, decimals=decimals, fallback=m.group(0))

    out = re.sub(
        rf"\b(?P<mins>{num_word}(?:\s+{num_word}){{0,3}})\s+minutes?\s+(?P<secs>{num_word}(?:\s+{num_word}){{0,3}})\s+seconds?(?:\s+(?:and\s+(?P<tenths>{num_word}(?:\s+{num_word}){{0,2}})\s+tenths?|point\s+(?P<point>{point_digit}(?:\s+{point_digit}){{0,5}})))?\b",
        repl_word_min,
        out,
        flags=re.IGNORECASE,
    )

    def repl_word_sec(m):
        secs = _words_to_int(m.group("secs"))
        if secs is None:
            return m.group(0)
        ms = 0
        point = m.group("point")
        tenths = m.group("tenths")
        if point:
            digits = _decimal_words_to_digits(point.replace("oh", "zero"))[:3]
            if digits:
                ms = int((digits + "000")[:3])
        elif tenths:
            tv = _words_to_int(tenths)
            if tv is not None:
                ms = max(0, min(9, tv)) * 100
        total = secs + (ms / 1000.0)
        return _display_from_seconds_value(total, decimals=decimals, fallback=m.group(0))

    out = re.sub(
        rf"\b(?P<secs>{num_word}(?:\s+{num_word}){{0,3}})\s+seconds?(?:\s+(?:and\s+(?P<tenths>{num_word}(?:\s+{num_word}){{0,2}})\s+tenths?|point\s+(?P<point>{point_digit}(?:\s+{point_digit}){{0,5}})))\b",
        repl_word_sec,
        out,
        flags=re.IGNORECASE,
    )

    def repl_big_seconds(m):
        sec = parse_seconds(m.group(1))
        if sec is None or sec < 10.0:
            return m.group(0)
        return _display_from_seconds_value(sec, decimals=decimals, fallback=m.group(0))

    out = re.sub(r"\b(\d{2,3}(?:\.\d{1,6})?)\s*(?:second|seconds|sec|secs)\b", repl_big_seconds, out, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", out).strip()
