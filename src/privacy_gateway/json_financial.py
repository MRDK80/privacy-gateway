"""Financial detection and independent residual checks for one JSON object."""

from __future__ import annotations

from dataclasses import dataclass, field

from privacy_gateway.financial import inspect_members
from privacy_gateway.financial_validation import JsonFinancialValidation
from privacy_gateway.json_document import DocumentError, JsonValue
from privacy_gateway.models import (
    DetectedEntity,
    DetectionConfidence,
    TokenRecord,
    _safe_fingerprint,
)


def _string_members(members: dict[str, JsonValue]) -> dict[str, str | None]:
    return {
        name: value if isinstance(value, str) else None
        for name, value in members.items()
    }


@dataclass(frozen=True)
class FinancialObject:
    """Financial candidates and independent requirements for sibling members."""

    entities: dict[str, list[DetectedEntity]] = field(repr=False)
    _validation: JsonFinancialValidation = field(repr=False)

    def accepts(
        self,
        protected: dict[str, JsonValue],
        records_by_key: dict[str, list[TokenRecord]],
    ) -> bool:
        return self._validation.accepts(_string_members(protected), records_by_key)


def inspect_object(members: dict[str, JsonValue]) -> FinancialObject:
    """Classify financial member values without using JSON or text delimiters."""
    source = _string_members(members)
    guard = JsonFinancialValidation.inspect(source)
    if guard.rejects_input:
        raise DocumentError("Financial field could not be protected in JSON.")
    entities = {}
    for name, result in inspect_members(source):
        value = source[name]
        if not result.valid or value is None:
            raise DocumentError("Financial field could not be protected in JSON.")
        entities[name] = [
            DetectedEntity(
                kind,
                start,
                end,
                DetectionConfidence.HIGH,
                "regex",
                _safe_fingerprint(value[start:end]),
            )
            for kind, (start, end) in zip(result.types, result.spans, strict=True)
        ]
    return FinancialObject(entities, guard)
