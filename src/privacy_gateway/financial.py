"""Financial field detection and Russian format rules (ADR-488)."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from privacy_gateway.international_financial import (
    aba_number,
    sort_code,
    valid_foreign_value,
)
from privacy_gateway.models import EntityType

FINANCIAL_TYPES = frozenset(
    {
        EntityType.RUINN,
        EntityType.RUKPP,
        EntityType.RUBIK,
        EntityType.RUACCOUNT,
        EntityType.RUCORR,
        EntityType.USEIN,
        EntityType.USABA,
        EntityType.USACCOUNT,
        EntityType.UKSORT,
        EntityType.UKACCOUNT,
        EntityType.IBAN,
        EntityType.SWIFTBIC,
    }
)
_INN = {"инн", "инн физлица", "inn", "russian tax id"}
_KPP = {"кпп", "kpp"}
_BIK = {"бик", "russian bik"}
_SETTLEMENT = {"р/с", "расчётный счёт", "расчетный счет", "russian settlement account"}
_CORRESPONDENT = {
    "к/с",
    "корреспондентский счёт",
    "корреспондентский счет",
    "russian correspondent account",
}
_PAIR = {"инн/кпп", "inn/kpp"}
_TAX_CUE = {"tax jurisdiction", "налоговая юрисдикция"}
_BANK_CUE = {"bank country", "страна банка"}
_COUNTRY_RU = {"ru", "russia", "russian federation", "рф", "россия"}
_COUNTRY_US = {"us", "u.s", "usa", "united states", "united states of america", "сша"}
_COUNTRY_GB = {"gb", "uk", "u.k", "united kingdom", "great britain", "великобритания"}
_EIN = {"ein", "employer identification number"}
_ABA = {"aba routing number", "aba rtn", "ach routing number"}
_SORT = {"sort code", "uk sort code"}
_SWIFT = {"swift", "bic/swift", "бик (свифт)"}
_OTHER_LABELS = {
    "tax id",
    "account number",
    "bic",
    "settlement account",
    "correspondent account",
    "номер заказа",
    "order no.",
    "order no",
    "order number",
    "invoice number",
    "iban",
    "us bank account number",
    "uk bank account number",
    "routing number",
}
_LABELS = sorted(
    _INN
    | _KPP
    | _BIK
    | _SETTLEMENT
    | _CORRESPONDENT
    | _PAIR
    | _TAX_CUE
    | _BANK_CUE
    | _EIN
    | _ABA
    | _SORT
    | _SWIFT
    | _OTHER_LABELS,
    key=lambda label: (-len(label), label),
)
_FIELD = re.compile(
    r"(?<![\w/])(?P<label>"
    + "|".join(map(re.escape, _LABELS))
    + r")[ \u00a0]*(?:№[ \u00a0]*)?(?:[:=]|\t|\|)",
    re.IGNORECASE,
)
_HEADER = re.compile(
    r"^[ \t|]*(?:(?:#{1,6}|[-*•])[ \t]+)?"
    r"(?:bank(?: details)?|payment(?: details)?|"
    r"(?:payer|payee|beneficiary) bank|buyer|seller|payer|"
    r"payee|beneficiary|supplier|customer|банк(?: плательщика| получателя)?|"
    r"банковские реквизиты|плат[её]жные реквизиты|реквизиты|покупатель|"
    r"продавец|плательщик|получатель|поставщик|заказчик)(?:\s*[:=]|\s*$)",
    re.IGNORECASE,
)
_COLUMN = re.compile(r"[;|\t]")
_QUOTED = re.compile(r'\"[^"\r\n]*\"|«[^»\r\n]*»|“[^”\r\n]*”')
_PREFIX = re.compile(r"(?:[ \t\u00a0]*(?:№|#))?[ \t\u00a0]*")
_TRAILING = " \u00a0,."
_WRAPPERS = {"(": ")", '"': '"', "'": "'", "«": "»", "“": "”"}
_ACCOUNT = re.compile(r"[0-9]+(?:(?:[ \u00a0][0-9]+)+|(?:-[0-9]+)+)?")
_KPP_FORMAT = re.compile(r"[0-9]{4}[A-Z0-9]{2}[0-9]{3}")


@dataclass(frozen=True)
class Field:
    """One labelled field, represented only by trusted grammar and positions."""

    label: str
    block: int
    start: int
    end: int


@dataclass(frozen=True)
class FinancialField:
    """A classified field and the positions of its validatable values."""

    types: tuple[EntityType, ...]
    spans: tuple[tuple[int, int], ...]
    valid: bool


def _fields(text: str) -> Iterator[Field]:
    offset = 0
    block = 0
    for raw in text.splitlines(keepends=True):
        line = raw.rstrip("\r\n")
        if not line.strip() or _HEADER.match(line):
            block += 1
        quotes = iter(_QUOTED.finditer(line))
        quoted = next(quotes, None)
        matches = []
        for match in _FIELD.finditer(line):
            while quoted is not None and quoted.end() <= match.start():
                quoted = next(quotes, None)
            if quoted is None or match.start() < quoted.start():
                matches.append(match)
        has_field = False
        for index, match in enumerate(matches):
            # A label starts a line/column or follows a previously labelled field.
            if not has_field and _COLUMN.split(line[: match.start()])[-1].strip():
                continue
            end = matches[index + 1].start() if index + 1 < len(matches) else len(line)
            mark = _PREFIX.match(line, match.end(), end)
            assert mark is not None
            start = mark.end()
            boundary = _COLUMN.search(line, start, end)
            if boundary:
                end = boundary.start()
            end = start + len(line[start:end].rstrip(_TRAILING))
            if start < end and line[start] in _WRAPPERS:
                if line[end - 1] == _WRAPPERS[line[start]] and end - start > 1:
                    start += 1
                    end -= 1
                    while start < end and line[start] in " \u00a0":
                        start += 1
                    while start < end and line[end - 1] in " \u00a0":
                        end -= 1
            yield Field(
                match["label"].lower(),
                block,
                offset + start,
                offset + end,
            )
            has_field = True
        offset += len(raw)


def _digit_check(value: str, weights: tuple[int, ...]) -> int:
    return sum(int(digit) * weight for digit, weight in zip(value, weights)) % 11 % 10


def _valid_inn(value: str, lengths: tuple[int, ...]) -> bool:
    if len(value) not in lengths or not re.fullmatch(r"[0-9]+", value):
        return False
    if not value.strip("0"):
        return False
    if len(value) == 10:
        return _digit_check(value, (2, 4, 10, 3, 5, 9, 4, 6, 8)) == int(value[-1])
    return _digit_check(value, (7, 2, 4, 10, 3, 5, 9, 4, 6, 8)) == int(
        value[-2]
    ) and _digit_check(value, (3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8)) == int(value[-1])


def _valid_kpp(value: str) -> bool:
    return _KPP_FORMAT.fullmatch(value) is not None and value[4:6] != "00"


def _valid_bik(value: str) -> bool:
    return re.fullmatch(r"[012][0-9]{8}", value) is not None and bool(
        value[1:].strip("0")
    )


def _valid_account(value: str, correspondent: bool, biks: set[str]) -> bool:
    if not _ACCOUNT.fullmatch(value) or len(biks) > 1:
        return False
    digits = value.translate(str.maketrans("", "", " -\u00a0"))
    if len(digits) != 20 or not digits.strip("0"):
        return False
    if not biks:
        return True
    bik = next(iter(biks))
    prefix = "0" + bik[4:6] if correspondent else bik[-3:]
    weights = (7, 1, 3)
    return sum(int(d) * weights[i % 3] for i, d in enumerate(prefix + digits)) % 10 == 0


def _country(value: str) -> str:
    label = value.strip().casefold()
    for code, aliases in (
        ("ru", _COUNTRY_RU),
        ("us", _COUNTRY_US),
        ("gb", _COUNTRY_GB),
    ):
        if label in aliases:
            return code
    return label


def _foreign_type(label: str, value: str, bank: set[str]) -> EntityType | None:
    if label in _EIN:
        return EntityType.USEIN
    if label == "iban":
        return EntityType.IBAN
    if label in _SWIFT or (label == "bic" and not value.isdigit()):
        return EntityType.SWIFTBIC
    if label in _ABA or (label == "routing number" and "us" in bank):
        return EntityType.USABA
    if label in _SORT:
        return EntityType.UKSORT
    if label == "us bank account number" or (
        label == "account number" and "us" in bank
    ):
        return EntityType.USACCOUNT
    if label == "uk bank account number" or (
        label == "account number" and "gb" in bank
    ):
        return EntityType.UKACCOUNT
    return None


def _foreign_context_ok(
    kind: EntityType, tax: set[str], bank: set[str], ambiguous: set[str], label: str
) -> bool:
    if kind == EntityType.USEIN:
        return not tax - {"us"}
    if kind in (EntityType.IBAN, EntityType.SWIFTBIC):
        return True
    country = "gb" if kind in (EntityType.UKSORT, EntityType.UKACCOUNT) else "us"
    return not (
        bank - {country} or (label == "account number" and country in ambiguous)
    )


def _paired_spans(field: Field, value: str) -> tuple[tuple[int, int], ...]:
    pair = re.fullmatch(r"([^/]+?)[ \u00a0]*/[ \u00a0]*([^/]+)", value)
    if pair:
        return tuple(
            (field.start + pair.start(group), field.start + pair.end(group))
            for group in (1, 2)
        )
    return ()


def _classify(
    value: str,
    field: Field,
    tax: set[str],
    bank: set[str],
    biks: set[str],
    ambiguous: set[str],
) -> FinancialField | None:
    label = field.label
    span = ((field.start, field.end),)
    tax_conflict = bool(tax - {"ru"})
    bank_conflict = bool(bank - {"ru"})
    if label in _PAIR:
        spans = _paired_spans(field, value)
        valid = bool(spans) and all(
            (
                _valid_inn(
                    value[spans[0][0] - field.start : spans[0][1] - field.start],
                    (10,),
                ),
                _valid_kpp(
                    value[spans[1][0] - field.start : spans[1][1] - field.start]
                ),
            )
        )
        return FinancialField(
            (EntityType.RUINN, EntityType.RUKPP),
            spans,
            valid and not tax_conflict,
        )
    if label in _INN or (label == "tax id" and "ru" in tax):
        lengths = (12,) if label == "инн физлица" else (10, 12)
        return FinancialField(
            (EntityType.RUINN,),
            span,
            not tax_conflict and _valid_inn(value, lengths),
        )
    if label in _KPP:
        return FinancialField(
            (EntityType.RUKPP,), span, not tax_conflict and _valid_kpp(value)
        )
    if label in _BIK or (label == "bic" and "ru" in bank and value.isdigit()):
        return FinancialField(
            (EntityType.RUBIK,), span, not bank_conflict and _valid_bik(value)
        )
    if label == "account number" and "ru" in bank:
        return FinancialField((), (), False)
    foreign = _foreign_type(label, value, bank)
    if foreign is not None:
        return FinancialField(
            (foreign,),
            span,
            _foreign_context_ok(foreign, tax, bank, ambiguous, label)
            and valid_foreign_value(foreign, value),
        )
    settlement = label in _SETTLEMENT or (
        label == "settlement account" and "ru" in bank
    )
    correspondent = label in _CORRESPONDENT or (
        label == "correspondent account" and "ru" in bank
    )
    if settlement or correspondent:
        kind = EntityType.RUCORR if correspondent else EntityType.RUACCOUNT
        return FinancialField(
            (kind,),
            span,
            not bank_conflict and _valid_account(value, correspondent, biks),
        )
    return None


def _classify_group(
    fields: Sequence[tuple[Field, str]],
) -> Iterator[tuple[int, FinancialField]]:
    tax: set[str] = set()
    bank: set[str] = set()
    biks: set[str] = set()
    routing_numbers: set[str] = set()
    sort_codes: set[str] = set()
    for field, value in fields:
        if field.label in _TAX_CUE:
            tax.add(_country(value))
        elif field.label in _BANK_CUE:
            bank.add(_country(value))
        elif field.label in _BIK and _valid_bik(value):
            biks.add(value)
        elif field.label in _ABA:
            if (routing := aba_number(value)) is not None:
                routing_numbers.add(routing)
        elif field.label in _SORT:
            if (sorting := sort_code(value)) is not None:
                sort_codes.add(sorting)
    foreign_cues = {"us": routing_numbers, "gb": sort_codes}
    ambiguous = {
        country
        for country, values in foreign_cues.items()
        if len(values) > 1 and country not in bank
    }
    bank.update(country for country, values in foreign_cues.items() if values)
    if biks:
        bank.add("ru")
    if "ru" in bank:
        biks.update(
            value
            for field, value in fields
            if field.label == "bic" and _valid_bik(value)
        )
    for position, (field, value) in enumerate(fields):
        result = _classify(value, field, tax, bank, biks, ambiguous)
        if result is not None:
            yield position, result


def inspect_fields(text: str) -> Iterator[FinancialField]:
    """Independently interpret labelled source fields, including invalid ones."""
    groups: dict[int, list[tuple[Field, str]]] = {}
    for field in _fields(text):
        value = text[field.start : field.end]
        groups.setdefault(field.block, []).append((field, value))
    for fields in groups.values():
        for _, result in _classify_group(fields):
            yield result


def _member_field(label: str, value: str) -> Field:
    prefix = _PREFIX.match(value)
    assert prefix is not None
    start = prefix.end()
    end = max(start, len(value.rstrip(_TRAILING + "\t")))
    if (
        end - start >= 2
        and value[start] in _WRAPPERS
        and value[end - 1] == _WRAPPERS[value[start]]
    ):
        inner = value[start + 1 : end - 1]
        start += 1 + len(inner) - len(inner.lstrip(" \t\u00a0"))
        end -= 1 + len(inner) - len(inner.rstrip(" \t\u00a0"))
    return Field(label, 0, start, max(start, end))


def inspect_members(
    members: dict[str, str | None],
) -> Iterator[tuple[str, FinancialField]]:
    """Apply detector field rules to decoded sibling names and complete values."""
    names: list[str] = []
    fields: list[tuple[Field, str]] = []
    for name, value in members.items():
        label = name.strip(" \t\u00a0").removesuffix("№").rstrip(" \t\u00a0").casefold()
        if label not in _LABELS:
            continue
        scalar = value if value is not None else ""
        field = _member_field(label, scalar)
        fields.append((field, scalar[field.start : field.end]))
        names.append(name)
    for position, result in _classify_group(fields):
        yield names[position], result
