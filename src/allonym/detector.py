"""Детерминированное обнаружение потенциально чувствительных сущностей — Этап Э2.

Использует regex и локальные синтетические словари из YAML-конфига.
Локальный NER подключается явно через конфигурацию.
Поддерживаются Windows и Linux/macOS.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from itertools import accumulate
from pathlib import Path
from typing import Any

import yaml

from allonym.financial import inspect_fields
from allonym.models import (
    ConfigurationError,
    DetectedEntity,
    DetectionConfidence,
    EntityType,
    _safe_fingerprint,
)

# ---------------------------------------------------------------------------
# Таблица приоритетов перекрытий (чем меньше число — тем выше приоритет).
#
# PRIVATE_KEY / CONNECTION_STRING / API_TOKEN / PASSWORD  -> 0
# ENDPOINT                                                -> 1
# EMAIL                                                   -> 2
# RESOURCE                                                -> 3
# HOST                                                    -> 4
# PHONE                                                   -> 5
# AMOUNT                                                  -> 6
# DATE                                                    -> 7
# словарные сущности                                      -> 8
# ---------------------------------------------------------------------------

_SECRET_KIND_PRIORITY: dict[str, int] = {
    "PRIVATE_KEY": 0,
    "CONNECTION_STRING": 0,
    "API_TOKEN": 0,
    "PASSWORD": 0,
}

_TYPE_PRIORITY: dict[EntityType, int] = {
    EntityType.ENDPOINT: 1,
    EntityType.EMAIL: 2,
    EntityType.RESOURCE: 3,
    EntityType.HOST: 4,
    EntityType.PHONE: 5,
    EntityType.AMOUNT: 6,
    EntityType.DATE: 7,
    EntityType.DOCUMENT: 1,
    EntityType.PERSON: 8,
    EntityType.ORG: 8,
    EntityType.SYSTEM: 8,
    EntityType.PROJECT: 8,
    EntityType.DEPARTMENT: 8,
    EntityType.ROLE: 8,
    EntityType.ENVIRONMENT: 8,
}


@dataclass
class DetectorConfig:
    """Конфигурация детектора, загруженная из YAML."""

    dictionary: dict[str, list[str]] = field(default_factory=dict)
    enabled_regex_types: set[str] = field(default_factory=set)
    ner_model_dir: Path | None = None
    financial_identifiers: bool = False


def load_config(config_path: Path) -> DetectorConfig:
    """Загрузить DetectorConfig из YAML-файла.

    Raises:
        ConfigurationError: Файл недоступен или содержит невалидный YAML.
    """
    try:
        raw = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigurationError(
            f"Cannot read config file: {config_path.name!r}."
        ) from exc

    try:
        data: Any = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise ConfigurationError(
            f"Invalid YAML in config {config_path.name!r}."
        ) from exc

    if not isinstance(data, dict):
        raise ConfigurationError(
            f"Config {config_path.name!r} must be a YAML mapping."
        )

    dictionary: dict[str, list[str]] = {}
    raw_dict = data.get("dictionary", {})
    if isinstance(raw_dict, dict):
        for key, values in raw_dict.items():
            if isinstance(values, list):
                dictionary[str(key)] = [str(v) for v in values if v]

    enabled: set[str] = set()
    raw_enabled = data.get("enabled_regex_types", [])
    if isinstance(raw_enabled, list):
        enabled = {str(e).upper() for e in raw_enabled}

    model_dir = None
    if "local_ner" in data:
        ner = data["local_ner"]
        if (
            not isinstance(ner, dict)
            or set(ner) != {"model_dir"}
            or not isinstance(ner["model_dir"], str)
            or not ner["model_dir"].strip()
        ):
            raise ConfigurationError("local_ner requires a non-empty model_dir.")
        model_dir = (config_path.parent / ner["model_dir"]).absolute()

    financial_identifiers = data.get("financial_identifiers", False)
    if not isinstance(financial_identifiers, bool):
        raise ConfigurationError("financial_identifiers must be a boolean.")
    return DetectorConfig(
        dictionary=dictionary, enabled_regex_types=enabled, ner_model_dir=model_dir,
        financial_identifiers=financial_identifiers,
    )


# ---------------------------------------------------------------------------
# Regex-паттерны
# ---------------------------------------------------------------------------

# EMAIL
_RE_EMAIL = re.compile(
    r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}"
)

# PHONE — российские и международные форматы
_RE_PHONE = re.compile(
    r"(?:"
    r"(?:\+7|8)[\s\-]?\(?\d{3}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}"
    r"|\+\d{1,3}[\s\-]?\(?\d{2,4}\)?[\s\-]?\d{2,4}[\s\-]?\d{2,4}(?:[\s\-]?\d{2,4})?"
    r")"
)

# HOST — IPv4
_RE_HOST = re.compile(
    r"\b(?:(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.){3}"
    r"(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\b"
)

# ENDPOINT — http/https URL
_RE_ENDPOINT = re.compile(
    r"https?://[^\s\"'<>\[\]]+",
    re.IGNORECASE,
)

# RESOURCE — кроссплатформенные пути:
#   - UNC:          \\server\share\folder          (Windows)
#   - Windows disk: C:\path\to\file                (Windows)
#   - POSIX:        /absolute/path/to/file         (Linux / macOS)
_RE_RESOURCE = re.compile(
    r"(?:"
    r"\\\\[\w\-.]+(?:\\[\w\-. ]+)+"
    r"|[A-Za-z]:\\(?:[\w\-. ]+\\)*[\w\-. ]+"
    r"|/(?:[\w\-.]+/)+[\w\-.]+"
    r")"
)

# DATE — YYYY-MM-DD, DD.MM.YYYY, DD/MM/YYYY
_RE_DATE = re.compile(
    r"\b(?:"
    r"\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])"
    r"|(?:0[1-9]|[12]\d|3[01])[./](?:0[1-9]|1[0-2])[./]\d{4}"
    r")\b"
)

# AMOUNT — денежные суммы с символом/кодом/словом валюты
_RE_AMOUNT = re.compile(
    r"(?:"
    r"[\$\u20ac\u00a3\u00a5\u20bd]\s*\d[\d\s,.']*"
    r"|\d[\d\s,.']*\s*(?:USD|EUR|GBP|RUB|руб(?:\.?)|тыс\.?\s*руб(?:\.?)|млн\.?\s*руб(?:\.?)|рублей|долларов|евро)"
    r")",
    re.IGNORECASE,
)

# Синтетические секреты — паттерны для внутреннего обнаружения
_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("PASSWORD", re.compile(r"(?:password|passwd|пароль)\s*[:=]\s*\S+", re.IGNORECASE)),
    (
        "API_TOKEN",
        re.compile(
            r"(?:api[_\-]?token|api[_\-]?key|apikey)\s*[:=]\s*\S+",
            re.IGNORECASE,
        ),
    ),
    (
        "PRIVATE_KEY",
        re.compile(
            r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
            re.IGNORECASE,
        ),
    ),
    ("CONNECTION_STRING", re.compile(
        r"(?:Server|Data Source|Host)\s*=\s*[^;]+;"
        r"[^;]*(?:Database|Initial Catalog)\s*=\s*[^;]+",
        re.IGNORECASE,
    )),
]

# Only explicit private document labels qualify; a code's shape is insufficient.
_PRIVATE_DOCUMENT_LABEL = re.compile(
    r"^[ \t]*(?:private (?:internal contract|document)|"
    r"confidential document|секретный (?:internal contract|документ)|"
    r"внутренний документ|конфиденциальный договор):[ \t]*",
    re.IGNORECASE,
)
_PRIVATE_DOCUMENT_FIELDS = frozenset(
    {"private_doc", "internal_doc", "секретный_док", "внутр_док"}
)
_PRIVATE_VALUE_LABEL = re.compile(
    r"^[ \t]*(?:(?P<PERSON>(?ai:private internal person)|"
    r"(?i:секретный) (?ai:internal person)|(?i:частное лицо|конфиденциальное лицо))|"
    r"(?P<METRIC>(?ai:private (?:internal conversion|metric))|"
    r"(?i:секретный) (?ai:internal conversion)|(?i:внутренний показатель))|"
    r"(?P<DURATION>(?ai:private (?:internal response time|duration))|"
    r"(?i:секретный) (?ai:internal response time)|"
    r"(?i:внутренний срок реакции))):[ \t]*",
)
_PRIVATE_VALUE_FIELDS = {
    "private_person": EntityType.PERSON,
    "internal_person": EntityType.PERSON,
    "секретное_лицо": EntityType.PERSON,
    "внутр_лицо": EntityType.PERSON,
    "private_metric": EntityType.METRIC,
    "internal_metric": EntityType.METRIC,
    "секретный_показатель": EntityType.METRIC,
    "внутр_показатель": EntityType.METRIC,
    "private_duration": EntityType.DURATION,
    "internal_duration": EntityType.DURATION,
    "секретный_срок": EntityType.DURATION,
    "внутр_срок": EntityType.DURATION,
}
_PUBLIC_VALUE_LABEL = re.compile(r"^[ \t]*public (?:example|tutorial):", re.IGNORECASE)
_OTHER_DURATION_CONFLICT = re.compile(
    r"^[ \t]*(?:private (?:internal response time|duration)|"
    r"секретный internal response time|внутренний срок реакции):",
    re.IGNORECASE,
)
_PERSON_METRIC_CONFLICT = re.compile(
    r"^[ \t]*(?:private (?:internal conversion|metric)|"
    r"секретный internal conversion|внутренний показатель):",
    re.IGNORECASE,
)


def is_private_document_field(name: str) -> bool:
    """Whether one structured member explicitly marks a private document."""
    return name.casefold() in _PRIVATE_DOCUMENT_FIELDS


def private_field_type(name: str) -> EntityType | None:
    """Return the type explicitly marked by a structured member."""
    return _PRIVATE_VALUE_FIELDS.get(name.casefold())


def has_conflicting_value_label(value: str, kind: EntityType) -> bool:
    """Check only the marked value for a conflicting explicit label."""
    for line in value.splitlines():
        if _PUBLIC_VALUE_LABEL.match(line) or _PRIVATE_DOCUMENT_LABEL.match(line):
            return True
        # Preserve the existing conservative PERSON conflict check. Activation
        # of an English METRIC label accepts only ASCII case variants.
        if kind == EntityType.PERSON and _PERSON_METRIC_CONFLICT.match(line):
            return True
        if kind != EntityType.DURATION and _OTHER_DURATION_CONFLICT.match(line):
            return True
        match = _PRIVATE_VALUE_LABEL.match(line)
        if match is not None and match.lastgroup != kind.value:
            return True
    return False


def explicit_value_entity(
    text: str, start: int, end: int, kind: EntityType
) -> DetectedEntity:
    """Create one whole-value finding from explicit context."""
    return DetectedEntity(
        entity_type=kind,
        start=start,
        end=end,
        confidence=DetectionConfidence.HIGH,
        source="context",
        fingerprint=_safe_fingerprint(text[start:end]),
    )


def private_value_findings(text: str) -> list[DetectedEntity]:
    """Find single-line values introduced by supported explicit labels."""
    findings: list[DetectedEntity] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029")
        match = _PRIVATE_VALUE_LABEL.match(body)
        if match is not None:
            end = len(body.rstrip(" \t").removesuffix(".").rstrip(" \t"))
            if match.end() < end:
                assert match.lastgroup is not None
                kind = EntityType(match.lastgroup)
                findings.append(explicit_value_entity(
                    text, offset + match.end(), offset + end, kind
                ))
        offset += len(line)
    return findings


def document_entity(text: str, start: int, end: int) -> DetectedEntity:
    """Create a finding without exposing the marked value in metadata."""
    return DetectedEntity(
        entity_type=EntityType.DOCUMENT,
        start=start,
        end=end,
        confidence=DetectionConfidence.HIGH,
        source="context",
        fingerprint=_safe_fingerprint(text[start:end]),
    )


def _collect_document_candidates(text: str) -> list[_Candidate]:
    lines = text.splitlines(keepends=True)
    offsets = list(accumulate((len(line) for line in lines), initial=0))
    candidates: list[_Candidate] = []
    for index, line in enumerate(lines):
        content = line.rstrip("\r\n")
        match = _PRIVATE_DOCUMENT_LABEL.match(content)
        if match is None:
            continue
        start = offsets[index] + match.end()
        end = offsets[index] + len(content)
        next_index = index + 1
        while next_index < len(lines):
            continuation = lines[next_index].rstrip("\r\n")
            if not continuation.strip() or continuation[0] not in " \t":
                break
            end = offsets[next_index] + len(continuation)
            next_index += 1
        if text[start:end].strip():
            candidates.append(
                _Candidate(
                    EntityType.DOCUMENT,
                    start,
                    end,
                    DetectionConfidence.HIGH,
                    "context",
                    text[start:end],
                    priority=1,
                )
            )
    return candidates


def has_private_document_context(text: str) -> bool:
    """Whether text has a nonempty explicitly marked document value."""
    return bool(_collect_document_candidates(text))

def is_secret_member_name(name: str) -> bool:
    """Apply the detector's named-secret rules to one decoded member name."""
    # The marker supplies the presence of a value, never the value itself.
    marker = f"{name}: x"
    return any(pattern.search(marker) for _, pattern in _SECRET_PATTERNS)



# ---------------------------------------------------------------------------
# Внутренний кандидат перед разрешением перекрытий
# ---------------------------------------------------------------------------

@dataclass
class _Candidate:
    entity_type: EntityType
    start: int
    end: int
    confidence: DetectionConfidence
    source: str
    value: str = field(repr=False)
    secret_kind: str | None = None
    priority: int = 8


def _priority_of(c: _Candidate) -> int:
    if c.secret_kind and c.secret_kind in _SECRET_KIND_PRIORITY:
        return _SECRET_KIND_PRIORITY[c.secret_kind]
    return _TYPE_PRIORITY.get(c.entity_type, 8)


# ---------------------------------------------------------------------------
# Сбор кандидатов
# ---------------------------------------------------------------------------

def _collect_regex_candidates(
    text: str, enabled: set[str]
) -> list[_Candidate]:
    """Собрать кандидатов из regex-детекторов."""
    candidates: list[_Candidate] = []

    # Секреты — всегда включены
    for sk, pattern in _SECRET_PATTERNS:
        for m in pattern.finditer(text):
            candidates.append(
                _Candidate(
                    # тип-заглушка; вид выводится через secret_kind
                    entity_type=EntityType.HOST,
                    start=m.start(),
                    end=m.end(),
                    confidence=DetectionConfidence.HIGH,
                    source="regex",
                    value=m.group(),
                    secret_kind=sk,
                    priority=_SECRET_KIND_PRIORITY[sk],
                )
            )

    def _add(
        pattern: re.Pattern[str],
        etype: EntityType,
        conf: DetectionConfidence,
    ) -> None:
        ename = etype.value
        if enabled and ename not in enabled:
            return
        for m in pattern.finditer(text):
            candidates.append(
                _Candidate(
                    entity_type=etype,
                    start=m.start(),
                    end=m.end(),
                    confidence=conf,
                    source="regex",
                    value=m.group(),
                    priority=_TYPE_PRIORITY.get(etype, 8),
                )
            )

    # ENDPOINT до HOST — приоритет выше, разрешится в _resolve_overlaps
    _add(_RE_ENDPOINT, EntityType.ENDPOINT, DetectionConfidence.HIGH)
    _add(_RE_EMAIL, EntityType.EMAIL, DetectionConfidence.HIGH)
    _add(_RE_RESOURCE, EntityType.RESOURCE, DetectionConfidence.HIGH)
    _add(_RE_HOST, EntityType.HOST, DetectionConfidence.HIGH)
    _add(_RE_PHONE, EntityType.PHONE, DetectionConfidence.MEDIUM)
    _add(_RE_AMOUNT, EntityType.AMOUNT, DetectionConfidence.MEDIUM)
    _add(_RE_DATE, EntityType.DATE, DetectionConfidence.HIGH)

    return candidates


def _collect_dictionary_candidates(
    text: str, dictionary: dict[str, list[str]]
) -> list[_Candidate]:
    """Собрать кандидатов из словарных сущностей."""
    candidates: list[_Candidate] = []
    text_lower = text.lower()
    # Unicode lowercasing can expand one original character. Keep every
    # replacement aligned with the decoded source, including partial matches
    # inside an expanded lowercase character.
    boundaries = (
        list(accumulate((len(char.lower()) for char in text), initial=0))
        if len(text_lower) != len(text)
        else None
    )

    _DICT_TYPE_MAP: dict[str, EntityType] = {
        "PERSON": EntityType.PERSON,
        "ORG": EntityType.ORG,
        "SYSTEM": EntityType.SYSTEM,
        "PROJECT": EntityType.PROJECT,
        "DEPARTMENT": EntityType.DEPARTMENT,
        "ROLE": EntityType.ROLE,
        "ENVIRONMENT": EntityType.ENVIRONMENT,
    }

    for type_key, values in dictionary.items():
        etype = _DICT_TYPE_MAP.get(type_key.upper())
        if etype is None:
            continue
        for value in values:
            if not value:
                continue
            val_lower = value.lower()
            start = 0
            while True:
                idx = text_lower.find(val_lower, start)
                if idx == -1:
                    break
                limit = idx + len(val_lower)
                left, right = idx, limit
                if boundaries is not None:
                    left = bisect_right(boundaries, idx) - 1
                    right = bisect_left(boundaries, limit)
                candidates.append(
                    _Candidate(
                        entity_type=etype,
                        start=left,
                        end=right,
                        confidence=DetectionConfidence.MEDIUM,
                        source="dictionary",
                        value=text[left:right],
                        priority=8,
                    )
                )
                start = idx + 1

    return candidates


# ---------------------------------------------------------------------------
# Разрешение перекрытий
# ---------------------------------------------------------------------------

def _resolve_overlaps(candidates: list[_Candidate]) -> list[_Candidate]:
    """Применить детерминированную политику разрешения перекрытий.

    Политика:
    1. При пересечении — наибольший приоритет (меньшее число).
    2. При равном приоритете — более длинное совпадение.
    3. При равной длине — более раннее начало.
    4. Дубликаты на той же позиции удаляются.
    """
    sorted_cands = sorted(
        candidates,
        key=lambda c: (c.priority, -(c.end - c.start), c.start),
    )

    accepted: list[_Candidate] = []
    starts: list[int] = []
    nonpositive_span = any(c.start >= c.end for c in sorted_cands)
    for c in sorted_cands:
        position = bisect_right(starts, c.start)
        if nonpositive_span:
            # Keep the historical behavior for malformed internal spans.
            overlaps = any(
                not (c.end <= a.start or c.start >= a.end) for a in accepted
            )
        else:
            # Accepted spans are disjoint and ordered by start. Only the two
            # neighbors can intersect a new positive-length candidate.
            overlaps = (
                position > 0 and accepted[position - 1].end > c.start
            ) or (
                position < len(accepted) and c.end > accepted[position].start
            )
        if not overlaps:
            accepted.insert(position, c)
            starts.insert(position, c.start)

    return accepted


# ---------------------------------------------------------------------------
# Публичный API
# ---------------------------------------------------------------------------

@dataclass
class FinancialOverlap:
    """Records candidate-level safety constraints before overlap resolution."""

    blocked_types: frozenset[str]
    has_blocked_candidate: bool = False
    crossing: set[tuple[int, int]] = field(default_factory=set)
    required_spans: set[tuple[int, int]] | None = None


def _include_financial(
    text: str,
    candidates: list[_Candidate],
    safety: FinancialOverlap | None,
    structured_financial: tuple[DetectedEntity, ...] = (),
) -> list[_Candidate]:
    financial = [
        _Candidate(kind, start, end, DetectionConfidence.HIGH, "regex", text[start:end])
        for item in inspect_fields(text) if item.valid
        for kind, (start, end) in zip(item.types, item.spans, strict=True)
    ]
    financial.extend(
        _Candidate(
            entity.entity_type, entity.start, entity.end, entity.confidence,
            entity.source, text[entity.start:entity.end],
        )
        for entity in structured_financial
    )
    if safety is not None:
        safety.has_blocked_candidate |= any(
            item.entity_type.value in safety.blocked_types for item in financial
        )
    kept = []
    for candidate in candidates:
        overlaps = [
            item for item in financial
            if candidate.start < item.end and item.start < candidate.end
        ]
        contained = any(
            item.start <= candidate.start and candidate.end <= item.end
            for item in overlaps
        )
        if overlaps and not contained and safety is not None:
            safety.crossing.add((candidate.start, candidate.end))
        if contained and candidate.secret_kind is None and (
            candidate.source == "dictionary"
            or candidate.entity_type in {
                EntityType.PHONE, EntityType.DATE, EntityType.AMOUNT
            }
        ):
            continue
        kept.append(candidate)
    return [*financial, *kept]


def detect_entities(
    text: str,
    config: DetectorConfig,
    *,
    financial_overlap: FinancialOverlap | None = None,
) -> list[DetectedEntity]:
    """Обнаружить потенциально чувствительные сущности в тексте.

    Args:
        text: Входной текст (строка в памяти).
        config: DetectorConfig, загруженный из YAML.

    Returns:
        Список DetectedEntity, отсортированный по start.
        Исходные значения в публичные модели не попадают.
    """
    if financial_overlap is None:
        return detect_with_model_spans(text, config)[0]
    return detect_with_model_spans(text, config, financial_overlap=financial_overlap)[0]


def detect_with_model_spans(
    text: str,
    config: DetectorConfig,
    supplemental: dict[tuple[int, int, str], float] | None = None,
    *,
    financial_overlap: FinancialOverlap | None = None,
    structured_financial: tuple[DetectedEntity, ...] = (),
    include_private_values: bool = True,
) -> tuple[list[DetectedEntity], set[tuple[int, int, str]]]:
    """Return the findings and pre-merge model spans for coverage checks."""
    candidates: list[_Candidate] = []
    candidates.extend(_collect_regex_candidates(text, config.enabled_regex_types))
    candidates.extend(_collect_dictionary_candidates(text, config.dictionary))
    candidates.extend(_collect_document_candidates(text))
    if include_private_values:
        candidates.extend(
            _Candidate(
                finding.entity_type,
                finding.start,
                finding.end,
                finding.confidence,
                finding.source,
                text[finding.start:finding.end],
                priority=1,
            )
            for finding in private_value_findings(text)
        )
    if financial_overlap is not None:
        if financial_overlap.required_spans is not None:
            financial_overlap.required_spans.update(
                (candidate.start, candidate.end) for candidate in candidates
            )
        financial_overlap.has_blocked_candidate = any(
            item.secret_kind is not None
            or item.entity_type.value in financial_overlap.blocked_types
            for item in candidates
        )
    if config.financial_identifiers:
        candidates = _include_financial(
            text, candidates, financial_overlap, structured_financial
        )

    if financial_overlap is not None and financial_overlap.required_spans is not None:
        financial_overlap.required_spans.update(
            (candidate.start, candidate.end) for candidate in candidates
        )
    resolved = _resolve_overlaps(candidates)
    model_spans: set[tuple[int, int, str]] = set()
    if config.ner_model_dir is not None:
        from allonym.local_ner import model_spans_for

        model_spans = model_spans_for(config.ner_model_dir, text, supplemental)
        model_candidates = [
            _Candidate(
                entity_type=EntityType(label),
                start=start,
                end=end,
                confidence=DetectionConfidence.MEDIUM,
                source="ner",
                value=text[start:end],
                priority=9,
            )
            for start, end, label in sorted(model_spans)
        ]
        resolved = _resolve_overlaps([*resolved, *model_candidates])

    result: list[DetectedEntity] = []
    for c in resolved:
        result.append(
            DetectedEntity(
                entity_type=c.entity_type,
                start=c.start,
                end=c.end,
                confidence=c.confidence,
                source=c.source,
                fingerprint=_safe_fingerprint(c.value),
                secret_kind=c.secret_kind,
            )
        )

    return result, model_spans


def covers_span(start: int, end: int, entities: list[DetectedEntity]) -> bool:
    covered = start
    for item in entities:
        if covered >= end or item.start > covered:
            break
        covered = max(covered, item.end)
    return covered >= end


def supplemental_masks(
    text: str,
    entities: list[DetectedEntity],
    proposals: dict[tuple[int, int, str], float],
) -> list[DetectedEntity]:
    covered = [(entity.start, entity.end) for entity in entities]
    masks = []
    for start, end, label in sorted(
        proposals, key=lambda span: (-proposals[span], span[0] - span[1], span)
    ):
        gaps = []
        cursor = start
        for left, right in covered:
            if right <= cursor:
                continue
            if left >= end:
                break
            if left > cursor:
                gaps.append((cursor, left))
            cursor = max(cursor, right)
            if cursor >= end:
                break
        if cursor < end:
            gaps.append((cursor, end))
        for left, right in gaps:
            masks.append(
                DetectedEntity(
                    EntityType(label),
                    left,
                    right,
                    DetectionConfidence.MEDIUM,
                    "ner",
                    _safe_fingerprint(text[left:right]),
                )
            )
        if gaps:
            covered = sorted([*covered, *gaps])
    return masks
