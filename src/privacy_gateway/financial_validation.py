"""Independent, conservative source and residual field checks for ADR-488."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import groupby

from privacy_gateway.financial import FINANCIAL_TYPES
from privacy_gateway.models import EntityType, TokenRecord

# The residual guard deliberately owns its labels, boundaries and block grammar.
# A detection lexer or classification miss must still leave a required field here.
_TAX_LABELS = {
    "инн": (EntityType.RUINN,),
    "инн физлица": (EntityType.RUINN,),
    "inn": (EntityType.RUINN,),
    "russian tax id": (EntityType.RUINN,),
    "кпп": (EntityType.RUKPP,),
    "kpp": (EntityType.RUKPP,),
    "инн/кпп": (EntityType.RUINN, EntityType.RUKPP),
    "inn/kpp": (EntityType.RUINN, EntityType.RUKPP),
}
_BANK_LABELS = {
    "бик": EntityType.RUBIK,
    "russian bik": EntityType.RUBIK,
    "р/с": EntityType.RUACCOUNT,
    "расчетный счет": EntityType.RUACCOUNT,
    "расчётный счёт": EntityType.RUACCOUNT,
    "russian settlement account": EntityType.RUACCOUNT,
    "к/с": EntityType.RUCORR,
    "корреспондентский счет": EntityType.RUCORR,
    "корреспондентский счёт": EntityType.RUCORR,
    "russian correspondent account": EntityType.RUCORR,
}
_CONTEXTUAL_BANK = {
    "bic": EntityType.RUBIK,
    "settlement account": EntityType.RUACCOUNT,
    "correspondent account": EntityType.RUCORR,
}
_TAX_COUNTRY = {"tax jurisdiction", "налоговая юрисдикция"}
_BANK_COUNTRY = {"bank country", "страна банка"}
_JURISDICTION = {
    alias: short
    for short, aliases in (
        ("ru", ("ru", "russia", "russian federation", "рф", "россия")),
        (
            "us",
            ("us", "u.s", "usa", "united states", "united states of america", "сша"),
        ),
        (
            "gb",
            ("gb", "uk", "u.k", "united kingdom", "great britain", "великобритания"),
        ),
    )
    for alias in aliases
}
_EIN_LABELS = {"ein", "employer identification number"}
_ABA_LABELS = {"aba routing number", "aba rtn", "ach routing number"}
_SORT_LABELS = {"sort code", "uk sort code"}
_INTERNATIONAL_LABELS = {
    "iban": EntityType.IBAN,
    "бик (свифт)": EntityType.SWIFTBIC,
    "bic/swift": EntityType.SWIFTBIC,
    "swift": EntityType.SWIFTBIC,
}
_FOREIGN_BANK_LABELS = {
    "us bank account number": (EntityType.USACCOUNT, "us"),
    "uk bank account number": (EntityType.UKACCOUNT, "gb"),
    **dict.fromkeys(_ABA_LABELS, (EntityType.USABA, "us")),
    **dict.fromkeys(_SORT_LABELS, (EntityType.UKSORT, "gb")),
}
_NON_FINANCIAL_BOUNDARIES = {
    "order no.",
    "order no",
    "order number",
    "номер заказа",
    "invoice number",
}
_LABEL_WORDS = (
    _TAX_LABELS.keys()
    | _BANK_LABELS.keys()
    | _CONTEXTUAL_BANK.keys()
    | _TAX_COUNTRY
    | _BANK_COUNTRY
    | _EIN_LABELS
    | _FOREIGN_BANK_LABELS.keys()
    | _INTERNATIONAL_LABELS.keys()
    | _NON_FINANCIAL_BOUNDARIES
    | {"tax id", "account number", "routing number"}
)
_MARKERS = re.compile(
    r'"[^"\r\n]*"|«[^»\r\n]*»|“[^”\r\n]*”|'
    r"(?<![\w/])(?P<label>"
    + "|".join(
        re.escape(label) for label in sorted(_LABEL_WORDS, key=len, reverse=True)
    )
    + r")[ \u00a0]*(?:№[ \u00a0]*)?[:=|\t]",
    re.IGNORECASE,
)
_NEW_BLOCK = re.compile(
    r"(?:(?:payer|payee|beneficiary) bank|"
    r"bank(?: details)?|payment(?: details)?|buyer|seller|payer|payee|beneficiary|"
    r"supplier|customer|банк(?: плательщика| получателя)?|банковские реквизиты|"
    r"плат[её]жные реквизиты|реквизиты|покупатель|продавец|плательщик|"
    r"получатель|поставщик|заказчик)\s*(?:[:=]|$)",
    re.IGNORECASE,
)
_VALUE_END = re.compile(r"[;|\t]")
_HORIZONTAL = " \t\u00a0"
_VALUE_WRAPPERS = ('""', "''", "«»", "“”", "()")
_RESERVED_TOKEN = re.compile(
    r"\[(?:"
    + "|".join(sorted(kind.value for kind in FINANCIAL_TYPES))
    + r")_[1-9][0-9]*\]"
)


@dataclass(frozen=True)
class _Field:
    block: int
    line: int
    ordinal: int
    label: str
    start: int
    end: int

    @property
    def key(self) -> tuple[int, int, int, str]:
        return self.block, self.line, self.ordinal, self.label


def _scan(text: str) -> Iterator[_Field]:
    offset = 0
    block = 0
    for line_number, raw in enumerate(text.splitlines(keepends=True)):
        line = raw.rstrip("\r\n")
        if not line.strip() or _NEW_BLOCK.match(line.lstrip(" #|\t-*•")):
            block += 1
        labels = [match for match in _MARKERS.finditer(line) if match["label"]]
        for ordinal, match in enumerate(labels):
            stop = (
                labels[ordinal + 1].start() if ordinal + 1 < len(labels) else len(line)
            )
            fragment = line[match.end() : stop]
            body = fragment.lstrip(_HORIZONTAL)
            if body.startswith(("№", "#")):
                body = body[1:].lstrip(_HORIZONTAL)
            start = stop - len(body)
            body = _VALUE_END.split(body, maxsplit=1)[0].rstrip(_HORIZONTAL + ",.")
            end = start + len(body)
            if len(body) >= 2 and body[0] + body[-1] in _VALUE_WRAPPERS:
                inner = body[1:-1]
                start += 1 + len(inner) - len(inner.lstrip(_HORIZONTAL))
                end -= 1 + len(inner) - len(inner.rstrip(_HORIZONTAL))
                end = max(start, end)
            yield _Field(
                block,
                line_number,
                ordinal,
                match["label"].lower(),
                offset + start,
                offset + end,
            )
        offset += len(raw)


def _country(value: str) -> str:
    country = value.casefold()
    return _JURISDICTION.get(country, country)


def _us_bank_cue(value: str) -> bool:
    if len(value) != 9 or not value.isascii() or not value.isdecimal():
        return False
    digits = [int(digit) for digit in value]
    return (
        any(digits)
        and (3 * sum(digits[0::3]) + 7 * sum(digits[1::3]) + sum(digits[2::3])) % 10
        == 0
    )


def _uk_bank_cue(value: str) -> str | None:
    if value.isascii() and value.isdecimal() and len(value) == 6:
        return value if value != "000000" else None
    separator = "-" if "-" in value else " "
    pairs = value.replace("\u00a0", " ").split(separator)
    if len(pairs) == 3 and all(re.fullmatch(r"[0-9]{2}", pair) for pair in pairs):
        digits = "".join(pairs)
        return digits if digits != "000000" else None
    return None


def _span_parts(text: str, field: _Field, count: int) -> tuple[tuple[int, int], ...]:
    if count == 1:
        return ((field.start, field.end),)
    value = text[field.start : field.end]
    if value.count("/") != 1:
        return ()
    left, right = value.split("/")
    return (
        (field.start, field.start + len(left.rstrip(_HORIZONTAL))),
        (field.end - len(right.lstrip(_HORIZONTAL)), field.end),
    )


@dataclass(frozen=True)
class _RequiredField:
    key: tuple[int, int, int, str]
    parts: tuple[tuple[EntityType, tuple[int, int]], ...]


def _required_type(
    label: str, value: str, tax: set[str], bank: set[str], ambiguous: set[str]
) -> tuple[EntityType, ...] | None:
    if label in _TAX_LABELS or (label == "tax id" and "ru" in tax):
        return () if tax - {"ru"} else _TAX_LABELS.get(label, (EntityType.RUINN,))
    if label in _BANK_LABELS:
        return () if bank - {"ru"} else (_BANK_LABELS[label],)
    if label in _EIN_LABELS:
        return () if tax - {"us"} else (EntityType.USEIN,)
    if label in _INTERNATIONAL_LABELS:
        return (_INTERNATIONAL_LABELS[label],)
    if label == "bic" and not value.isdigit():
        return (EntityType.SWIFTBIC,)
    if label in _FOREIGN_BANK_LABELS:
        kind, country = _FOREIGN_BANK_LABELS[label]
        return () if bank - {country} else (kind,)
    if label == "routing number" and "us" in bank:
        return () if bank - {"us"} else (EntityType.USABA,)
    if label == "account number":
        if bank == {"us"} and "us" not in ambiguous:
            return (EntityType.USACCOUNT,)
        if bank == {"gb"} and "gb" not in ambiguous:
            return (EntityType.UKACCOUNT,)
        return () if bank & {"ru", "us", "gb"} else None
    if "ru" in bank:
        if label in _CONTEXTUAL_BANK:
            return () if bank - {"ru"} else (_CONTEXTUAL_BANK[label],)
    return None


def _requirements(text: str) -> Iterator[_RequiredField]:
    for _, group in groupby(_scan(text), key=lambda field: field.block):
        fields = list(group)
        tax = set()
        bank = set()
        aba: set[str] = set()
        sorts: set[str] = set()
        has_russian_bik = False
        for field in fields:
            value = text[field.start : field.end]
            if field.label in _TAX_COUNTRY:
                tax.add(_country(value))
            elif field.label in _BANK_COUNTRY:
                bank.add(_country(value))
            elif (
                field.label in _BANK_LABELS
                and _BANK_LABELS[field.label] == EntityType.RUBIK
            ):
                if re.fullmatch(r"[012][0-9]{8}", value) and value[1:].strip("0"):
                    has_russian_bik = True
            elif field.label in _ABA_LABELS and _us_bank_cue(value):
                aba.add(value)
            elif field.label in _SORT_LABELS:
                if (compact_sort := _uk_bank_cue(value)) is not None:
                    sorts.add(compact_sort)
        ambiguous = set()
        for country, values in (("us", aba), ("gb", sorts)):
            if len(values) > 1 and country not in bank:
                ambiguous.add(country)
            if values:
                bank.add(country)
        if has_russian_bik:
            bank.add("ru")
        for field in fields:
            types = _required_type(
                field.label, text[field.start : field.end], tax, bank, ambiguous
            )
            if types is None:
                continue
            spans = _span_parts(text, field, len(types)) if types else ()
            parts = (
                tuple(zip(types, spans, strict=True))
                if len(types) == len(spans)
                else ()
            )
            yield _RequiredField(field.key, parts)


@dataclass(frozen=True)
class FinancialValidation:
    """Hold only field identities and source spans across tokenization."""

    fields: tuple[_RequiredField, ...]
    has_reserved_token: bool

    @classmethod
    def inspect(cls, text: str) -> FinancialValidation:
        """Independently capture field coverage requirements before replacement."""
        return cls(tuple(_requirements(text)), _RESERVED_TOKEN.search(text) is not None)

    def accepts(self, text: str, records: list[TokenRecord]) -> bool:
        """Check source-bound tokens in their actual output fields."""
        if self.has_reserved_token or any(not item.parts for item in self.fields):
            return False
        tokens = {
            (record.entity_type, record.source_span): record.token
            for record in records
            if record.entity_type in FINANCIAL_TYPES
        }
        expected = {part for item in self.fields for part in item.parts}
        if tokens.keys() != expected:
            return False
        if not expected:
            return True
        output = {field.key: field for field in _scan(text)}
        for item in self.fields:
            field = output.get(item.key)
            if field is None:
                return False
            spans = _span_parts(text, field, len(item.parts))
            if len(spans) != len(item.parts):
                return False
            for part, (start, end) in zip(item.parts, spans, strict=True):
                if tokens.get(part) != text[start:end]:
                    return False
        return True
