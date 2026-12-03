"""Интеграционные тесты prepare_pipeline — статусы и артефакты."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from privacy_gateway.models import ProcessingStatus

# Синтетические тестовые данные (не реальные)
SYNTH_EMAIL = "user@example.com"  # pragma: allowlist secret
SYNTH_IP = "192.0.2.10"
SYNTH_IP6 = "2001:db8::1"
SYNTH_PHONE = "+7 900 000-00-00"
SYNTH_SECRET_KW = "password = hunter2hunter2"  # pragma: allowlist secret

SYNTH_TEXT = (
    f"Напиши письмо на {SYNTH_EMAIL} с сервера {SYNTH_IP}\n"
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _run_prepare(
    signing_profile: Path, tmp_path: Path,
    input_text: str,
    key: bytes,
    overwrite: bool = False,
    routing_yaml: str | None = None,
) -> tuple[ProcessingStatus, Path]:
    """Запустить pipeline.prepare_pipeline напрямую и вернуть (status, out_dir)."""
    from privacy_gateway.pipeline import prepare_pipeline
    from privacy_gateway.routing import load_routing_config

    out_dir = tmp_path / "out"
    cfg_path: Path | None = None
    if routing_yaml is not None:
        cfg_path = tmp_path / "routing.yaml"
        cfg_path.write_text(routing_yaml, encoding="utf-8")

    routing_cfg = load_routing_config(cfg_path)
    routing_cfg.output_dir = str(out_dir)
    routing_cfg.overwrite = overwrite

    result = prepare_pipeline(
        text=input_text,
        source_ref="test_input.txt",
        routing_cfg=routing_cfg,
        key=key,
        out_dir=out_dir,
        overwrite=overwrite, signing_profile_dir=signing_profile,
    )

    return result.status, out_dir


# ---------------------------------------------------------------------------
# Сквозной путь — OK
# ---------------------------------------------------------------------------

def test_prepare_creates_artifacts(
    signing_profile: Path, tmp_path: Path, fernet_key: bytes
) -> None:
    key = fernet_key
    status, out_dir = _run_prepare(signing_profile, tmp_path, SYNTH_TEXT, key)
    assert status == ProcessingStatus.OK
    assert (out_dir / "prompt.txt").exists()
    assert (out_dir / "route.json").exists()


def test_prompt_has_no_original_values(
    signing_profile: Path, tmp_path: Path, fernet_key: bytes
) -> None:
    key = fernet_key
    status, out_dir = _run_prepare(signing_profile, tmp_path, SYNTH_TEXT, key)
    assert status == ProcessingStatus.OK
    content = (out_dir / "prompt.txt").read_bytes()
    assert SYNTH_EMAIL.encode() not in content
    assert SYNTH_IP.encode() not in content


def test_route_json_has_no_sensitive_data(
    signing_profile: Path, tmp_path: Path, fernet_key: bytes
) -> None:
    key = fernet_key
    status, out_dir = _run_prepare(signing_profile, tmp_path, SYNTH_TEXT, key)
    assert status == ProcessingStatus.OK
    raw = (out_dir / "route.json").read_bytes()
    assert SYNTH_EMAIL.encode() not in raw
    assert SYNTH_IP.encode() not in raw
    assert key not in raw


def test_route_json_valid_and_versioned(
    signing_profile: Path, tmp_path: Path, fernet_key: bytes
) -> None:
    key = fernet_key
    status, out_dir = _run_prepare(signing_profile, tmp_path, SYNTH_TEXT, key)
    assert status == ProcessingStatus.OK
    data = json.loads((out_dir / "route.json").read_text(encoding="utf-8"))
    assert "format_version" in data
    assert data["format_version"] != ""
    assert "status" in data
    assert "timestamp" in data


def test_manifest_created_and_encrypted(
    signing_profile: Path, tmp_path: Path, fernet_key: bytes
) -> None:
    key = fernet_key
    status, out_dir = _run_prepare(signing_profile, tmp_path, SYNTH_TEXT, key)
    assert status == ProcessingStatus.OK
    manifest_path = out_dir / "manifest.json"
    assert manifest_path.exists()
    entries = json.loads(manifest_path.read_text(encoding="utf-8"))
    for entry in entries:
        assert "encrypted_value" in entry
        assert SYNTH_EMAIL not in entry["encrypted_value"]
        assert SYNTH_IP not in entry["encrypted_value"]


def test_prepare_from_stdin(
    signing_profile: Path, tmp_path: Path, fernet_key: bytes
) -> None:
    """Проверяем pipeline напрямую с source_ref=stdin."""
    from privacy_gateway.pipeline import prepare_pipeline
    from privacy_gateway.routing import load_routing_config

    key = fernet_key
    out_dir = tmp_path / "out_stdin"
    cfg = load_routing_config(None)
    result = prepare_pipeline(
        text=SYNTH_TEXT,
        source_ref="stdin",
        routing_cfg=cfg,
        key=key,
        out_dir=out_dir, signing_profile_dir=signing_profile,
    )
    assert result.status == ProcessingStatus.OK
    assert result.prompt_path is not None
    assert result.prompt_path.exists()


# ---------------------------------------------------------------------------
# Блокировка
# ---------------------------------------------------------------------------

def test_blocked_returns_blocked_status(
    signing_profile: Path, tmp_path: Path, fernet_key: bytes
) -> None:
    key = fernet_key
    blocked_text = SYNTH_SECRET_KW + "\n"
    status, out_dir = _run_prepare(signing_profile, tmp_path, blocked_text, key)
    assert status == ProcessingStatus.BLOCKED


def test_pending_returns_pending_status(
    signing_profile: Path, tmp_path: Path, fernet_key: bytes
) -> None:
    """Результат независимой валидации PENDING сохраняется pipeline."""
    from privacy_gateway.pipeline import prepare_pipeline
    from privacy_gateway.routing import load_routing_config
    from privacy_gateway.validator import ValidationResult

    key = fernet_key
    out_dir = tmp_path / "out_pending"
    cfg = load_routing_config(None)

    pending_result = ValidationResult(
        status=ProcessingStatus.PENDING,
        negative_triggered=False,
        positive_triggered=True,
        findings=[],
    )

    with patch("privacy_gateway.pipeline.validate", return_value=pending_result):
        result = prepare_pipeline(
            text="hello world",
            source_ref="test",
            routing_cfg=cfg,
            key=key,
            out_dir=out_dir, signing_profile_dir=signing_profile,
        )

    assert result.status == ProcessingStatus.PENDING


def test_no_artifacts_on_blocked(
    signing_profile: Path, tmp_path: Path, fernet_key: bytes
) -> None:
    """При BLOCKED ни один файл не создан."""
    key = fernet_key
    blocked_text = SYNTH_SECRET_KW + "\n"
    status, out_dir = _run_prepare(signing_profile, tmp_path, blocked_text, key)
    assert status == ProcessingStatus.BLOCKED
    assert not (out_dir / "prompt.txt").exists()
    assert not (out_dir / "route.json").exists()
    assert not (out_dir / "manifest.json").exists()


def test_error_message_does_not_leak_value(
    signing_profile: Path, tmp_path: Path, fernet_key: bytes
) -> None:
    """Сообщение об ошибке не содержит найденного значения."""
    from privacy_gateway.pipeline import prepare_pipeline
    from privacy_gateway.routing import load_routing_config

    key = fernet_key
    out_dir = tmp_path / "out_leak"
    cfg = load_routing_config(None)
    result = prepare_pipeline(
        text=SYNTH_SECRET_KW + "\n",
        source_ref="test",
        routing_cfg=cfg,
        key=key,
        out_dir=out_dir, signing_profile_dir=signing_profile,
    )
    assert "hunter2" not in result.message  # pragma: allowlist secret
    assert SYNTH_EMAIL not in result.message


# ---------------------------------------------------------------------------
# Границы
# ---------------------------------------------------------------------------

def test_empty_input(signing_profile: Path, tmp_path: Path, fernet_key: bytes) -> None:
    key = fernet_key
    status, out_dir = _run_prepare(signing_profile, tmp_path, "", key)
    assert status == ProcessingStatus.BLOCKED
    assert not (out_dir / "prompt.txt").exists()


def test_existing_output_not_overwritten(
    signing_profile: Path, tmp_path: Path, fernet_key: bytes
) -> None:
    """При overwrite=False существующие артефакты не затираются."""
    from privacy_gateway.pipeline import prepare_pipeline
    from privacy_gateway.routing import load_routing_config

    key = fernet_key
    out_dir = tmp_path / "out_nooverwrite"
    out_dir.mkdir()
    existing = out_dir / "prompt.txt"
    existing.write_text("original", encoding="utf-8")

    cfg = load_routing_config(None)
    result = prepare_pipeline(
        text=SYNTH_TEXT,
        source_ref="test",
        routing_cfg=cfg,
        key=key,
        out_dir=out_dir,
        overwrite=False, signing_profile_dir=signing_profile,
    )
    assert result.status != ProcessingStatus.OK
    assert existing.read_text(encoding="utf-8") == "original"
