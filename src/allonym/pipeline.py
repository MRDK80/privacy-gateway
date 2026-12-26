"""Conveyor prepare — Этап Э6.

Публичный контракт:
    prepare_pipeline(text, source_ref, routing_cfg, key, out_dir, overwrite)
        -> PipelineResult

Порядок конвейера:
    ввод → детектор → жёсткая блокировка секретов → фильтрация по routing_cfg
    → токенизатор → манифест → валидатор → запись артефактов

Безопасность (fail closed):
    - Сущности с secret_kind != None блокируют обработку БЕЗУСЛОВНО,
      независимо от routing_cfg.block_unconditionally.
      Конфиг не может снять эту защиту (ADR-11).
    - prompt.txt не содержит исходных значений
    - route.json содержит только метаданные и счётчики
    - манифест зашифрован ключом из keyring

Атомарность:
    Артефакты записываются ТОЛЬКО при статусе OK.
    При BLOCKED или PENDING ни одного файла не создаётся.
    Используется запись во временный файл с последующим rename
    для обеспечения атомарности в пределах одной файловой системы.

Подписанный формат — ADR-434: подпись связывает точные байты route.json
с SHA-256 снимка манифеста. Завершающий маркер набора — route.json.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from allonym.artifact_signing import (
    SIGNED_ROUTE_VERSION,
    STRUCTURED_ROUTE_FORMATS,
    TABLE_ROUTE_DIGEST_FIELDS,
    sign_route,
    signature_path,
    signing_profile,
)
from allonym.detector import (
    DetectorConfig,
    FinancialOverlap,
    covers_span,
    detect_entities,
    detect_with_model_spans,
    has_conflicting_value_label,
    has_private_document_context,
    load_config,
    private_value_findings,
    supplemental_masks,
)
from allonym.financial import FINANCIAL_TYPES
from allonym.financial_validation import FinancialValidation
from allonym.json_document import DocumentError, JsonValue
from allonym.json_prepare import (
    ProtectedContent,
    ProtectionError,
    protect_document,
)
from allonym.keystore import (
    get_key as get_key,  # noqa: F401 — top-level import required for patch()
)
from allonym.manifest import build_manifest, serialize_manifest
from allonym.models import (
    ConfigurationError,
    DetectedEntity,
    EntityType,
    InputError,
    ProcessingStatus,
)
from allonym.publish import publish_temp
from allonym.routing import RoutingConfig
from allonym.structured_document import DocumentFormat, parse_structured_source
from allonym.tokenizer import PerDocumentStrategy, tokenize
from allonym.validator import validate


@dataclass
class PipelineResult:
    """Результат выполнения конвейера prepare.

    status:        ProcessingStatus (OK / BLOCKED / PENDING)
    prompt_path:   Путь к prompt.txt (только при OK)
    route_path:    Путь к route.json (только при OK)
    manifest_path: Путь к manifest.json (только при OK)
    message:       Читаемое сообщение (без исходных значений)
    findings_summary: Краткая сводка находок (типы и позиции, без значений)
    token_count:   Число созданных токенов (0 для не-OK)
    """

    status: ProcessingStatus
    message: str
    prompt_path: Path | None = None
    route_path: Path | None = None
    manifest_path: Path | None = None
    findings_summary: list[dict[str, Any]] = field(default_factory=list)
    token_count: int = 0


def _safe_findings_summary(findings: list[Any]) -> list[dict[str, Any]]:
    """Сформировать безопасную сводку находок (без значений)."""
    return [
        {
            "kind": f.kind,
            "rule": f.rule,
            "start": f.start,
            "length": f.length,
        }
        for f in findings
    ]


def _write_atomic(
    path: Path,
    content: str | bytes,
    mode: int | None = None,
    *,
    overwrite: bool = True,
) -> None:
    """Записать файл атомарно через временный файл в той же директории.

    При ``overwrite=False`` публикация no-clobber (#64, ADR-64):
    занятое целевое имя не заменяется, поднимается
    ``FileExistsError``, временный файл удаляется на общем
    пути отказа.
    """
    parent = path.parent
    parent.mkdir(parents=True, exist_ok=True)
    suffix = path.suffix or ".tmp"
    fd, tmp_path_str = tempfile.mkstemp(dir=parent, suffix=suffix)
    tmp_path = Path(tmp_path_str)
    try:
        if isinstance(content, str):
            content_bytes = content.encode("utf-8")
        else:
            content_bytes = content
        with os.fdopen(fd, "wb") as stream:
            fd = -1
            stream.write(content_bytes)
        if mode is not None:
            os.chmod(tmp_path, mode)
        publish_temp(tmp_path, path, overwrite=overwrite)
    except Exception:
        if fd != -1:
            try:
                os.close(fd)
            except OSError:
                pass
        tmp_path.unlink(missing_ok=True)
        raise


def _collision_result(path: Path) -> PipelineResult:
    """BLOCKED-результат коллизии имени на writer boundary (#64).

    Текст и публичный контракт совпадают с preflight-коллизией
    #48: CLI печатает префикс ``BLOCKED: `` и возвращает код 3.
    """
    return PipelineResult(
        status=ProcessingStatus.BLOCKED,
        message=(
            f"Output file(s) already exist: {path.name}. "
            "Use --overwrite to allow replacement."
        ),
    )


def prepare_pipeline(
    text: str,
    source_ref: str,
    routing_cfg: RoutingConfig,
    key: bytes,
    out_dir: Path,
    overwrite: bool = False,
    entities_config_path: Path | None = None,
    *,
    signing_profile_dir: Path | None = None,
    document_format: DocumentFormat = "text",
) -> PipelineResult:
    """Выполнить полный конвейер подготовки текста.

    Порядок: детектор → жёсткая блокировка секретов → фильтрация по routing_cfg
    → токенизатор → манифест → валидатор → запись артефактов.

    Запись артефактов при OK (в порядке):
    1. Сформировать снимки манифеста, маршрута и подписи в памяти.
    2. Опубликовать manifest.json, prompt.txt, route.json.sig и route.json
       по одному, атомарно и с учётом overwrite.

    Args:
        text:                 Входной текст.
        source_ref:           Строка-ссылка на источник.
        routing_cfg:          Конфигурация маршрутизации.
        key:                  Fernet-ключ.
        out_dir:              Каталог для артефактов.
        overwrite:            Разрешить перезапись.
        entities_config_path: Путь к конфигу детектора.

    Returns:
        PipelineResult с итоговым статусом.

    Raises:
        ConfigurationError: Ошибка конфигурации.
        OSError:            Ошибка записи.
    """
    parsed: JsonValue = None
    if document_format != "text":
        try:
            parsed = parse_structured_source(text, document_format)
        except DocumentError as exc:
            raise InputError(str(exc)) from None

    keys = signing_profile(signing_profile_dir, out_dir)

    # --- Пустой ввод ---
    if document_format == "text" and not text.strip():
        return PipelineResult(
            status=ProcessingStatus.BLOCKED,
            message="Input text is empty or contains only whitespace.",
        )

    # --- Проверка существующих артефактов ---
    prompt_path = out_dir / "prompt.txt"
    route_path = out_dir / "route.json"
    manifest_path = out_dir / "manifest.json"

    if not overwrite:
        existing = [
            p
            for p in (
                prompt_path,
                route_path,
                manifest_path,
                signature_path(route_path),
            )
            if os.path.lexists(p)
        ]

        if existing:
            names = ", ".join(p.name for p in existing)
            return PipelineResult(
                status=ProcessingStatus.BLOCKED,
                message=(
                    f"Output file(s) already exist: {names}. "
                    "Use --overwrite to allow replacement."
                ),
            )

    # --- Загрузка конфига детектора ---
    _default_config_path = Path("config.example") / "entities.yaml"
    config_path = entities_config_path or _default_config_path
    try:
        detector_cfg: DetectorConfig = load_config(config_path)
    except ConfigurationError:
        raise

    if document_format != "text":
        try:
            content = protect_document(
                parsed, detector_cfg, routing_cfg, document_format
            )
        except ProtectionError as exc:
            return PipelineResult(status=exc.status, message=str(exc))
        except DocumentError as exc:
            raise InputError(str(exc)) from None
    else:
        text_result = _protect_text(text, detector_cfg, routing_cfg)
        if isinstance(text_result, PipelineResult):
            return text_result
        content = text_result

    token_records = content.records
    manifest_entries = build_manifest(token_records, content.originals, key)
    token_counts: dict[str, int] = {}
    for record in token_records:
        label = record.entity_type.value
        token_counts[label] = token_counts.get(label, 0) + 1

    # --- Запись артефактов (только при OK) ---
    out_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(tz=UTC).isoformat()

    manifest = serialize_manifest(manifest_entries).encode("utf-8")
    manifest_sha256 = hashlib.sha256(manifest).hexdigest()
    token_count = len(token_records)
    route_data: dict[str, Any] = {
        "format_version": SIGNED_ROUTE_VERSION,
        "status": ProcessingStatus.OK.value,
        "timestamp": timestamp,
        "source_ref": source_ref,
        "manifest_path": manifest_path.name,
        "manifest_sha256": manifest_sha256,
        "token_count": token_count,
        "token_counts_by_type": token_counts,
        "entity_count_detected": content.detected_count,
        "entity_count_tokenized": len(token_records),
    }
    if document_format != "text":
        route_data["format_version"] = next(
            version
            for version, mode in STRUCTURED_ROUTE_FORMATS.items()
            if mode == document_format
        )
        route_data["document_format"] = document_format
        digest_field = TABLE_ROUTE_DIGEST_FIELDS.get(document_format)
        if digest_field is not None:
            route_data[digest_field] = hashlib.sha256(
                content.text.encode("utf-8")
            ).hexdigest()
    route = json.dumps(route_data, ensure_ascii=False, indent=2).encode("utf-8")
    sidecar = sign_route(keys, route)
    # The route remains the completion marker. Publish only the owned snapshots.
    for path, artifact in (
        (manifest_path, manifest),
        (prompt_path, content.text.encode("utf-8")),
        (signature_path(route_path), sidecar),
        (route_path, route),
    ):
        try:
            _write_atomic(path, artifact, overwrite=overwrite)
        except FileExistsError:
            return _collision_result(path)

    return PipelineResult(
        status=ProcessingStatus.OK,
        message="OK: artifacts created.",
        prompt_path=prompt_path,
        route_path=route_path,
        manifest_path=manifest_path,
        token_count=token_count,
    )


def _replace_private_spans(
    entities: list[DetectedEntity], private_values: list[DetectedEntity]
) -> list[DetectedEntity] | None:
    """Replace contained findings, refusing overlaps that cross a private value."""
    remaining = iter(entities)
    current = next(remaining, None)
    merged = []
    for value in private_values:
        while current is not None and current.end <= value.start:
            merged.append(current)
            current = next(remaining, None)
        while current is not None and current.start < value.end:
            if (
                current.start < value.start
                or current.end > value.end
                or (
                    current.source == "context"
                    and current.entity_type != value.entity_type
                )
            ):
                return None
            current = next(remaining, None)
        merged.append(value)
    if current is not None:
        merged.append(current)
    merged.extend(remaining)
    return merged


def _protect_text(
    text: str, detector_cfg: DetectorConfig, routing_cfg: RoutingConfig
) -> ProtectedContent | PipelineResult:
    # --- Детектор ---
    blocked_types = frozenset(routing_cfg.block_unconditionally)
    allowed_types = frozenset(routing_cfg.tokenize_types)
    private_values = private_value_findings(text)
    financial_validation = None
    financial_overlap = None
    if detector_cfg.financial_identifiers:
        financial_validation = FinancialValidation.inspect(text)
    if detector_cfg.financial_identifiers or has_private_document_context(text):
        # Record blocked candidates before a whole DOCUMENT value can cover
        # them during overlap resolution.
        financial_overlap = FinancialOverlap(blocked_types)
    model_spans: set[tuple[int, int, str]] = set()
    supplemental: dict[tuple[int, int, str], float] = {}
    if private_values:
        # Validate the existing plan before a whole-value context token can
        # conceal a secret, a blocked finding, or an independent validation failure.
        entities, model_spans = detect_with_model_spans(
            text, detector_cfg, supplemental, financial_overlap=financial_overlap,
            include_private_values=False,
        )
    elif detector_cfg.ner_model_dir is None:
        if financial_overlap is None:
            entities = detect_entities(text, detector_cfg)
        else:
            entities = detect_entities(
                text, detector_cfg, financial_overlap=financial_overlap
            )
    else:
        if financial_overlap is None:
            entities, model_spans = detect_with_model_spans(
                text, detector_cfg, supplemental
            )
        else:
            entities, model_spans = detect_with_model_spans(
                text, detector_cfg, supplemental, financial_overlap=financial_overlap
            )

    # --- Жёсткая блокировка секретов (fail closed, ADR-11) ---
    secret_entities = [e for e in entities if e.secret_kind is not None]
    if secret_entities:
        summary = [
            {
                "type": e.entity_type.value,
                "secret_kind": e.secret_kind,
                "start": e.start,
            }
            for e in secret_entities
        ]
        return PipelineResult(
            status=ProcessingStatus.BLOCKED,
            message=(
                f"Found {len(secret_entities)} secret(s) in input. "
                "Processing aborted (fail closed)."
            ),
            findings_summary=summary,
        )

    # --- Блокировка по routing_cfg.block_unconditionally ---
    found_blocked = [e for e in entities if e.entity_type.value in blocked_types]
    if found_blocked:
        summary = [
            {"type": e.entity_type.value, "start": e.start}
            for e in found_blocked
        ]
        return PipelineResult(
            status=ProcessingStatus.BLOCKED,
            message=(
                f"Found {len(found_blocked)} entity(ies) of unconditionally "
                "blocked type(s). Processing aborted."
            ),
            findings_summary=summary,
        )

    if financial_overlap is not None and financial_overlap.has_blocked_candidate:
        return PipelineResult(
            status=ProcessingStatus.BLOCKED,
            message="An overlapping detection is blocked by policy.",
        )

    locations = [e for e in entities if e.entity_type == EntityType.LOC]
    if locations and EntityType.LOC not in allowed_types:
        return PipelineResult(
            status=ProcessingStatus.BLOCKED,
            message="Routing policy does not permit tokenization of LOC.",
        )
    if any(not 0 <= e.start < e.end <= len(text) for e in locations):
        return PipelineResult(
            status=ProcessingStatus.BLOCKED,
            message="Invalid LOC detection offsets. Processing aborted.",
        )

    if any(label in blocked_types for _, _, label in model_spans | supplemental.keys()):
        return PipelineResult(
            status=ProcessingStatus.BLOCKED,
            message="Local NER found an unconditionally blocked type.",
        )

    # --- Фильтрация: только разрешённые типы ---
    entities_to_tokenize = [e for e in entities if e.entity_type.value in allowed_types]

    if financial_overlap is not None and any(
        not covers_span(start, end, entities_to_tokenize)
        for start, end in financial_overlap.crossing
    ):
        return PipelineResult(
            status=ProcessingStatus.BLOCKED,
            message="An overlap would leave part of the text unprotected.",
        )

    for start, end, _ in sorted(model_spans):
        if not covers_span(start, end, entities_to_tokenize):
            return PipelineResult(
                status=ProcessingStatus.BLOCKED,
                message="Routing would leave a local NER detection unprotected.",
            )

    masks = (
        supplemental_masks(text, entities_to_tokenize, supplemental)
        if supplemental else []
    )
    strategy = PerDocumentStrategy(frozenset((mask.start, mask.end) for mask in masks))

    # --- Токенизатор ---
    tokenized_text, token_records = tokenize(
        text, entities_to_tokenize, strategy=strategy
    )

    # Preserve validation failures from the original protection plan.
    validation = validate(
        tokenized_text, financial_identifiers=detector_cfg.financial_identifiers
    )
    if masks and validation.status == ProcessingStatus.OK:
        if any(mask.entity_type.value not in allowed_types for mask in masks):
            return PipelineResult(
                status=ProcessingStatus.BLOCKED,
                message="Routing would leave a local NER detection unprotected.",
            )
        entities = sorted([*entities, *masks], key=lambda entity: entity.start)
        entities_to_tokenize = sorted(
            [*entities_to_tokenize, *masks], key=lambda entity: entity.start
        )
        tokenized_text, token_records = tokenize(
            text, entities_to_tokenize, strategy=strategy
        )
        validation = validate(
            tokenized_text, financial_identifiers=detector_cfg.financial_identifiers
        )

    if financial_validation is not None and not financial_validation.accepts(
        tokenized_text, token_records
    ):
        return PipelineResult(
            status=ProcessingStatus.BLOCKED,
            message="Financial field validation blocked preparation.",
        )

    if private_values and validation.status == ProcessingStatus.OK:
        if any(
            item.entity_type in blocked_types or item.entity_type not in allowed_types
            for item in private_values
        ):
            return PipelineResult(
                status=ProcessingStatus.BLOCKED,
                message="Routing policy does not allow the marked private value.",
            )
        protected_entities = _replace_private_spans(
            entities_to_tokenize, private_values
        )
        if protected_entities is None or any(
            has_conflicting_value_label(text[item.start:item.end], item.entity_type)
            for item in private_values
        ):
            return PipelineResult(
                status=ProcessingStatus.BLOCKED,
                message="Conflicting marks prevent protection of a private value.",
            )
        entities_to_tokenize = protected_entities
        tokenized_text, token_records = tokenize(
            text, entities_to_tokenize,
            strategy=PerDocumentStrategy(
                frozenset((item.start, item.end) for item in [*masks, *private_values])
            ),
        )
        validation = validate(
            tokenized_text, financial_identifiers=detector_cfg.financial_identifiers
        )
        if financial_validation is not None and not financial_validation.accepts(
            tokenized_text, token_records
        ):
            return PipelineResult(
                status=ProcessingStatus.BLOCKED,
                message="Financial field validation blocked preparation.",
            )

    if validation.status != ProcessingStatus.OK:
        findings_summary = _safe_findings_summary(validation.findings)
        status_word = validation.status.value
        if validation.findings:
            rules_hit = sorted({f.rule for f in validation.findings})
            msg = (
                f"Validation {status_word}: rules triggered: {rules_hit}. "
                "Check type and position in findings_summary "
                "(no original values disclosed)."
            )
        else:
            msg = f"Validation {status_word}."
        return PipelineResult(
            status=validation.status,
            message=msg,
            findings_summary=findings_summary,
        )

    # --- Манифест ---
    fp_to_value: dict[str, str] = {
        e.fingerprint: text[e.start : e.end]
        for e in entities_to_tokenize
        if e.entity_type not in FINANCIAL_TYPES
    }
    manifest_values = [
        text[slice(*r.source_span)]
        if r.entity_type in FINANCIAL_TYPES and r.source_span is not None
        else fp_to_value.get(r.fingerprint, "")
        for r in token_records
    ]
    return ProtectedContent(
        tokenized_text, token_records, manifest_values,
        len(entities) + len(private_values),
    )
