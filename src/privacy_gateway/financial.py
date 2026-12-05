"""Russian financial field grammar and source-bound residual checks (ADR-488)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from privacy_gateway.models import EntityType, TokenRecord

FINANCIAL_TYPES = frozenset(
    {
        EntityType.RUINN,
        EntityType.RUKPP,
        EntityType.RUBIK,
        EntityType.RUACCOUNT,
        EntityType.RUCORR,
    }
)
_RESERVED_TOKEN = re.compile(
    r"\[(?:"
    + "|".join(sorted(kind.value for kind in FINANCIAL_TYPES))
    + r")_[1-9][0-9]*\]"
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
    "бик (свифт)",
    "bic/swift",
    "swift",
    "iban",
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
    r"^[ \t|]*(?:#{1,6}[ \t]+)?(?:bank(?: details)?|payment(?: details)?|"
    r"(?:payer|payee|beneficiary) bank|buyer|seller|payer|"
    r"payee|beneficiary|supplier|customer|банк(?: плательщика| получателя)?|"
    r"платёжные реквизиты|платежные реквизиты|реквизиты|покупатель|"
    r"продавец|плательщик|получатель|поставщик|заказчик)(?:\s*[:=]|\s*$)",
    re.IGNORECASE,
)
_COLUMN = re.compile(r"[;|\t]")
_QUOTED = re.compile(r'\"[^"\r\n]*\"|«[^»\r\n]*»|“[^”\r\n]*”')
_PREFIX = re.compile(r"(?:[ \u00a0]*(?:№|#))?[ \u00a0]*")
_TRAILING = " \u00a0,."
_WRAPPERS = {"(": ")", '"': '"', "'": "'", "«": "»", "“": "”"}
_ACCOUNT = re.compile(r"[0-9]+(?:(?:[ \u00a0][0-9]+)+|(?:-[0-9]+)+)?")
_KPP_FORMAT = re.compile(r"[0-9]{4}[A-Z0-9]{2}[0-9]{3}")


@dataclass(frozen=True)
class Field:
    """One labelled field, represented only by trusted grammar and positions."""

    label: str
    block: int
    line: int
    ordinal: int
    start: int
    end: int

    @property
    def identity(self) -> tuple[int, int, str]:
        return self.line, self.ordinal, self.label


@dataclass(frozen=True)
class FinancialField:
    """A classified field and the positions of its validatable values."""

    field: Field
    types: tuple[EntityType, ...]
    spans: tuple[tuple[int, int], ...]
    valid: bool


def _fields(text: str) -> Iterator[Field]:
    offset = 0
    block = 0
    for line_number, raw in enumerate(text.splitlines(keepends=True)):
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
        ordinal = 0
        for index, match in enumerate(matches):
            # A label starts a line/column or follows a previously labelled field.
            if ordinal == 0 and _COLUMN.split(line[: match.start()])[-1].strip():
                continue
            end = matches[index + 1].start() if index + 1 < len(matches) else len(line)
            boundary = _COLUMN.search(line, match.end(), end)
            if boundary:
                end = boundary.start()
            mark = _PREFIX.match(line, match.end(), end)
            assert mark is not None
            start = mark.end()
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
                line_number,
                ordinal,
                offset + start,
                offset + end,
            )
            ordinal += 1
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
    return "ru" if label in _COUNTRY_RU else label


def _paired_spans(field: Field, value: str) -> tuple[tuple[int, int], ...]:
    pair = re.fullmatch(r"([^/]+?)[ \u00a0]*/[ \u00a0]*([^/]+)", value)
    if pair:
        return tuple(
            (field.start + pair.start(group), field.start + pair.end(group))
            for group in (1, 2)
        )
    return ()


def _classify(
    text: str, field: Field, tax: set[str], bank: set[str], biks: set[str]
) -> FinancialField | None:
    label = field.label
    value = text[field.start : field.end]
    span = ((field.start, field.end),)
    tax_conflict = bool(tax - {"ru"})
    bank_conflict = bool(bank - {"ru"})
    if label in _PAIR:
        spans = _paired_spans(field, value)
        valid = bool(spans) and all(
            (
                _valid_inn(text[slice(*spans[0])], (10,)),
                _valid_kpp(text[slice(*spans[1])]),
            )
        )
        return FinancialField(
            field,
            (EntityType.RUINN, EntityType.RUKPP),
            spans,
            valid and not tax_conflict,
        )
    if label in _INN or (label == "tax id" and "ru" in tax):
        lengths = (12,) if label == "инн физлица" else (10, 12)
        return FinancialField(
            field,
            (EntityType.RUINN,),
            span,
            not tax_conflict and _valid_inn(value, lengths),
        )
    if label in _KPP:
        return FinancialField(
            field, (EntityType.RUKPP,), span, not tax_conflict and _valid_kpp(value)
        )
    if label in _BIK or (label == "bic" and "ru" in bank and value[:1].isdigit()):
        return FinancialField(
            field, (EntityType.RUBIK,), span, not bank_conflict and _valid_bik(value)
        )
    if label == "account number" and "ru" in bank:
        return FinancialField(field, (), (), False)
    settlement = label in _SETTLEMENT or (
        label == "settlement account" and "ru" in bank
    )
    correspondent = label in _CORRESPONDENT or (
        label == "correspondent account" and "ru" in bank
    )
    if settlement or correspondent:
        kind = EntityType.RUCORR if correspondent else EntityType.RUACCOUNT
        return FinancialField(
            field,
            (kind,),
            span,
            not bank_conflict and _valid_account(value, correspondent, biks),
        )
    return None


def inspect_fields(text: str) -> Iterator[FinancialField]:
    """Independently interpret labelled source fields, including invalid ones."""
    groups: dict[int, list[Field]] = {}
    for field in _fields(text):
        groups.setdefault(field.block, []).append(field)
    for fields in groups.values():
        tax = set()
        bank = set()
        biks = set()
        for field in fields:
            value = text[field.start : field.end]
            if field.label in _TAX_CUE:
                tax.add(_country(value))
            elif field.label in _BANK_CUE:
                bank.add(_country(value))
            elif field.label in _BIK and _valid_bik(value):
                biks.add(value)
        if biks:
            bank.add("ru")
        if "ru" in bank:
            biks.update(
                text[field.start : field.end]
                for field in fields
                if field.label == "bic" and _valid_bik(text[field.start : field.end])
            )
        for field in fields:
            result = _classify(text, field, tax, bank, biks)
            if result is not None:
                yield result


@dataclass(frozen=True)
class FinancialValidation:
    """Original field identities and source positions, with no plaintext values."""

    fields: tuple[FinancialField, ...]
    has_reserved_token: bool

    @classmethod
    def inspect(cls, text: str) -> FinancialValidation:
        """Capture original scope before other detectors replace cues or labels."""
        return cls(
            tuple(inspect_fields(text)), _RESERVED_TOKEN.search(text) is not None
        )

    def accepts(self, text: str, records: list[TokenRecord]) -> bool:
        """Require the actual output field to contain its assigned token(s)."""
        if self.has_reserved_token or any(not item.valid for item in self.fields):
            return False
        if not self.fields:
            return True
        output = {field.identity: field for field in _fields(text)}
        tokens = {
            (record.entity_type, record.source_span): record.token
            for record in records
            if record.entity_type in FINANCIAL_TYPES
        }
        for item in self.fields:
            field = output.get(item.field.identity)
            if field is None or field.block != item.field.block:
                return False
            value = text[field.start : field.end]
            spans = (
                _paired_spans(field, value)
                if len(item.types) == 2
                else ((field.start, field.end),)
            )
            if len(spans) != len(item.types):
                return False
            for kind, original, protected in zip(
                item.types, item.spans, spans, strict=True
            ):
                if tokens.get((kind, original)) != text[slice(*protected)]:
                    return False
        return True
