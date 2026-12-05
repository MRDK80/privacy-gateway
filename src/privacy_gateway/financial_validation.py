"""Independent, conservative source and residual field checks for ADR-488."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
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


def _span_parts(value: str, field: _Field, count: int) -> tuple[tuple[int, int], ...]:
    if count == 1:
        return ((field.start, field.end),)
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


def _group_requirements(
    fields: Sequence[tuple[_Field, str]], *, structured: bool = False
) -> Iterator[_RequiredField]:
    tax: set[str] = set()
    bank: set[str] = set()
    aba: set[str] = set()
    sorts: set[str] = set()
    has_russian_bik = False
    for member, value in fields:
        if member.label in _TAX_COUNTRY:
            tax.add(_country(value))
        elif member.label in _BANK_COUNTRY:
            bank.add(_country(value))
        elif (
            member.label in _BANK_LABELS
            and _BANK_LABELS[member.label] == EntityType.RUBIK
        ):
            if re.fullmatch(r"[012][0-9]{8}", value) and value[1:].strip("0"):
                has_russian_bik = True
        elif member.label in _ABA_LABELS and _us_bank_cue(value):
            aba.add(value)
        elif member.label in _SORT_LABELS:
            if (compact_sort := _uk_bank_cue(value)) is not None:
                sorts.add(compact_sort)
    ambiguous: set[str] = set()
    for country, values in (("us", aba), ("gb", sorts)):
        if len(values) > 1 and country not in bank:
            ambiguous.add(country)
        if values:
            bank.add(country)
    if has_russian_bik:
        bank.add("ru")
    for member, value in fields:
        types = _required_type(member.label, value, tax, bank, ambiguous)
        if types is None:
            # JSON has exact member labels. An explicit but unsupported sibling
            # context cannot authorize export of a recognized generic field.
            if structured and (
                (member.label == "tax id" and tax)
                or (
                    member.label in _CONTEXTUAL_BANK.keys()
                    | {"account number", "routing number"}
                    and bank
                )
            ):
                yield _RequiredField(member.key, ())
            continue
        spans = _span_parts(value, member, len(types)) if types else ()
        parts = (
            tuple(zip(types, spans, strict=True))
            if len(types) == len(spans)
            else ()
        )
        yield _RequiredField(member.key, parts)


def _requirements(text: str) -> Iterator[_RequiredField]:
    for _, group in groupby(_scan(text), key=lambda member: member.block):
        fields = [(member, text[member.start : member.end]) for member in group]
        yield from _group_requirements(fields)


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
            spans = _span_parts(text[field.start : field.end], field, len(item.parts))
            if len(spans) != len(item.parts):
                return False
            for part, (start, end) in zip(item.parts, spans, strict=True):
                if tokens.get(part) != text[start:end]:
                    return False
        return True



def _member_bounds(value: str) -> tuple[int, int]:
    body = value.lstrip(_HORIZONTAL)
    if body.startswith(("№", "#")):
        body = body[1:].lstrip(_HORIZONTAL)
    start = len(value) - len(body)
    body = body.rstrip(_HORIZONTAL + ",.")
    end = start + len(body)
    if len(body) >= 2 and body[0] + body[-1] in _VALUE_WRAPPERS:
        inner = body[1:-1]
        start += 1 + len(inner) - len(inner.lstrip(_HORIZONTAL))
        end -= 1 + len(inner) - len(inner.rstrip(_HORIZONTAL))
    return start, max(start, end)


@dataclass(frozen=True)
class JsonFinancialValidation:
    """Independent source requirements for one JSON object."""

    fields: dict[str, _RequiredField] = field(repr=False)
    rejects_input: bool

    @classmethod
    def inspect(cls, members: dict[str, str | None]) -> JsonFinancialValidation:
        """Establish requirements from original object members and sibling cues."""
        names: list[str] = []
        fields: list[tuple[_Field, str]] = []
        rejects_input = False
        for name, value in members.items():
            label = name.strip(_HORIZONTAL).removesuffix("№").rstrip(_HORIZONTAL)
            label = label.casefold()
            if label not in _LABEL_WORDS:
                continue
            scalar = value if value is not None else ""
            start, end = _member_bounds(scalar)
            source = scalar[start:end]
            if label in _TAX_COUNTRY | _BANK_COUNTRY and not source:
                rejects_input = True
            member = _Field(0, 0, len(names), label, start, end)
            fields.append((member, source))
            names.append(name)

        required = {
            names[item.key[2]]: item
            for item in _group_requirements(fields, structured=True)
        }
        rejects_input |= any(
            not item.parts or members[name] is None
            for name, item in required.items()
        )
        return cls(required, rejects_input)

    def accepts(
        self,
        members: dict[str, str | None],
        records_by_key: dict[str, list[TokenRecord]],
    ) -> bool:
        """Require source-bound financial tokens in their actual output members."""
        if self.rejects_input:
            return False
        for name, item in self.fields.items():
            value = members.get(name)
            if value is None:
                return False
            records = [
                record for record in records_by_key.get(name, [])
                if record.entity_type in FINANCIAL_TYPES
            ]
            tokens = {
                (record.entity_type, record.source_span): record.token
                for record in records
            }
            if len(records) != len(tokens) or tokens.keys() != set(item.parts):
                return False
            start, end = _member_bounds(value)
            member = _Field(0, 0, 0, "", start, end)
            spans = _span_parts(value[start:end], member, len(item.parts))
            if len(spans) != len(item.parts):
                return False
            for part, (left, right) in zip(item.parts, spans, strict=True):
                kind, _ = part
                token = tokens[part]
                if (
                    value[left:right] != token
                    or not _RESERVED_TOKEN.fullmatch(token)
                    or not token.startswith(f"[{kind.value}_")
                ):
                    return False
        return True
