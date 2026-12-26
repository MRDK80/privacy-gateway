"""Точка входа CLI Allonym — Этапы Э1–Э8.

Публичный контракт:
    python -m allonym <command> [options]

Команды:
    detect      Диагностика сущностей (без шифрования)
    prepare     Подготовка текста: детекция, токенизация, шифрование (Э6)
    restore     Восстановление исходного текста из ответа LLM (Э7)
    key create  Создать Fernet-ключ в keyring (Э8)
    key status  Проверить наличие ключа (Э8)
    key rotate  Ротация ключа через MultiFernet (Э8)

Коды завершения (ADR-20, ADR-21, ADR-29, ADR-30):
    0  OK — артефакты созданы / текст восстановлен / ключ создан
    1  Непредвиденная ошибка
    2  PENDING — требуется ручное одобрение
    3  BLOCKED / ошибка входных данных / ошибка конфигурации / ошибка целостности
    4  Ошибка keystore (ключ не найден или небезопасный backend)
    5  Строгий отказ restore: LLM вернула неизвестный или искажённый токен

Адрес keystore не печатается. Ключ не выводится нигде в CLI.
"""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from contextvars import ContextVar
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import Any, cast

from allonym.artifact_signing import (
    STRUCTURED_ROUTE_FORMATS,
    read_signed_route,
    signing_profile,
)
from allonym.input_parser import read_input, read_structured_input
from allonym.json_document import DocumentError
from allonym.keystore import KeyNotFoundError, KeystoreError, get_key
from allonym.models import (
    ConfigurationError,
    InputError,
    ProcessingStatus,
    RestoreStrictError,
)
from allonym.pipeline import PipelineResult, prepare_pipeline
from allonym.routing import load_routing_config
from allonym.signing_keys import SigningRegistryError
from allonym.structured_document import (
    TABLE_FORMATS,
    DocumentFormat,
    StructuredFormat,
    parse_structured_source,
)

_DEFAULT_ENTITIES_CONFIG = Path("config.example") / "entities.yaml"
_JSON_SCHEMA_VERSION = "1.0"
_JSON_COMMANDS = frozenset(
    {"prepare", "restore", "key create", "key status", "key rotate"}
)
_JSON_ERROR_CODES = frozenset(
    {
        "invalid_arguments",
        "unsupported_command",
        "restore_output_required",
        "input_error",
        "configuration_error",
        "pending",
        "blocked",
        "output_error",
        "restore_error",
        "strict_restore_error",
        "key_exists",
        "key_not_found",
        "keystore_error",
        "internal_error",
    }
)


@dataclass(frozen=True)
class _MachineError:
    code: str
    public_type: str
    safe_message: str


_MACHINE_ERROR_SINK: ContextVar[list[_MachineError] | None] = ContextVar(
    "privacy_gateway_cli_machine_error_sink", default=None
)


def _record_machine_error(code: str, public_type: str, safe_message: str) -> None:
    """Record structured semantics only while the JSON adapter is active."""
    sink = _MACHINE_ERROR_SINK.get()
    if sink is not None:
        sink.append(_MachineError(code, public_type, safe_message))


def _emit_json_success(command: str, result: dict[str, Any]) -> None:
    payload = {
        "schema_version": _JSON_SCHEMA_VERSION,
        "ok": True,
        "command": command,
        "result": result,
    }
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def _emit_json_error(command: str, code: str, error_type: str, message: str) -> None:
    if code not in _JSON_ERROR_CODES:
        raise AssertionError(f"unregistered machine error code: {code}")
    payload = {
        "schema_version": _JSON_SCHEMA_VERSION,
        "ok": False,
        "command": command,
        "error": {"code": code, "type": error_type, "message": message},
    }
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def _json_command_identifier(argv: list[str]) -> str:
    if not argv:
        return "cli"
    if argv[0] == "key":
        if len(argv) > 1:
            candidate = f"key {argv[1]}"
            return candidate if candidate in _JSON_COMMANDS else "key"
        return "key"
    return argv[0] if argv[0] in _JSON_COMMANDS else "cli"


# ---------------------------------------------------------------------------
# Трансляция исключений в коды завершения (ADR-21)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _ExceptionRule:
    """Тип исключения → префикс сообщения stderr и код завершения."""

    exception_type: type[Exception]
    exit_code: int
    prefix: str
    machine_error: _MachineError


def _program_name() -> str:
    """Use only the two installed entry-point names in public CLI output."""
    return "pgw" if Path(sys.argv[0]).stem == "pgw" else "allonym"


def _human_error(exc: Exception) -> str:
    return str(exc).replace("'pgw key ", f"'{_program_name()} key ")


def _report_exception(
    exc: Exception,
    rules: tuple[_ExceptionRule, ...],
    *,
    default_prefix: str = "Unexpected error",
    default_code: int = 1,
    private: bool = False,
) -> int:
    """Напечатать `{prefix}: {exc}` в stderr и вернуть код завершения.

    Правила проверяются по порядку через isinstance, поэтому подклассы
    должны идти раньше базовых классов. Неизвестное исключение получает
    код 1 (ADR-21).

    Ветки с фиксированным безопасным текстом без `str(exc)` сюда не
    передаются: они остаются явными в командных функциях.
    """
    for rule in rules:
        if isinstance(exc, rule.exception_type):
            _record_machine_error(
                rule.machine_error.code,
                rule.machine_error.public_type,
                rule.machine_error.safe_message,
            )
            message = rule.machine_error.safe_message if private else _human_error(exc)
            print(f"{rule.prefix}: {message}", file=sys.stderr)
            return rule.exit_code
    _record_machine_error("internal_error", "internal_error", "Internal error.")
    message = "Image preparation failed." if private else _human_error(exc)
    print(f"{default_prefix}: {message}", file=sys.stderr)
    return default_code


# Правила для типов, доступных на уровне модуля. Правила для типов,
# импортируемых лениво (restore, keystore), строятся в самих командах.
_INPUT_RULES: tuple[_ExceptionRule, ...] = (
    _ExceptionRule(
        InputError,
        3,
        "Read error",
        _MachineError("input_error", "input_error", "Could not read input data."),
    ),
)
_LLM_INPUT_RULES: tuple[_ExceptionRule, ...] = (
    _ExceptionRule(
        InputError,
        3,
        "Cannot read LLM response",
        _MachineError("input_error", "input_error", "Could not read input data."),
    ),
)
_CONFIG_RULES: tuple[_ExceptionRule, ...] = (
    _ExceptionRule(
        ConfigurationError,
        3,
        "Configuration error",
        _MachineError(
            "configuration_error", "configuration_error", "Invalid configuration."
        ),
    ),
)
_KEYSTORE_RULES: tuple[_ExceptionRule, ...] = (
    _ExceptionRule(
        SigningRegistryError,
        3,
        "Configuration error",
        _MachineError(
            "configuration_error", "configuration_error", "Invalid configuration."
        ),
    ),
    _ExceptionRule(
        KeyNotFoundError,
        4,
        "Key-store error",
        _MachineError("key_not_found", "keystore_error", "Key not found."),
    ),
    _ExceptionRule(
        KeystoreError,
        4,
        "Key-store error",
        _MachineError(
            "keystore_error",
            "keystore_error",
            "Key-store operation failed.",
        ),
    ),
)
# Отказ записи результата restore — ожидаемый операционный отказ
# окружения и даёт код 3 (#28, ADR-31). Правила не объединяются:
# prefixes stderr различаются и сохраняются побайтово.
_RESTORE_WRITE_RULES: tuple[_ExceptionRule, ...] = (
    _ExceptionRule(
        FileExistsError,
        3,
        "Error",
        _MachineError("output_error", "output_error", "Could not write the result."),
    ),
    _ExceptionRule(
        ConfigurationError,
        3,
        "Write error",
        _MachineError("output_error", "output_error", "Could not write the result."),
    ),
)


def _add_prepare_paths(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--out",
        metavar="DIRECTORY",
        default=None,
        help="Output directory for the protected prompt and signed artifacts.",
    )
    parser.add_argument(
        "--routing",
        metavar="ROUTING_YAML",
        default=None,
        help="Path to the routing YAML configuration.",
    )
    parser.add_argument(
        "--config",
        metavar="ENTITIES_CONFIG",
        default=None,
        help=("Path to detector entities.yaml. Default: config.example/entities.yaml."),
    )


def _build_parser(*, program: str | None = None) -> argparse.ArgumentParser:
    program = _program_name() if program is None else program
    parser = argparse.ArgumentParser(
        prog=program,
        description="Allonym: local text preparation for an LLM.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # --- doctor ---
    from allonym.doctor import configure_parser

    doctor_parser = sub.add_parser("doctor", help="Check the base installation.")
    configure_parser(doctor_parser)

    # --- detect ---
    detect_parser = sub.add_parser(
        "detect", help="Diagnostic entity detection without encryption."
    )
    detect_parser.add_argument(
        "file",
        metavar="FILE",
        help="File path, or '-' for stdin.",
    )
    detect_parser.add_argument(
        "--encoding",
        metavar="ENC",
        default=None,
        help="Input encoding (utf-8, cp1251, etc.).",
    )
    detect_parser.add_argument(
        "--config",
        metavar="ENTITIES_CONFIG",
        default=None,
        help="Path to the detector entities.yaml configuration.",
    )

    # --- prepare ---
    prepare_parser = sub.add_parser(
        "prepare",
        help="Prepare text: tokenize, encrypt and write artifacts.",
    )
    prepare_parser.add_argument(
        "file",
        metavar="FILE",
        help="File path, or '-' for stdin.",
    )
    _add_prepare_paths(prepare_parser)
    prepare_parser.add_argument(
        "--input-format",
        metavar="FORMAT",
        choices=("text", "json", "yaml", "csv", "tsv"),
        default="text",
        help="Input format. Structured input requires UTF-8 without a BOM.",
    )
    prepare_parser.add_argument(
        "--encoding",
        metavar="ENC",
        default=None,
        help="Input file encoding.",
    )
    prepare_parser.add_argument(
        "--overwrite",
        action="store_true",
        default=False,
        help="Overwrite existing artifacts.",
    )

    image_parser = sub.add_parser(
        "prepare-image", help="Review local image OCR and prepare protected text.",
    )
    image_parser.add_argument("file", metavar="FILE", help="Local PNG or JPEG file.")
    _add_prepare_paths(image_parser)
    image_parser.add_argument(
        "--ocr-config", required=True, metavar="FILE",
        help="Pinned local OCR configuration.",
    )
    image_parser.add_argument(
        "--image-format", choices=("png", "jpeg"), metavar="FORMAT",
        help="Optional declaration that must match the image container.",
    )
    image_parser.add_argument(
        "--overwrite", action="store_true", help="Overwrite existing artifacts.",
    )
    image_parser.set_defaults(input_format="text")

    # --- restore ---
    restore_parser = sub.add_parser(
        "restore",
        help="Restore original values in an LLM response.",
    )
    restore_parser.add_argument(
        "file",
        metavar="FILE",
        help="LLM response file path, or '-' for stdin.",
    )
    restore_parser.add_argument(
        "--route",
        metavar="ROUTE_JSON",
        required=True,
        help="Path to route.json from the corresponding prepare run.",
    )
    restore_parser.add_argument(
        "--out",
        metavar="FILE",
        default=None,
        help="Result file path. If omitted, write to stdout.",
    )
    restore_parser.add_argument(
        "--overwrite",
        action="store_true",
        default=False,
        help="Overwrite an existing result file.",
    )
    restore_parser.add_argument(
        "--manifest",
        metavar="MANIFEST_JSON",
        default=None,
        help=(
            "Explicit manifest.json path. The default is resolved "
            "relative to the route.json directory (ADR-15)."
        ),
    )
    restore_parser.add_argument(
        "--lenient",
        action="store_true",
        default=False,
        help=(
            "Lenient mode: unknown or malformed tokens produce warnings "
            "instead of errors. Strict mode is the default (ADR-16)."
        ),
    )

    for command in (prepare_parser, restore_parser, image_parser):
        command.add_argument(
            "--signing-profile",
            metavar="DIRECTORY",
            type=Path,
            help="Trusted signing profile directory outside the artifact workspace.",
        )
    restore_parser.add_argument(
        "--legacy-unsigned",
        action="store_true",
        help="Explicitly restore an unsigned 1.x archive of trusted provenance.",
    )

    # --- key ---
    key_parser = sub.add_parser(
        "key",
        help="Manage the Fernet key in the system keyring.",
    )
    key_sub = key_parser.add_subparsers(dest="key_command", required=True)

    # key create
    key_create = key_sub.add_parser(
        "create",
        help="Create a new Fernet key in the system keyring.",
    )
    key_create.add_argument(
        "--force",
        action="store_true",
        default=False,
        help=(
            "Overwrite the existing key. WARNING: all previously created "
            "manifests will become unreadable. To rotate instead, use "
            f"'{program} key rotate'."
        ),
    )

    # key status
    key_sub.add_parser(
        "status",
        help="Check key presence without printing its value.",
    )

    # key rotate
    key_sub.add_parser(
        "rotate",
        help=(
            "Rotate the key: activate a new key and retain the previous "
            "one for manifest reads."
        ),
    )

    return parser


def _entity_to_cli_dict(entity: Any) -> dict[str, Any]:
    """Сериализовать DetectedEntity в CLI-формат.

    CLI-контракт использует ключ "type" (а не "entity_type" из to_dict()).
    """
    d: dict[str, Any] = entity.to_dict()
    d["type"] = d.pop("entity_type")
    return d


def _cmd_detect(args: argparse.Namespace) -> int:
    """Обработка команды detect."""
    from allonym.detector import detect_entities, load_config

    try:
        input_text = (
            read_input(args.file, encoding=args.encoding)
            if args.encoding
            else read_input(args.file)
        )
    except InputError as exc:
        return _report_exception(exc, _INPUT_RULES)

    config_path = Path(args.config) if args.config else _DEFAULT_ENTITIES_CONFIG
    try:
        cfg = load_config(config_path)
        entities = detect_entities(input_text.text, cfg)
    except ConfigurationError as exc:
        return _report_exception(exc, _CONFIG_RULES)

    result: dict[str, Any] = {
        "source": input_text.source.value,
        "encoding": input_text.encoding,
        "entity_count": len(entities),
        "entities": [_entity_to_cli_dict(e) for e in entities],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _cmd_prepare(args: argparse.Namespace) -> int:
    """Обработка команды prepare."""
    document_format: DocumentFormat = args.input_format
    try:
        if document_format != "text":
            if args.encoding and args.encoding.lower().replace("_", "-") != "utf-8":
                raise InputError(f"{document_format.upper()} input must use UTF-8.")
            input_text = read_structured_input(args.file, document_format)
            parse_structured_source(input_text.text, document_format)
        else:
            input_text = (
                read_input(args.file, encoding=args.encoding)
                if args.encoding
                else read_input(args.file)
            )
    except DocumentError as exc:
        return _report_exception(InputError(str(exc)), _INPUT_RULES)
    except InputError as exc:
        return _report_exception(exc, _INPUT_RULES)

    source_ref = input_text.path.name if input_text.path else "stdin"
    return _prepare_document(args, input_text.text, source_ref, document_format)


def _cmd_prepare_image(args: argparse.Namespace) -> int:
    from allonym.image_intake import ImageFormat, ImageInputError
    from allonym.image_ocr import load_ocr_config, review_image
    from allonym.image_review_dialog import confirm_image_review

    try:
        config = load_ocr_config(Path(args.ocr_config))
        image_format = ImageFormat(args.image_format) if args.image_format else None
        text = review_image(
            Path(args.file), config, confirm_image_review, declared_format=image_format,
        )
    except ImageInputError as exc:
        # ImageInputError messages are fixed by the adapter.
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 3
    return _prepare_document(args, text, "image", "text", private=True)


def _prepare_document(
    args: argparse.Namespace,
    text: str,
    source_ref: str,
    document_format: DocumentFormat,
    *,
    private: bool = False,
) -> int:
    routing_path = Path(args.routing) if args.routing else None
    try:
        routing_cfg = load_routing_config(routing_path)
    except ConfigurationError as exc:
        return _report_exception(exc, _CONFIG_RULES, private=private)

    if args.out:
        routing_cfg.output_dir = args.out
    out_dir = Path(routing_cfg.output_dir)
    overwrite: bool = args.overwrite or routing_cfg.overwrite

    entities_config_path = Path(args.config) if args.config else None

    try:
        signing_profile(args.signing_profile, out_dir)
    except SigningRegistryError as exc:
        return _report_exception(exc, _KEYSTORE_RULES, private=private)
    try:
        key = get_key()
    except KeystoreError as exc:
        return _report_exception(exc, _KEYSTORE_RULES, private=private)
    except Exception:
        return _report_exception(
            KeystoreError("Fernet keyring is unavailable."), _KEYSTORE_RULES,
            private=private,
        )

    try:
        result: PipelineResult = prepare_pipeline(
            text=text,
            source_ref=source_ref,
            routing_cfg=routing_cfg,
            key=key,
            out_dir=out_dir,
            overwrite=overwrite,
            entities_config_path=entities_config_path,
            signing_profile_dir=args.signing_profile,
            document_format=document_format,
        )
    except Exception as exc:  # noqa: BLE001
        return _report_exception(
            exc, _INPUT_RULES + _CONFIG_RULES + _KEYSTORE_RULES, private=private,
        )

    if result.status == ProcessingStatus.OK:
        if private:
            print("OK: Review the full protected text locally before sending.")
            return 0
        print(
            f"OK: {result.prompt_path} / "
            f"{result.route_path} / {result.manifest_path}"
        )
        return 0
    elif result.status == ProcessingStatus.PENDING:
        _record_machine_error(
            "pending", "processing_state", "Manual approval is required."
        )
        message = "Manual review is required." if private else result.message
        print(f"PENDING: {message}", file=sys.stderr)
        return 2
    else:  # BLOCKED
        _record_machine_error(
            "blocked", "processing_state", "Processing was blocked by policy."
        )
        message = "Text preparation was refused." if private else result.message
        print(f"BLOCKED: {message}", file=sys.stderr)
        return 3


def _signed_response_format(
    route_path: Path, profile_dir: Path | None, legacy_unsigned: bool
) -> StructuredFormat | None:
    if legacy_unsigned:
        return None
    try:
        keys = signing_profile(profile_dir, route_path.parent)
        route = read_signed_route(keys, route_path)
    except (ConfigurationError, SigningRegistryError):
        return None
    return STRUCTURED_ROUTE_FORMATS.get(route["format_version"])


def _cmd_restore(args: argparse.Namespace) -> int:
    """Обработка команды restore."""
    from allonym.restore import RestoreError, restore_text, write_restored

    response_formats: dict[str, StructuredFormat] = {
        ".json": "json", ".yaml": "yaml", ".yml": "yaml", ".csv": "csv", ".tsv": "tsv",
    }
    response_format = response_formats.get(Path(args.file).suffix.lower())
    route_path = Path(args.route)
    manifest_override = Path(args.manifest) if args.manifest else None
    strict = not args.lenient

    # Порядок правил повторяет прежнюю лестницу except: строгий отказ по
    # токенам (5) проверяется раньше общей ошибки восстановления (3).
    restore_rules: tuple[_ExceptionRule, ...] = (
        *_LLM_INPUT_RULES,
        *_CONFIG_RULES,
        *_KEYSTORE_RULES,
        _ExceptionRule(
            RestoreStrictError,
            5,
            "Strict token rejection",
            _MachineError(
                "strict_restore_error",
                "restore_error",
                "Strict restoration was rejected.",
            ),
        ),
        _ExceptionRule(
            RestoreError,
            3,
            "Restore error",
            _MachineError("restore_error", "restore_error", "Restoration failed."),
        ),
    )

    try:
        input_text = (
            read_structured_input(args.file, response_format)
            if response_format else read_input(args.file)
        )
    except (DocumentError, InputError) as exc:
        # Classify structured input failures only after verifying the route.
        signed_format = _signed_response_format(
            route_path, args.signing_profile, args.legacy_unsigned
        )
        if signed_format is not None and response_format in (None, signed_format):
            return _report_exception(
                RestoreError(f"Could not read the {signed_format.upper()} response."),
                restore_rules,
            )
        error = (
            exc if isinstance(exc, InputError) else InputError("Invalid input data.")
        )
        return _report_exception(error, _LLM_INPUT_RULES)

    try:
        result = restore_text(
            llm_response=input_text.text,
            route_path=route_path,
            manifest_path_override=manifest_override,
            strict=strict,
            signing_profile_dir=args.signing_profile,
            legacy_unsigned=args.legacy_unsigned,
            response_had_bom=input_text.encoding == "utf-8-sig",
            response_format=response_format,
        )
    except Exception as exc:  # noqa: BLE001
        return _report_exception(exc, restore_rules)

    for warning in result.warnings:
        print(f"WARNING: {warning}", file=sys.stderr)

    report_lines = [
        (
            f"Restored: {result.tokens_found_count}/"
            f"{result.tokens_expected_count} tokens"
        ),
    ]
    if result.tokens_missing_count:
        report_lines.append(
            f"  Missing from response: {result.tokens_missing_count} "
            f"({sorted(result.tokens_missing)})"
        )
    if result.tokens_unknown_count:
        report_lines.append(
            f"  Unknown tokens: {result.tokens_unknown_count}"
            + (f" ({sorted(result.tokens_unknown)})" if result.tokens_unknown else "")
        )
    if result.tokens_malformed_count:
        report_lines.append(
            f"  Malformed candidates: {result.tokens_malformed_count}"
            + (f" ({result.tokens_malformed})" if result.tokens_malformed else "")
        )
    if result.tokens_duplicated:
        report_lines.append(
            f"  Duplicate tokens: {len(result.tokens_duplicated)} "
            f"({sorted(result.tokens_duplicated)})"
        )
    for line in report_lines:
        print(line, file=sys.stderr)

    assert result.restored_text is not None
    if args.out:
        out_path = Path(args.out)
        try:
            write_restored(result.restored_text, out_path, overwrite=args.overwrite)
        except (FileExistsError, ConfigurationError) as exc:
            return _report_exception(exc, _RESTORE_WRITE_RULES)
        print(f"OK: {out_path}")
    elif result.document_format in TABLE_FORMATS and hasattr(sys.stdout, "buffer"):
        # A Windows text stream would translate LF inside canonical table output.
        sys.stdout.buffer.write(result.restored_text.encode("utf-8"))
    else:
        print(result.restored_text, end="")

    return 0


def _cmd_key_create(args: argparse.Namespace) -> int:
    """Обработка команды key create."""
    from allonym.keystore import KeyExistsError, KeystoreError, create_key

    rules: tuple[_ExceptionRule, ...] = (
        _ExceptionRule(
            KeystoreError,
            4,
            "Key-store error",
            _MachineError(
                "keystore_error",
                "keystore_error",
                "Key-store operation failed.",
            ),
        ),
    )

    try:
        create_key(force=args.force)
    except KeyExistsError:
        _record_machine_error("key_exists", "keystore_error", "Key already exists.")
        # Фиксированное безопасное сообщение без str(exc).
        print(
            (
                "Key already exists. Use --force to overwrite it (WARNING: "
                "all existing manifests will become unreadable). To rotate "
                f"instead, use '{_program_name()} key rotate'."
            ),
            file=sys.stderr,
        )
        return 3
    except Exception as exc:  # noqa: BLE001
        return _report_exception(exc, rules)

    print("Key created successfully.")
    return 0


def _cmd_key_status(_args: argparse.Namespace) -> int:
    """Обработка команды key status."""
    from allonym.keystore import KeystoreError, key_exists

    rules: tuple[_ExceptionRule, ...] = (
        _ExceptionRule(
            KeystoreError,
            4,
            "Key-store error",
            _MachineError(
                "keystore_error",
                "keystore_error",
                "Key-store operation failed.",
            ),
        ),
    )

    try:
        exists = key_exists()
    except Exception as exc:  # noqa: BLE001
        return _report_exception(exc, rules)

    if exists:
        print("Key is present in the system keyring.")
    else:
        _record_machine_error("key_not_found", "keystore_error", "Key not found.")
        print(f"Key not found. Run '{_program_name()} key create'.", file=sys.stderr)
        return 3
    return 0


def _cmd_key_rotate(_args: argparse.Namespace) -> int:
    """Обработка команды key rotate."""
    from allonym.keystore import KeyNotFoundError, KeystoreError, rotate_key

    # KeyNotFoundError — подкласс KeystoreError, поэтому идёт первым.
    rules: tuple[_ExceptionRule, ...] = (
        _ExceptionRule(
            KeyNotFoundError,
            4,
            f"Key not found. Run '{_program_name()} key create' first. Details",
            _MachineError("key_not_found", "keystore_error", "Key not found."),
        ),
        _ExceptionRule(
            KeystoreError,
            4,
            "Key-store error",
            _MachineError(
                "keystore_error",
                "keystore_error",
                "Key-store operation failed.",
            ),
        ),
    )

    try:
        rotate_key()
    except Exception as exc:  # noqa: BLE001
        return _report_exception(exc, rules)

    print(
        "Rotation completed. The new key is active. The previous key "
        "is retained to read manifests from the previous generation."
    )
    return 0


# ---------------------------------------------------------------------------
# Машиночитаемая интроспекция CLI-контракта (#151, ADR-151)
# ---------------------------------------------------------------------------

_DESCRIBE_FLAG = "--describe"
_CLI_CATALOG_SCHEMA_VERSION = "1.0"
_CLI_CATALOG_KIND = "cli_catalog"

_EXIT_CODE_REGISTRY: tuple[tuple[int, str], ...] = (
    (0, "success"),
    (1, "unexpected_error"),
    (2, "pending"),
    (3, "usage_input_config_integrity_or_blocked"),
    (4, "keystore_error"),
    (5, "strict_restore_rejection"),
)

_SIDE_EFFECT_VALUES: tuple[str, ...] = (
    "reads_artifacts",
    "reads_config",
    "reads_input",
    "reads_keyring",
    "writes_artifacts",
    "writes_keyring",
    "writes_output",
)

_METAVAR_TYPES: dict[str, str] = {
    "FILE": "path",
    "DIRECTORY": "path",
    "ROUTE_JSON": "path",
    "MANIFEST_JSON": "path",
    "ROUTING_YAML": "path",
    "ENTITIES_CONFIG": "path",
    "ENC": "string",
    "FORMAT": "string",
}

_CLI_LEVEL_MACHINE_ERROR_CODES: tuple[str, ...] = (
    "invalid_arguments",
    "unsupported_command",
)

# Usage error argparse — общая семантика каждой конечной команды: process exit
# code 3 (ADR-29, ADR-30) и machine code invalid_arguments в JSON-режиме.
# Эти значения выводятся автоматически и не дублируются в _COMMAND_FACTS.
_USAGE_EXIT_CODE = 3
_USAGE_MACHINE_ERROR_CODE = "invalid_arguments"


@dataclass(frozen=True)
class _GlobalControl:
    """Global pre-parser control, невидимый для argparse."""

    option_string: str
    kind: str
    position: str
    summary: str


_GLOBAL_CONTROLS: tuple[_GlobalControl, ...] = (
    _GlobalControl(
        "--describe",
        "introspection",
        "only_argument",
        "Print the machine-readable CLI contract catalog.",
    ),
    _GlobalControl(
        "--json",
        "output_mode",
        "before_command",
        "Enable JSON output for supported operational commands.",
    ),
)


@dataclass(frozen=True)
class _CommandFacts:
    """Семантика, которую argparse не выражает."""

    side_effects: tuple[str, ...]
    exit_codes: tuple[int, ...]
    machine_error_codes: tuple[str, ...]
    json_mode_requires: tuple[str, ...] = ()


_COMMAND_FACTS: dict[str, _CommandFacts] = {
    "doctor": _CommandFacts(
        side_effects=("reads_config", "reads_keyring"),
        exit_codes=(0, 1, 3),
        machine_error_codes=(),
    ),
    "detect": _CommandFacts(
        side_effects=("reads_config", "reads_input"),
        exit_codes=(0, 1, 3),
        machine_error_codes=(),
    ),
    "prepare": _CommandFacts(
        side_effects=(
            "reads_config",
            "reads_input",
            "reads_keyring",
            "writes_artifacts",
        ),
        exit_codes=(0, 1, 2, 3, 4),
        machine_error_codes=(
            "blocked",
            "configuration_error",
            "input_error",
            "internal_error",
            "key_not_found",
            "keystore_error",
            "pending",
        ),
    ),
    "prepare-image": _CommandFacts(
        side_effects=(
            "reads_config", "reads_input", "reads_keyring", "writes_artifacts",
        ),
        exit_codes=(0, 1, 2, 3, 4),
        machine_error_codes=(),
    ),
    "restore": _CommandFacts(
        side_effects=(
            "reads_artifacts",
            "reads_config",
            "reads_input",
            "reads_keyring",
            "writes_output",
        ),
        exit_codes=(0, 1, 3, 4, 5),
        machine_error_codes=(
            "configuration_error",
            "input_error",
            "internal_error",
            "key_not_found",
            "keystore_error",
            "output_error",
            "restore_error",
            "restore_output_required",
            "strict_restore_error",
        ),
        json_mode_requires=("--out",),
    ),
    "key create": _CommandFacts(
        side_effects=("reads_keyring", "writes_keyring"),
        exit_codes=(0, 1, 3, 4),
        machine_error_codes=(
            "internal_error",
            "key_exists",
            "keystore_error",
        ),
    ),
    "key status": _CommandFacts(
        side_effects=("reads_keyring",),
        exit_codes=(0, 1, 3, 4),
        machine_error_codes=(
            "internal_error",
            "key_not_found",
            "keystore_error",
        ),
    ),
    "key rotate": _CommandFacts(
        side_effects=("reads_keyring", "writes_keyring"),
        exit_codes=(0, 1, 4),
        machine_error_codes=(
            "internal_error",
            "key_not_found",
            "keystore_error",
        ),
    ),
}


def _parser_actions(parser: argparse.ArgumentParser) -> list[argparse.Action]:
    """Список actions parser без зависимости от публичного API argparse."""
    return cast(list[argparse.Action], getattr(parser, "_actions"))


def _subcommands(
    parser: argparse.ArgumentParser,
) -> tuple[dict[str, argparse.ArgumentParser], dict[str, str]]:
    """Вернуть (имя -> subparser, имя -> summary) одного уровня."""
    parsers: dict[str, argparse.ArgumentParser] = {}
    summaries: dict[str, str] = {}
    for action in _parser_actions(parser):
        choices = getattr(action, "choices", None)
        if not isinstance(choices, dict):
            continue
        for name, sub in choices.items():
            if isinstance(name, str) and isinstance(sub, argparse.ArgumentParser):
                parsers[name] = sub
        pseudo_actions = cast(
            list[argparse.Action], getattr(action, "_choices_actions", [])
        )
        for pseudo in pseudo_actions:
            summaries[str(pseudo.dest)] = str(pseudo.help or "")
    return parsers, summaries


def _public_arguments(parser: argparse.ArgumentParser) -> list[argparse.Action]:
    """Actions команды без -h/--help и без subparsers action."""
    result: list[argparse.Action] = []
    for action in _parser_actions(parser):
        if isinstance(getattr(action, "choices", None), dict):
            continue
        if action.dest == "help":
            continue
        result.append(action)
    return result


def _describe_argument(action: argparse.Action) -> dict[str, Any]:
    """Сериализовать один argparse action в стабильную форму каталога."""
    option_strings = list(action.option_strings)
    positional = not option_strings
    if action.nargs == 0:
        argument_type = "boolean"
        cardinality = "flag"
    else:
        metavar = action.metavar if isinstance(action.metavar, str) else None
        if metavar is None or metavar not in _METAVAR_TYPES:
            raise AssertionError(f"no machine type for parameter {action.dest!r}")
        argument_type = _METAVAR_TYPES[metavar]
        cardinality = "one"
    raw_default = action.default
    safe_default: Any = raw_default if isinstance(raw_default, bool) else None
    choices = action.choices
    return {
        "name": str(action.dest),
        "kind": "positional" if positional else "option",
        "option_strings": option_strings,
        "required": positional or bool(action.required),
        "type": argument_type,
        "cardinality": cardinality,
        "choices": (
            sorted(str(item) for item in choices) if choices is not None else None
        ),
        "default": safe_default,
        "summary": str(action.help or ""),
    }


def _describe_command(
    command_id: str,
    path: list[str],
    parser: argparse.ArgumentParser,
    summary: str,
) -> dict[str, Any]:
    """Собрать запись каталога для одной конечной команды."""
    facts = _COMMAND_FACTS[command_id]
    json_supported = command_id in _JSON_COMMANDS
    exit_codes = sorted(set(facts.exit_codes) | {_USAGE_EXIT_CODE})
    machine_codes = set(facts.machine_error_codes)
    if json_supported:
        machine_codes.add(_USAGE_MACHINE_ERROR_CODE)
    machine_error_codes = sorted(machine_codes)
    return {
        "id": command_id,
        "path": path,
        "summary": summary,
        "arguments": [
            _describe_argument(action) for action in _public_arguments(parser)
        ],
        "output_formats": ["human", "json"] if json_supported else ["human"],
        "json_mode_requires": list(facts.json_mode_requires),
        "exit_codes": exit_codes,
        "machine_error_codes": machine_error_codes,
        "side_effects": list(facts.side_effects),
    }


def _build_catalog() -> dict[str, Any]:
    """Построить каталог из фактического parser и typed registry."""
    # Keep machine contract text canonical across both entry points.
    parser = _build_parser(program="allonym")
    top_parsers, top_summaries = _subcommands(parser)
    commands: list[dict[str, Any]] = []
    for name in sorted(top_parsers):
        child_parsers, child_summaries = _subcommands(top_parsers[name])
        if child_parsers:
            for child in sorted(child_parsers):
                commands.append(
                    _describe_command(
                        f"{name} {child}",
                        [name, child],
                        child_parsers[child],
                        child_summaries.get(child, ""),
                    )
                )
            continue
        commands.append(
            _describe_command(
                name,
                [name],
                top_parsers[name],
                top_summaries.get(name, ""),
            )
        )
    return {
        "schema_version": _CLI_CATALOG_SCHEMA_VERSION,
        "kind": _CLI_CATALOG_KIND,
        "program": _program_name(),
        "operational_json_schema_version": _JSON_SCHEMA_VERSION,
        "global_controls": [
            {
                "option_string": control.option_string,
                "kind": control.kind,
                "position": control.position,
                "summary": control.summary,
            }
            for control in _GLOBAL_CONTROLS
        ],
        "exit_codes": [
            {"code": code, "meaning": meaning}
            for code, meaning in _EXIT_CODE_REGISTRY
        ],
        "machine_error_codes": sorted(_JSON_ERROR_CODES),
        "cli_level_machine_error_codes": sorted(_CLI_LEVEL_MACHINE_ERROR_CODES),
        "side_effect_values": list(_SIDE_EFFECT_VALUES),
        "commands": commands,
    }


def _run_describe(argv: list[str]) -> int:
    """Напечатать каталог. Побочные эффекты отсутствуют (ADR-151)."""
    if argv != [_DESCRIBE_FLAG]:
        print(
            f"{_DESCRIBE_FLAG} does not accept additional arguments.",
            file=sys.stderr,
        )
        return 3
    print(json.dumps(_build_catalog(), ensure_ascii=False, indent=2))
    return 0


def _parse_args(parser: argparse.ArgumentParser) -> argparse.Namespace:
    """Разобрать argv; JSON-флаг допустим только перед командой."""
    argv = sys.argv[1:]
    json_mode = bool(argv and argv[0] == "--json")
    parse_argv = argv[1:] if json_mode else argv
    image_mode = bool(parse_argv and parse_argv[0] == "prepare-image")
    try:
        if json_mode or image_mode:
            with redirect_stderr(StringIO()):
                args = parser.parse_args(parse_argv)
        else:
            args = parser.parse_args(parse_argv)
    except SystemExit as exc:
        if exc.code == 2:
            if json_mode:
                _emit_json_error(
                    _json_command_identifier(parse_argv),
                    "invalid_arguments",
                    "usage_error",
                    "Invalid command-line arguments.",
                )
            elif image_mode:
                print("Invalid prepare-image arguments. See --help.", file=sys.stderr)
            raise SystemExit(3) from None
        raise
    args.json = json_mode
    return args


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "detect":
        return _cmd_detect(args)
    if args.command == "prepare":
        return _cmd_prepare(args)
    if args.command == "prepare-image":
        return _cmd_prepare_image(args)
    if args.command == "restore":
        return _cmd_restore(args)
    if args.command == "key":
        if args.key_command == "create":
            return _cmd_key_create(args)
        if args.key_command == "status":
            return _cmd_key_status(args)
        if args.key_command == "rotate":
            return _cmd_key_rotate(args)
        raise AssertionError(f"unrecognized key subcommand: {args.key_command!r}")
    raise AssertionError(f"unrecognized command: {args.command!r}")


def _json_success_result(command: str, args: argparse.Namespace) -> dict[str, Any]:
    if command == "prepare":
        return {"status": "ok"}
    if command == "restore":
        return {"status": "ok", "output_path": str(args.out)}
    if command == "key create":
        return {"created": True}
    if command == "key status":
        return {"present": True}
    if command == "key rotate":
        return {"rotated": True}
    raise AssertionError(f"JSON is not supported for {command!r}")


def _run_json_command(args: argparse.Namespace) -> int:
    command = (
        f"key {args.key_command}" if args.command == "key" else str(args.command)
    )
    if command not in _JSON_COMMANDS:
        _emit_json_error(
            "cli",
            "unsupported_command",
            "usage_error",
            "This command does not support JSON output.",
        )
        return 3
    if command == "restore" and not args.out:
        _emit_json_error(
            command,
            "restore_output_required",
            "usage_error",
            "JSON restore requires --out.",
        )
        return 3

    captured_stdout = StringIO()
    captured_stderr = StringIO()
    machine_errors: list[_MachineError] = []
    sink_token = _MACHINE_ERROR_SINK.set(machine_errors)
    try:
        try:
            with redirect_stdout(captured_stdout), redirect_stderr(captured_stderr):
                exit_code = _dispatch(args)
        except Exception:  # noqa: BLE001
            _emit_json_error(
                command,
                "internal_error",
                "internal_error",
                "Internal error.",
            )
            return 1
    finally:
        _MACHINE_ERROR_SINK.reset(sink_token)

    if exit_code == 0:
        _emit_json_success(command, _json_success_result(command, args))
        return 0

    if len(machine_errors) != 1:
        _emit_json_error(
            command,
            "internal_error",
            "internal_error",
            "Internal error.",
        )
        return 1

    machine_error = machine_errors[0]
    _emit_json_error(
        command,
        machine_error.code,
        machine_error.public_type,
        machine_error.safe_message,
    )
    return exit_code


def main() -> None:
    """Точка входа CLI с явным opt-in JSON-режимом."""
    argv = sys.argv[1:]
    if argv and argv[0] == "doctor":
        from allonym.doctor import main as doctor_main

        sys.exit(doctor_main(argv[1:]))
    if argv and argv[0] == _DESCRIBE_FLAG:
        sys.exit(_run_describe(argv))
    parser = _build_parser()
    args = _parse_args(parser)
    if args.json:
        sys.exit(_run_json_command(args))
    sys.exit(_dispatch(args))
