"""Тесты ротации ключей, жизненного цикла и кодов возврата (Э8).

Проверяют:
- после rotate_key() шифрование идёт новым ключом;
- манифест, созданный до ротации, читается после ротации;
- порядок ключей в MultiFernet имеет значение;
- отказ перед записью нового active сохраняет читаемость текущего поколения;
- удаление ключа делает старые манифесты нечитаемыми;
- полный цикл: create → prepare → restore → rotate → restore старого манифеста;
- коды возврата 3, 4, 5 различимы между собой.

Реальный keyring не задействуется: используется _SafeBackendMock.
Данные — только синтетика: user@example.com, +7 900 000-00-00, 2001:db8::1.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import pytest

import privacy_gateway.keystore as ks
from privacy_gateway.crypto import (
    DecryptionError,
    decrypt_multi,
    encrypt_multi,
    generate_key,
)
from privacy_gateway.keystore import (
    KeyNotFoundError,
    KeystoreError,
)
from tests.conftest import input_file, run_cli


class _SafeBackendMock:
    """Mock backend с FQCN из allowlist."""

    __module__ = "keyring.backends.SecretService"
    __qualname__ = "Keyring"

    storage: dict[tuple[str, str], str]

    def get_password(self, service: str, username: str) -> str | None:
        return self.storage.get((service, username))

    def set_password(
        self, service: str, username: str, password: str
    ) -> None:
        self.storage[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.storage.pop((service, username), None)


@pytest.fixture()
def safe_backend(monkeypatch: pytest.MonkeyPatch) -> _SafeBackendMock:
    backend = _SafeBackendMock()
    backend.storage = {}
    monkeypatch.setattr("keyring.get_keyring", lambda: backend)
    monkeypatch.delenv("PGW_KEYRING_BACKEND", raising=False)
    return backend


def test_rotation_new_key_first(safe_backend: _SafeBackendMock) -> None:
    """После rotate_key() шифрование новых данных идёт новым ключом."""
    old_key = ks.create_key()
    new_key = ks.rotate_key()

    assert new_key != old_key
    assert ks.get_key() == new_key

    plaintext = "user@example.com"
    ciphertext = encrypt_multi(plaintext, [new_key])
    assert decrypt_multi(ciphertext, [new_key]) == plaintext

    with pytest.raises(DecryptionError):
        decrypt_multi(ciphertext, [old_key])


def test_old_manifest_still_readable(
    safe_backend: _SafeBackendMock,
) -> None:
    """Манифест, созданный ДО ротации, читается поСЛЕ ротации через decrypt_multi."""
    old_key = ks.create_key()
    plaintext = "user@example.com"
    ciphertext_old = encrypt_multi(plaintext, [old_key])

    ks.rotate_key()

    all_keys = ks.get_all_keys()
    assert len(all_keys) >= 2, (
        "get_all_keys() должен вернуть не менее 2 ключей после ротации"
    )
    assert all_keys[0] != old_key, (
        "Первый ключ в get_all_keys() должен быть новым"
    )

    recovered = decrypt_multi(ciphertext_old, all_keys)
    assert recovered == plaintext, (
        f"Манифест до ротации должен читаться без ручных действий. "
        f"Получено: {recovered!r}"
    )


def test_multifernet_order_matters(
    safe_backend: _SafeBackendMock,
) -> None:
    """Нарушение порядка ключей обнаруживается при шифровании."""
    key_a = generate_key()
    key_b = generate_key()

    plaintext = "user@example.com"
    ciphertext = encrypt_multi(plaintext, [key_a, key_b])

    assert decrypt_multi(ciphertext, [key_a, key_b]) == plaintext

    with pytest.raises(DecryptionError):
        decrypt_multi(ciphertext, [key_b])


def test_rotation_active_write_failure_preserves_current_generation(
    safe_backend: _SafeBackendMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Отказ перед второй записью сохраняет читаемость текущего поколения.

    Mock сообщает ошибку до записи нового active, после carry в retired.
    Проверяется расшифрование прежним active; атомарность и rollback
    всей ротации не предполагаются (ADR-46, уточнение #66).
    """
    old_key = ks.create_key()
    plaintext = "+7 900 000-00-00"
    ciphertext = encrypt_multi(plaintext, [old_key])

    call_count = 0
    original_set_raw = ks._set_raw

    def _failing_set_raw(name: str, value: str) -> None:
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            raise KeystoreError("Симулированный сбой записи active")
        original_set_raw(name, value)

    monkeypatch.setattr(ks, "_set_raw", _failing_set_raw)

    with pytest.raises(KeystoreError):
        ks.rotate_key()

    monkeypatch.setattr(ks, "_set_raw", original_set_raw)
    active_key = ks.get_key()
    assert decrypt_multi(ciphertext, [active_key]) == plaintext, (
        "Старый ключ должен остаться действующим после прерванной ротации"
    )


def test_removed_key_makes_manifest_unreadable(
    safe_backend: _SafeBackendMock,
) -> None:
    """Удаление ключа делает зашифрованные данные нечитаемыми.

    Задокументированное поведение.
    """
    key = ks.create_key()
    plaintext = "2001:db8::1"
    ciphertext = encrypt_multi(plaintext, [key])

    ks.delete_key()

    with pytest.raises(KeyNotFoundError):
        ks.get_all_keys()

    with pytest.raises(DecryptionError):
        decrypt_multi(ciphertext, [generate_key()])


def test_full_lifecycle(
    signing_profile: Path, safe_backend: _SafeBackendMock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Полный цикл: create → prepare → restore → rotate → restore старого манифеста.

    Используются только синтетические данные: user@example.com.
    """
    from privacy_gateway.models import ProcessingStatus
    from privacy_gateway.pipeline import prepare_pipeline
    from privacy_gateway.restore import restore_text
    from privacy_gateway.routing import RoutingConfig

    old_key = ks.create_key()
    assert isinstance(old_key, bytes)

    input_text = "Send report to user@example.com please"
    out_dir = tmp_path / "artifacts"

    routing_cfg = RoutingConfig(
        tokenize_types=["EMAIL"],
        block_unconditionally=[],
        output_dir=str(out_dir),
        overwrite=False,
    )

    entities_config = Path("config.example") / "entities.yaml"

    pipeline_result = prepare_pipeline(
        text=input_text,
        source_ref="test_lifecycle.txt",
        routing_cfg=routing_cfg,
        key=old_key,
        out_dir=out_dir,
        overwrite=False,
        entities_config_path=entities_config, signing_profile_dir=signing_profile,
    )

    assert pipeline_result.status == ProcessingStatus.OK, (
        f"prepare_pipeline вернул не OK: {pipeline_result.message}"
    )

    route_path = pipeline_result.route_path
    assert route_path is not None

    prompt = (out_dir / "prompt.txt").read_text(encoding="utf-8")
    result_before = restore_text(
        llm_response=prompt,
        route_path=route_path,
        strict=False, signing_profile_dir=signing_profile,
    )
    assert "user@example.com" in (result_before.restored_text or ""), (
        "restore до ротации должен восстановить user@example.com"
    )

    ks.rotate_key()

    result_after = restore_text(
        llm_response=prompt,
        route_path=route_path,
        strict=False, signing_profile_dir=signing_profile,
    )
    assert "user@example.com" in (result_after.restored_text or ""), (
        "FAIL (ADR-23): манифест ДО ротации должен читаться ПОСЛЕ ротации."
    )


@pytest.mark.parametrize("route_version", ["2.0", "1.0", "1.1"])
def test_archive_restore_across_two_rotations_and_key_loss(
    route_version: str,
    signing_profile: Path,
    safe_backend: _SafeBackendMock,
    tmp_path: Path,
) -> None:
    """K0/K1/K2 and key loss, including opt-in unsigned archive formats."""
    from privacy_gateway.manifest import build_manifest, save_manifest
    from privacy_gateway.models import (
        ConfigurationError,
        EntityType,
        ProcessingStatus,
        TokenRecord,
    )
    from privacy_gateway.pipeline import prepare_pipeline
    from privacy_gateway.restore import restore_text
    from privacy_gateway.routing import RoutingConfig

    original = "Contact: user@example.com"  # pragma: allowlist secret
    legacy_prompt = "Contact: [EMAIL_1]"
    legacy = route_version != "2.0"

    def prepare(generation: str, key: bytes) -> tuple[str, Path]:
        out_dir = tmp_path / generation
        if not legacy:
            result = prepare_pipeline(
                text=original,
                source_ref="synthetic_rotation.txt",
                routing_cfg=RoutingConfig(
                    tokenize_types=["EMAIL"],
                    block_unconditionally=[],
                    output_dir=str(out_dir),
                    overwrite=False,
                ),
                key=key,
                out_dir=out_dir,
                overwrite=False,
                entities_config_path=Path("config.example/entities.yaml"),
                signing_profile_dir=signing_profile,
            )
            assert result.status == ProcessingStatus.OK
            assert result.route_path is not None
            prompt = (out_dir / "prompt.txt").read_text(encoding="utf-8")
            return prompt, result.route_path

        out_dir.mkdir()
        entries = build_manifest(
            [TokenRecord("[EMAIL_1]", EntityType.EMAIL, "synthetic-fp")],
            ["user@example.com"],
            key,
        )
        manifest_path = out_dir / "manifest.json"
        save_manifest(entries, manifest_path)
        route = {
            "format_version": route_version,
            "status": "OK",
            "manifest_path": "manifest.json",
            "timestamp": "2026-01-01T00:00:00Z",
        }
        if route_version == "1.1":
            manifest_hash = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
            route["manifest_sha256"] = manifest_hash
        route_path = out_dir / "route.json"
        route_path.write_text(json.dumps(route), encoding="utf-8")
        return legacy_prompt, route_path

    def restore(artifact: tuple[str, Path]) -> str | None:
        prompt, route_path = artifact
        return restore_text(
            prompt,
            route_path,
            signing_profile_dir=signing_profile,
            legacy_unsigned=legacy,
        ).restored_text

    key0 = ks.create_key()
    archive0 = prepare("k0", key0)
    assert restore(archive0) == original

    key1 = ks.rotate_key()
    assert ks.get_all_keys() == [key1, key0]
    archive1 = prepare("k1", key1)
    assert restore(archive0) == original
    assert restore(archive1) == original

    key2 = ks.rotate_key()
    assert ks.get_all_keys() == [key2, key1]
    archive2 = prepare("k2", key2)
    for archive in (archive1, archive2):
        assert restore(archive) == original

    with patch("keyring.get_keyring", return_value=object()):
        for archive in (archive1, archive2):
            with pytest.raises(KeystoreError) as unavailable:
                restore(archive)
            assert "user@example.com" not in str(unavailable.value)
            assert key2.decode() not in str(unavailable.value)
    assert restore(archive1) == original

    with pytest.raises(ConfigurationError) as expired:
        restore(archive0)
    assert "user@example.com" not in str(expired.value)
    assert key0.decode() not in str(expired.value)

    ks.delete_key()
    for archive in (archive0, archive1, archive2):
        with pytest.raises(KeyNotFoundError) as missing:
            restore(archive)
        assert "user@example.com" not in str(missing.value)
        assert key2.decode() not in str(missing.value)


def test_exit_code_config_error(tmp_path: Path) -> None:
    """Код 3: ошибка конфигурации (неверный route.json) в команде restore."""
    bad_route = tmp_path / "route.json"
    bad_route.write_text("{\"broken\": true}", encoding="utf-8")
    llm_file = tmp_path / "llm.txt"
    llm_file.write_text("some text", encoding="utf-8")

    code = run_cli("restore", str(llm_file), "--route", str(bad_route))
    assert code == 3, f"Ожидался код 3, получен {code}"


def test_exit_code_keystore_error(signing_profile: Path, tmp_path: Path) -> None:
    """Код 4: ключ не найден / недоступный backend в команде prepare."""
    source = input_file(tmp_path, "Send to user@example.com")

    with patch(
        "privacy_gateway.cli.get_key",
        side_effect=KeystoreError("backend unavailable"),
    ):
        code = run_cli(
            "prepare", str(source), "--signing-profile", str(signing_profile)
        )

    assert code == 4, f"Ожидался код 4, получен {code}"


def test_exit_code_token_strict_failure(tmp_path: Path) -> None:
    """Код 5: неизвестный/искажённый токен в строгом режиме restore."""
    llm_file = tmp_path / "llm.txt"
    llm_file.write_text("Hello [UNKNOWN_99] world", encoding="utf-8")

    manifest_file = tmp_path / "manifest.json"
    manifest_file.write_text("[]", encoding="utf-8")

    import hashlib
    sha = hashlib.sha256(manifest_file.read_bytes()).hexdigest()
    route_data = {
        "format_version": "1.1",
        "status": "OK",
        "timestamp": "2026-01-01T00:00:00+00:00",
        "source_ref": "test.txt",
        "manifest_path": str(manifest_file),
        "manifest_sha256": sha,
        "token_count": 0,
        "token_counts_by_type": {},
        "entity_count_detected": 0,
        "entity_count_tokenized": 0,
    }
    route_file = tmp_path / "route.json"
    route_file.write_text(json.dumps(route_data), encoding="utf-8")

    with patch(
        "privacy_gateway.restore.get_all_keys",
        return_value=[generate_key()],
    ):
        code = run_cli(
            "restore", "--legacy-unsigned", str(llm_file), "--route", str(route_file)
        )

    assert code == 5, f"Ожидался код 5, получен {code}"


def test_exit_codes_are_distinct(signing_profile: Path, tmp_path: Path) -> None:
    """Коды 3, 4, 5 различимы между собой."""
    bad_route = tmp_path / "route.json"
    bad_route.write_text("{\"broken\": true}", encoding="utf-8")
    llm_file = tmp_path / "llm.txt"
    llm_file.write_text("text", encoding="utf-8")
    code_3 = run_cli(
        "restore", "--legacy-unsigned", str(llm_file), "--route", str(bad_route)
    )

    source = input_file(tmp_path, "Send to user@example.com")
    with patch(
        "privacy_gateway.cli.get_key",
        side_effect=KeystoreError("unavailable"),
    ):
        code_4 = run_cli(
            "prepare", str(source), "--signing-profile", str(signing_profile)
        )

    manifest_file2 = tmp_path / "manifest2.json"
    manifest_file2.write_text("[]", encoding="utf-8")
    import hashlib
    sha2 = hashlib.sha256(manifest_file2.read_bytes()).hexdigest()
    route_file2 = tmp_path / "route2.json"
    route_file2.write_text(json.dumps({
        "format_version": "1.1", "status": "OK",
        "timestamp": "2026-01-01T00:00:00+00:00", "source_ref": "t.txt",
        "manifest_path": str(manifest_file2), "manifest_sha256": sha2,
        "token_count": 0, "token_counts_by_type": {},
        "entity_count_detected": 0, "entity_count_tokenized": 0,
    }), encoding="utf-8")
    llm_unknown = tmp_path / "llm_unknown.txt"
    llm_unknown.write_text("[UNKNOWN_99]", encoding="utf-8")
    with patch(
        "privacy_gateway.restore.get_all_keys",
        return_value=[generate_key()],
    ):
        code_5 = run_cli(
            "restore", "--legacy-unsigned", str(llm_unknown),
            "--route", str(route_file2)
        )

    assert code_3 == 3, f"Ожидался 3, получен {code_3}"
    assert code_4 == 4, f"Ожидался 4, получен {code_4}"
    assert code_5 == 5, f"Ожидался 5, получен {code_5}"
    assert len({code_3, code_4, code_5}) == 3, (
        f"Коды 3/4/5 должны быть различны: {code_3=} {code_4=} {code_5=}"
    )
