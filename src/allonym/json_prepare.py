"""Location-aware protection and independent validation of structured data."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import cast

from allonym import detector, validator
from allonym.detector import DetectorConfig, FinancialOverlap
from allonym.financial import FINANCIAL_TYPES
from allonym.financial_validation import FinancialValidation
from allonym.json_document import (
    DocumentError,
    JsonNumber,
    JsonValue,
)
from allonym.json_financial import FinancialObject, inspect_object
from allonym.models import (
    ConfigurationError,
    DetectedEntity,
    EntityType,
    ProcessingStatus,
    TokenRecord,
)
from allonym.routing import RoutingConfig
from allonym.structured_document import (
    TABLE_FORMATS,
    StructuredFormat,
    parse_structured,
    serialize_structured,
)
from allonym.tokenizer import PerDocumentStrategy, tokenize

_RESERVED = re.compile(r"\[[A-Za-z][A-Za-z0-9_]*_[0-9]+\]")
_BRACKETS = re.compile(r"\[[^\[\]]*\]")
Path = tuple[str | int, ...]


class ProtectionError(Exception):
    """The structured document may not be exported."""

    def __init__(
        self, message: str, status: ProcessingStatus = ProcessingStatus.BLOCKED
    ) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class ProtectedContent:
    text: str = field(repr=False)
    records: list[TokenRecord]
    originals: list[str] = field(repr=False)
    detected_count: int


def _has_value(value: JsonValue) -> bool:
    return value is not None and (not isinstance(value, str) or bool(value.strip()))


def _matches_substitutions(
    source: str, output: str, records: list[TokenRecord]
) -> bool:
    parts: list[str] = []
    cursor = 0
    for record in records:
        if record.source_span is None:
            return False
        start, end = record.source_span
        if not cursor <= start < end <= len(source):
            return False
        parts.extend((source[cursor:start], record.token))
        cursor = end
    parts.append(source[cursor:])
    return "".join(parts) == output


class _Protection:
    def __init__(
        self,
        config: DetectorConfig,
        routing: RoutingConfig,
        document_format: StructuredFormat,
    ) -> None:
        self.config = config
        self.label = document_format.upper()
        self.tabular = document_format in TABLE_FORMATS
        allowed = set(routing.tokenize_types) - set(routing.block_unconditionally)
        self.denied = frozenset(
            kind.value for kind in EntityType if kind not in allowed
        )
        self.strategy = PerDocumentStrategy()
        self.records: list[TokenRecord] = []
        self.originals: list[str] = []
        self.detected_count = 0
        self.fields: dict[Path, list[TokenRecord]] = {}
        self.financial: dict[Path, FinancialObject] = {}

    def detect(
        self, text: str, financial: tuple[DetectedEntity, ...] = ()
    ) -> tuple[list[DetectedEntity], list[DetectedEntity]]:
        if _RESERVED.search(text):
            raise ProtectionError(
                f"A {self.label} scalar contains a reserved token candidate."
            )
        if not text:
            return [], []

        required_spans: set[tuple[int, int]] = set()
        constraints = FinancialOverlap(self.denied, required_spans=required_spans)
        proposals: dict[tuple[int, int, str], float] = {}
        entities, model_spans = detector.detect_with_model_spans(
            text,
            self.config,
            proposals,
            financial_overlap=constraints,
            structured_financial=financial,
            include_private_values=False,
        )
        if constraints.has_blocked_candidate or any(
            label in self.denied for _, _, label in model_spans | proposals.keys()
        ):
            raise ProtectionError(
                f"A {self.label} scalar contains a secret or blocked finding."
            )
        if any(not 0 <= span.start < span.end <= len(text) for span in entities):
            raise ProtectionError(
                f"A {self.label} scalar has invalid detection offsets."
            )
        if any(
            not detector.covers_span(start, end, entities)
            for start, end in required_spans
            | {(start, end) for start, end, _ in model_spans}
        ):
            raise ProtectionError(
                f"Overlapping findings do not cover a {self.label} scalar."
            )
        return entities, detector.supplemental_masks(text, entities, proposals)

    def verify_scalar(self, text: str) -> None:
        result = validator.validate(
            text, financial_identifiers=self.config.financial_identifiers
        )
        if result.status != ProcessingStatus.OK:
            raise ProtectionError(
                f"Independent validation did not clear a {self.label} scalar.",
                result.status,
            )

    def verify_residual(self, text: str) -> None:
        self.verify_scalar(text)
        # Reapply configured dictionary, regex and model coverage to the
        # surviving literals as well as running the independent validator.
        for fragment in _BRACKETS.split(text):
            entities, masks = self.detect(fragment)
            if entities or masks:
                raise ProtectionError(f"A {self.label} scalar has a residual finding.")

    def require_unchanged(self, text: str) -> None:
        entities, masks = self.detect(text)
        if entities or masks:
            raise ProtectionError(
                f"A {self.label} key or number requires a replacement."
            )

    def protect_string(
        self, text: str, path: Path, financial: tuple[DetectedEntity, ...]
    ) -> str:
        entities, masks = self.detect(text, financial)
        if (
            path
            and isinstance(path[-1], str)
            and detector.is_private_document_field(path[-1])
            and text.strip()
        ):
            if EntityType.DOCUMENT.value in self.denied:
                raise ProtectionError(f"A {self.label} document is blocked by routing.")
            # The existing detector ran first so secret and denied findings
            # inside the scalar cannot be hidden by this whole-value token.
            entities = [detector.document_entity(text, 0, len(text))]
            masks = []
        private_type = (
            detector.private_field_type(path[-1])
            if text and path and isinstance(path[-1], str)
            else None
        )
        if private_type is not None:
            if private_type.value in self.denied:
                raise ProtectionError(
                    f"A {self.label} private value is blocked by routing."
                )
            if detector.has_conflicting_value_label(text, private_type):
                raise ProtectionError(
                    f"A {self.label} private value has conflicting marks."
                )
            # Preserve the existing plan's independent check before replacing
            # all of the scalar with a single context token.
            proposed, _ = tokenize(text, entities)
            self.verify_scalar(proposed)
            entities = [
                detector.explicit_value_entity(text, 0, len(text), private_type)
            ]
            masks = []
        if not entities and not masks:
            return text
        try:
            if masks:
                # The supplemental model may not turn a prior independent
                # validation failure into an approved substitution.
                proposed, _ = tokenize(text, entities)
                self.verify_scalar(proposed)
                entities = sorted([*entities, *masks], key=lambda item: item.start)
            type_specific = entities if private_type is not None else masks
            self.strategy.set_supplemental_spans(
                frozenset((item.start, item.end) for item in type_specific)
            )
            protected, records = tokenize(text, entities, strategy=self.strategy)
        except ConfigurationError:
            raise ProtectionError(
                f"Tokenization could not protect a {self.label} value."
            ) from None

        for record in records:
            assert record.source_span is not None
            self.originals.append(text[slice(*record.source_span)])
        self.records.extend(records)
        self.fields[path] = records
        self.detected_count += len(entities)
        return protected

    def protect(
        self,
        value: JsonValue,
        path: Path = (),
        financial: tuple[DetectedEntity, ...] = (),
    ) -> JsonValue:
        if isinstance(value, dict):
            context = None
            if self.config.financial_identifiers:
                try:
                    context = inspect_object(value)
                except DocumentError:
                    raise ProtectionError(
                        f"Financial policy blocked a {self.label} object."
                    ) from None
                self.financial[path] = context
            protected: dict[str, JsonValue] = {}
            for name, child in value.items():
                self.require_unchanged(name)
                if _has_value(child) and detector.is_secret_member_name(name):
                    raise ProtectionError(
                        f"A {self.label} member contains a named secret."
                    )
                if (
                    _has_value(child)
                    and detector.is_private_document_field(name)
                    and not isinstance(child, str)
                ):
                    raise ProtectionError(
                        f"A {self.label} private document must be a string."
                    )
                if (
                    not isinstance(child, str)
                    and detector.private_field_type(name) is not None
                ):
                    raise ProtectionError(
                        f"A {self.label} private value must be a string."
                    )
                spans = tuple(context.entities.get(name, ())) if context else ()
                protected[name] = self.protect(child, (*path, name), spans)
            return protected
        if isinstance(value, list):
            return [
                self.protect(item, (*path, index)) for index, item in enumerate(value)
            ]
        if isinstance(value, str):
            return self.protect_string(value, path, financial)
        if isinstance(value, JsonNumber):
            self.require_unchanged(value.lexeme)
        return value

    def verify(
        self,
        source: JsonValue,
        output: JsonValue,
        path: Path = (),
        financial: tuple[DetectedEntity, ...] = (),
    ) -> None:
        if type(source) is not type(output):
            raise ProtectionError(f"{self.label} protection changed a value type.")
        if isinstance(source, dict) and isinstance(output, dict):
            if source.keys() != output.keys():
                raise ProtectionError(f"{self.label} protection changed object names.")
            context = self.financial.get(path)
            if context is not None:
                records = {name: self.fields.get((*path, name), []) for name in output}
                if not context.accepts(output, records):
                    raise ProtectionError(
                        f"Independent financial validation blocked {self.label}."
                    )
            for name, child in output.items():
                self.verify_residual(name)
                if _has_value(child) and validator.is_secret_member_name(name):
                    raise ProtectionError(
                        "Independent validation found a named secret."
                    )
                spans = tuple(context.entities.get(name, ())) if context else ()
                self.verify(source[name], child, (*path, name), spans)
        elif isinstance(source, list) and isinstance(output, list):
            if len(source) != len(output):
                raise ProtectionError(
                    f"{self.label} protection changed an array length."
                )
            for index, (old, new) in enumerate(zip(source, output, strict=True)):
                self.verify(old, new, (*path, index))
        elif isinstance(source, str) and isinstance(output, str):
            self.verify_residual(output)
            records_for_field = self.fields.get(path, [])
            if self.tabular and (
                output.count("[") != len(records_for_field)
                or output.count("]") != len(records_for_field)
            ):
                raise ProtectionError(
                    f"{self.label} output contains an unbound token delimiter."
                )
            if not _matches_substitutions(source, output, records_for_field):
                raise ProtectionError(
                    f"{self.label} protection changed text outside its substitutions."
                )
            if _BRACKETS.findall(output) != [
                record.token for record in records_for_field
            ]:
                raise ProtectionError(f"{self.label} output contains an unbound token.")
            if self.config.financial_identifiers:
                object_spans = {
                    (item.entity_type, (item.start, item.end)) for item in financial
                }
                narrative_records = [
                    record
                    for record in records_for_field
                    if record.entity_type in FINANCIAL_TYPES
                    and (record.entity_type, record.source_span) not in object_spans
                ]
                if not FinancialValidation.inspect(source).accepts(
                    output, narrative_records
                ):
                    raise ProtectionError(
                        f"Independent financial validation blocked {self.label}."
                    )
        elif source != output:
            raise ProtectionError(
                f"{self.label} protection changed a non-string value."
            )
        elif isinstance(output, JsonNumber):
            self.verify_residual(output.lexeme)


def _table_objects(
    document: JsonValue,
) -> tuple[list[str], list[JsonValue]]:
    # Table parsers guarantee strings and uniform widths before protection.
    header, *rows = cast(list[list[str]], document)
    return header, [
        dict(zip(header, row, strict=True)) for row in rows
    ]


def _protect_table(
    source: JsonValue, protection: _Protection, document_format: StructuredFormat
) -> str:
    header, rows = _table_objects(source)
    if any("[" in name or "]" in name for name in header):
        raise ProtectionError(
            f"A {protection.label} header contains a token delimiter."
        )
    protected: list[JsonValue] = [[*header]]
    for index, row in enumerate(rows):
        values = protection.protect(row, (index,))
        assert isinstance(values, dict)
        protected.append([values[name] for name in header])
    encoded = serialize_structured(protected, lambda text: (text,), document_format)
    reparsed_header, reparsed_rows = _table_objects(
        parse_structured(encoded, document_format)
    )
    if header != reparsed_header or len(rows) != len(reparsed_rows):
        raise ProtectionError(f"{protection.label} protection changed the table shape.")
    for index, (old, new) in enumerate(zip(rows, reparsed_rows, strict=True)):
        protection.verify(old, new, (index,))
    return encoded


def protect_document(
    source: JsonValue,
    config: DetectorConfig,
    routing: RoutingConfig,
    document_format: StructuredFormat = "json",
) -> ProtectedContent:
    protection = _Protection(config, routing, document_format)
    if document_format in TABLE_FORMATS:
        encoded = _protect_table(source, protection, document_format)
    else:
        protected = protection.protect(source)
        encoded = serialize_structured(protected, lambda text: (text,), document_format)
        parsed = parse_structured(encoded, document_format)
        protection.verify(source, parsed)
    return ProtectedContent(
        encoded, protection.records, protection.originals, protection.detected_count
    )
