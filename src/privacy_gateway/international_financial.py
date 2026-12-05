"""Pure foreign financial format checks used by detection under ADR-488."""

from __future__ import annotations

import re

from privacy_gateway.financial_registry import BBAN_FORMATS, ISO_ALPHA2
from privacy_gateway.models import EntityType

_GROUPED_DIGITS = re.compile(r"[0-9]+(?:(?:[ \u00a0][0-9]+)+|(?:-[0-9]+)+)?")
_SORT_CODE = re.compile(
    r"[0-9]{6}|[0-9]{2}(?:-[0-9]{2}-[0-9]{2}|[ \u00a0][0-9]{2}[ \u00a0][0-9]{2})"
)
_IBAN_PRINTED = re.compile(
    r"[A-Za-z0-9]{4}(?:[ \u00a0\u202f][A-Za-z0-9]{4})*"
    r"[ \u00a0\u202f][A-Za-z0-9]{1,4}"
)
_NUMERIC_SEPARATORS = str.maketrans("", "", " -\u00a0")
_IBAN_SEPARATORS = str.maketrans("", "", " \u00a0\u202f")
# SWIFT also uses XK in BICs even though it is outside assigned ISO alpha-2.
# https://www.procreditbank-kos.com/eng/for-you/digital-services/ebanking-dhe-transfers/
_SWIFT_COUNTRY_CODES = ISO_ALPHA2 | {"XK"}
_CHARACTERS = {"n": "[0-9]", "a": "[A-Z]", "c": "[A-Z0-9]"}
_BBAN_PATTERNS = {
    code: re.compile(
        "".join(
            f"{_CHARACTERS[kind]}{{{length}}}"
            for length, kind in re.findall(r"([0-9]+)([nac])", structure)
        )
    )
    for code, structure in BBAN_FORMATS.items()
}


def aba_number(value: str) -> str | None:
    """Return a structurally valid compact ABA number for jurisdiction checks."""
    if not re.fullmatch(r"[0-9]{9}", value) or value == "000000000":
        return None
    weights = (3, 7, 1)
    return (
        value
        if sum(int(d) * weights[i % 3] for i, d in enumerate(value)) % 10 == 0
        else None
    )


def sort_code(value: str) -> str | None:
    """Return the compact form of a supported sort code."""
    if not _SORT_CODE.fullmatch(value):
        return None
    compact = value.translate(_NUMERIC_SEPARATORS)
    return compact if compact != "000000" else None


def _valid_account(value: str, kind: EntityType) -> bool:
    if _GROUPED_DIGITS.fullmatch(value):
        digits = value.translate(_NUMERIC_SEPARATORS)
        length_ok = (
            len(digits) == 8 if kind == EntityType.UKACCOUNT else len(digits) <= 17
        )
        return length_ok and bool(digits.strip("0"))
    return (
        kind == EntityType.USACCOUNT
        and re.fullmatch(r"[A-Za-z0-9]{1,17}", value) is not None
        and any(char.isdigit() for char in value)
    )


def _valid_iban(value: str) -> bool:
    if not 5 <= len(value) <= 42:
        return False
    if not (re.fullmatch(r"[A-Za-z0-9]+", value) or _IBAN_PRINTED.fullmatch(value)):
        return False
    compact = value.translate(_IBAN_SEPARATORS).upper()
    bban = _BBAN_PATTERNS.get(compact[:2])
    if bban is None or not bban.fullmatch(compact[4:]):
        return False
    check_digits = compact[2:4]
    if not check_digits.isdigit() or not 2 <= int(check_digits) <= 98:
        return False
    digits = "".join(
        char if char.isdigit() else str(ord(char) - ord("A") + 10)
        for char in compact[4:] + compact[:4]
    )
    return int(digits) % 97 == 1


def valid_foreign_value(kind: EntityType, value: str) -> bool:
    """Check a full value without altering the source text or its offsets."""
    if kind == EntityType.USABA:
        return aba_number(value) is not None
    if kind == EntityType.UKSORT:
        return sort_code(value) is not None
    if kind in (EntityType.USACCOUNT, EntityType.UKACCOUNT):
        return _valid_account(value, kind)
    if kind == EntityType.USEIN:
        return re.fullmatch(r"[0-9]{2}-?[0-9]{7}", value) is not None and bool(
            value.replace("-", "").strip("0")
        )
    if kind == EntityType.IBAN:
        return _valid_iban(value)
    if kind == EntityType.SWIFTBIC:
        return (
            re.fullmatch(
                r"[A-Za-z0-9]{4}[A-Za-z]{2}[A-Za-z0-9]{2}(?:[A-Za-z0-9]{3})?", value
            )
            is not None
            and value[4:6].upper() in _SWIFT_COUNTRY_CODES
        )
    return False
