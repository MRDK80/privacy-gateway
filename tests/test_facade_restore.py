"""Тесты библиотечного восстановления текста — issue #14.

Проверяют ``PrivacyGateway.restore``: round-trip, строгий режим, проверку
целостности до возврата открытого текста и трансляцию внутренних ошибок
в публичные. Реальный keyring не задействован.

Данные — только синтетика.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest

from allonym.crypto import generate_key
from allonym.exceptions import (
    ConfigurationError,
    IntegrityError,
    KeyStoreError,
    PrivacyGatewayError,
    RestoreError,
    StrictTokenError,
)
from allonym.facade import (
    GatewayConfig,
    PreparedPayload,
    PrivacyGateway,
)
from allonym.keystore import KeyNotFoundError

SYNTH_EMAIL = "user@example.com"  # pragma: allowlist secret
SYNTH_IP = "192.0.2.10"
SYNTH_PHONE = "+7 900 000-00-00"
SYNTH_TEXT = f"Свяжитесь: {SYNTH_EMAIL}, сервер {SYNTH_IP}\n"
SYNTH_MULTI = f"{SYNTH_EMAIL}, {SYNTH_IP}, {SYNTH_PHONE}\n"
SYNTH_UNICODE = f"Отчёт готов. Адрес: {SYNTH_EMAIL}\n"

_ENTITIES_CONFIG = Path("config.example") / "entities.yaml"


@pytest.fixture()
def fernet_key() -> bytes:
    return generate_key()


@pytest.fixture()
def mock_keyring(fernet_key: bytes) -> Iterator[bytes]:
    """Подменяет доступ к ключам в подготовке и восстановлении."""
    with patch("allonym.keystore.get_key", return_value=fernet_key):
        with patch(
            "allonym.restore.get_all_keys",
            return_value=[fernet_key],
        ):
            yield fernet_key


def _gateway(
    signing_profile: Path, workspace: Path, *, strict: bool = True
) -> PrivacyGateway:
    return PrivacyGateway(
        GatewayConfig(
            signing_profile_dir=signing_profile,
            entities_config_path=_ENTITIES_CONFIG,
            workspace_dir=workspace,
            strict=strict,
        )
    )


def _workspace_of(base: Path) -> Path:
    return next(p for p in base.iterdir() if p.is_dir())


def _round_trip(
    gateway: PrivacyGateway, text: str
) -> tuple[PreparedPayload, str]:
    prepared = gateway.prepare(text)
    return prepared, prepared.text


# --------------------------------------------------------------------------
# Round-trip
# --------------------------------------------------------------------------


def test_round_trip_returns_original(
    signing_profile: Path,
    tmp_path: Path, mock_keyring: bytes
) -> None:
    """Неизменённый ответ обработчика восстанавливается точно."""
    gateway = _gateway(signing_profile, tmp_path)
    prepared, response = _round_trip(gateway, SYNTH_TEXT)

    restored = gateway.restore(response, context=prepared.context)

    assert restored.text == SYNTH_TEXT
    assert restored.tokens_restored > 0
    assert restored.tokens_missing == 0


def test_round_trip_unicode(
    signing_profile: Path, tmp_path: Path, mock_keyring: bytes
) -> None:
    """Round-trip сохраняет кириллицу побайтово."""
    gateway = _gateway(signing_profile, tmp_path)
    prepared, response = _round_trip(gateway, SYNTH_UNICODE)

    restored = gateway.restore(response, context=prepared.context)

    assert restored.text == SYNTH_UNICODE


def test_round_trip_preserves_mixed_crlf_and_lf(
    signing_profile: Path, tmp_path: Path, mock_keyring: bytes
) -> None:
    """The public text API keeps exact line endings across prepare and restore."""
    source = f"RU: письмо {SYNTH_EMAIL}\r\nEN: reply {SYNTH_EMAIL}\n"
    gateway = _gateway(signing_profile, tmp_path)
    prepared = gateway.prepare(source)
    try:
        assert "\r\n" in prepared.text
        assert gateway.restore(prepared.text, context=prepared.context).text == source
    finally:
        gateway.discard(prepared.context)


def test_round_trip_multiple_values(
    signing_profile: Path,
    tmp_path: Path, mock_keyring: bytes
) -> None:
    """Несколько защищённых значений восстанавливаются одновременно."""
    gateway = _gateway(signing_profile, tmp_path)
    prepared, response = _round_trip(gateway, SYNTH_MULTI)

    restored = gateway.restore(response, context=prepared.context)

    assert restored.text == SYNTH_MULTI
    assert restored.tokens_restored >= 2


def test_correlation_id_propagates(
    signing_profile: Path, tmp_path: Path, mock_keyring: bytes
) -> None:
    """Идентификатор операции переносится из контекста и переопределяется."""
    gateway = _gateway(signing_profile, tmp_path)
    prepared = gateway.prepare(SYNTH_TEXT, correlation_id="corr-1")

    inherited = gateway.restore(prepared.text, context=prepared.context)
    overridden = gateway.restore(
        prepared.text, context=prepared.context, correlation_id="corr-2"
    )

    assert inherited.correlation_id == "corr-1"
    assert overridden.correlation_id == "corr-2"


def test_context_is_reusable(
    signing_profile: Path, tmp_path: Path, mock_keyring: bytes
) -> None:
    """Контекст пригоден для повторного восстановления."""
    gateway = _gateway(signing_profile, tmp_path)
    prepared = gateway.prepare(SYNTH_TEXT)

    first = gateway.restore(prepared.text, context=prepared.context)
    second = gateway.restore(prepared.text, context=prepared.context)

    assert first.text == second.text


def test_missing_token_is_not_an_error(
    signing_profile: Path,
    tmp_path: Path, mock_keyring: bytes
) -> None:
    """Отсутствующий во внешнем ответе токен фиксируется счётчиком."""
    gateway = _gateway(signing_profile, tmp_path)
    prepared = gateway.prepare(SYNTH_TEXT)
    truncated = "Ответ без токенов.\n"

    restored = gateway.restore(truncated, context=prepared.context)

    assert restored.tokens_missing > 0
    assert restored.tokens_restored == 0


def test_restored_payload_repr_hides_values(
    signing_profile: Path,
    tmp_path: Path, mock_keyring: bytes
) -> None:
    """repr результата не раскрывает восстановленные значения."""
    gateway = _gateway(signing_profile, tmp_path)
    prepared = gateway.prepare(SYNTH_TEXT)

    restored = gateway.restore(prepared.text, context=prepared.context)

    assert SYNTH_EMAIL not in repr(restored)
    assert SYNTH_IP not in repr(restored)


# --------------------------------------------------------------------------
# Строгий режим
# --------------------------------------------------------------------------


def test_unknown_token_is_strict_failure(
    signing_profile: Path,
    tmp_path: Path, mock_keyring: bytes
) -> None:
    """Неизвестный токен во внешнем ответе даёт строгий отказ."""
    gateway = _gateway(signing_profile, tmp_path)
    prepared = gateway.prepare(SYNTH_TEXT)

    with pytest.raises(StrictTokenError) as exc_info:
        gateway.restore(prepared.text + " [EMAIL_99]", context=prepared.context)

    assert isinstance(exc_info.value, RestoreError)
    assert isinstance(exc_info.value, PrivacyGatewayError)


def test_malformed_token_is_strict_failure(
    signing_profile: Path,
    tmp_path: Path, mock_keyring: bytes
) -> None:
    """Искажённый токен во внешнем ответе даёт строгий отказ."""
    gateway = _gateway(signing_profile, tmp_path)
    prepared = gateway.prepare(SYNTH_TEXT)

    with pytest.raises(StrictTokenError):
        gateway.restore(prepared.text + " [email_1]", context=prepared.context)


def test_lenient_mode_requires_explicit_config(
    signing_profile: Path,
    tmp_path: Path, mock_keyring: bytes
) -> None:
    """Мягкий режим включается только явной конфигурацией."""
    strict_gateway = _gateway(signing_profile, tmp_path / "strict")
    prepared = strict_gateway.prepare(SYNTH_TEXT)
    response = prepared.text + " [EMAIL_99]"

    with pytest.raises(StrictTokenError):
        strict_gateway.restore(response, context=prepared.context)

    lenient_gateway = _gateway(signing_profile, tmp_path / "strict", strict=False)
    restored = lenient_gateway.restore(response, context=prepared.context)

    assert "[EMAIL_99]" in restored.text


# --------------------------------------------------------------------------
# Целостность и ключи
# --------------------------------------------------------------------------


def test_tampered_artifacts_raise_integrity_error(
    signing_profile: Path,
    tmp_path: Path, mock_keyring: bytes
) -> None:
    """Повреждение защищённых артефактов обнаруживается до возврата текста."""
    gateway = _gateway(signing_profile, tmp_path)
    prepared = gateway.prepare(SYNTH_TEXT)
    manifest = _workspace_of(tmp_path) / "manifest.json"
    with manifest.open("ab") as handle:
        handle.write(b" ")

    with pytest.raises(IntegrityError):
        gateway.restore(prepared.text, context=prepared.context)


def test_foreign_key_raises_integrity_error(
    signing_profile: Path,
    tmp_path: Path, mock_keyring: bytes
) -> None:
    """Расшифровка чужим ключом не возвращает открытый текст."""
    gateway = _gateway(signing_profile, tmp_path)
    prepared = gateway.prepare(SYNTH_TEXT)

    with patch(
        "allonym.restore.get_all_keys",
        return_value=[generate_key()],
    ):
        with pytest.raises(IntegrityError) as exc_info:
            gateway.restore(prepared.text, context=prepared.context)

    assert SYNTH_EMAIL not in str(exc_info.value)


def test_missing_key_raises_keystore_error(
    signing_profile: Path,
    tmp_path: Path, mock_keyring: bytes
) -> None:
    """Отсутствие ключа при восстановлении даёт публичную ошибку хранилища."""
    gateway = _gateway(signing_profile, tmp_path)
    prepared = gateway.prepare(SYNTH_TEXT)

    with patch(
        "allonym.restore.get_all_keys",
        side_effect=KeyNotFoundError("no key"),
    ):
        with pytest.raises(KeyStoreError):
            gateway.restore(prepared.text, context=prepared.context)


def test_discarded_context_is_invalid(
    signing_profile: Path,
    tmp_path: Path, mock_keyring: bytes
) -> None:
    """После освобождения ресурсов контекст перестаёт быть действительным."""
    gateway = _gateway(signing_profile, tmp_path)
    prepared = gateway.prepare(SYNTH_TEXT)
    gateway.discard(prepared.context)

    with pytest.raises(RestoreError):
        gateway.restore(prepared.text, context=prepared.context)


def test_failure_does_not_return_plaintext(
    signing_profile: Path,
    tmp_path: Path, mock_keyring: bytes
) -> None:
    """Ни одно сообщение об отказе не содержит исходных значений."""
    gateway = _gateway(signing_profile, tmp_path)
    prepared = gateway.prepare(SYNTH_TEXT)

    with pytest.raises(StrictTokenError) as exc_info:
        gateway.restore(prepared.text + " [EMAIL_99]", context=prepared.context)

    message = str(exc_info.value)
    assert SYNTH_EMAIL not in message
    assert SYNTH_IP not in message


@pytest.mark.parametrize("language", ["RU", "EN"])
def test_signed_pair_substitution_fails_before_decryption(
    signing_profile: Path, tmp_path: Path, mock_keyring: bytes, language: str
) -> None:
    gateway = _gateway(signing_profile, tmp_path, strict=False)
    template = "Почта: {}" if language == "RU" else "Email: {}"
    original = template.format("first@example.com")
    replacement = template.format("second@example.com")
    a = gateway.prepare(original)
    b = gateway.prepare(replacement)
    try:
        assert gateway.restore(a.text, context=a.context).text == original
        assert gateway.restore(b.text, context=b.context).text == replacement
        manifest = b.context._route_path.with_name("manifest.json").read_bytes()
        route_path = a.context._route_path
        route_path.with_name("manifest.json").write_bytes(manifest)
        route = json.loads(route_path.read_text(encoding="utf-8"))
        route["manifest_sha256"] = hashlib.sha256(manifest).hexdigest()
        route_path.write_text(json.dumps(route), encoding="utf-8")
        with patch("allonym.restore.get_all_keys") as fernet:
            with pytest.raises(IntegrityError):
                gateway.restore(a.text, context=a.context)
            fernet.assert_not_called()
    finally:
        gateway.discard(a.context)
        gateway.discard(b.context)


def test_legacy_restore_requires_explicit_per_operation_choice(
    signing_profile: Path, tmp_path: Path, mock_keyring: bytes
) -> None:
    gateway = _gateway(signing_profile, tmp_path)
    prepared = gateway.prepare(SYNTH_TEXT)
    try:
        with pytest.raises(IntegrityError):
            gateway.restore(
                prepared.text, context=prepared.context, legacy_unsigned=True
            )
        route_path = prepared.context._route_path
        route = json.loads(route_path.read_text(encoding="utf-8"))
        route["format_version"] = "1.1"
        route_path.write_text(json.dumps(route), encoding="utf-8")
        route_path.with_name("route.json.sig").unlink()
        archive_reader = PrivacyGateway()
        result = archive_reader.restore(
            prepared.text, context=prepared.context, legacy_unsigned=True
        )
        assert result.text == SYNTH_TEXT
        with pytest.raises(ConfigurationError):
            archive_reader.restore(prepared.text, context=prepared.context)
        with pytest.raises(IntegrityError):
            gateway.restore(prepared.text, context=prepared.context)
    finally:
        gateway.discard(prepared.context)


def test_profile_error_is_public_configuration_error(
    signing_profile: Path, tmp_path: Path, mock_keyring: bytes
) -> None:
    gateway = _gateway(signing_profile, tmp_path)
    prepared = gateway.prepare(SYNTH_TEXT)
    try:
        (signing_profile / "ed25519-keys.json").write_text("{}", encoding="utf-8")
        with pytest.raises(ConfigurationError):
            gateway.restore(prepared.text, context=prepared.context)
        with pytest.raises(ConfigurationError):
            gateway.prepare(SYNTH_TEXT)
    finally:
        gateway.discard(prepared.context)
    assert list(tmp_path.iterdir()) == []


def test_absent_profile_fails_before_encryption_key_access(tmp_path: Path) -> None:
    gateway = PrivacyGateway(GatewayConfig(workspace_dir=tmp_path))
    with patch("allonym.keystore.get_key") as fernet:
        with pytest.raises(ConfigurationError):
            gateway.prepare(SYNTH_TEXT)
        fernet.assert_not_called()
    assert list(tmp_path.iterdir()) == []
