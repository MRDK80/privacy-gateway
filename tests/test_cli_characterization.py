"""Характеризующие тесты CLI — задача #25.

Цель: зафиксировать текущее наблюдаемое поведение CLI до рефакторинга
трансляции исключений (#18) и выделения нейтрального прикладного слоя (#27).

Все тесты вызывают CLI через ``sys.argv`` + ``privacy_gateway.cli.main()``.
Внутренние ``_cmd_*`` напрямую не вызываются.

Сомнительное поведение фиксируется как есть, без исправлений:
  - ``pgw key`` без подкоманды завершается кодом 0 (argparse ``--help``),
    хотя в описании #25 ожидался код 1 — расхождение зафиксировано тестом.

Исправленный контракт:
  - ошибка разбора argv завершает CLI кодом 3, код 2 остаётся за PENDING
    (#26, ADR-29);
  - ConfigurationError из ``write_restored`` даёт код 3: отказ записи
    результата — ожидаемый операционный отказ (#28, ADR-31).

Реальный keyring не используется. Все данные синтетические, файлы — под
``tmp_path``.
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from privacy_gateway.keystore import KeyNotFoundError, KeystoreError
from privacy_gateway.models import (
    ConfigurationError,
    ProcessingStatus,
    RestoreStrictError,
)
from privacy_gateway.pipeline import PipelineResult
from privacy_gateway.restore import RestoreError, RestoreResult
from tests.conftest import KEY_MATERIAL_RE, exit_code, input_file, run_cli

# ---------------------------------------------------------------------------
# Синтетические данные (не реальные ПДн)
# ---------------------------------------------------------------------------

SYNTH_EMAIL = "user@example.com"  # pragma: allowlist secret
SYNTH_TEXT = f"Контакт: {SYNTH_EMAIL}\n"
SYNTH_LLM_REPLY = "Ответ модели: [EMAIL_1]"


# ---------------------------------------------------------------------------
# Общий helper и фикстуры
# ---------------------------------------------------------------------------


class _FakeStdin:
    """Минимальная замена sys.stdin: read_input читает sys.stdin.buffer."""

    def __init__(self, data: bytes) -> None:
        self.buffer = io.BytesIO(data)


@pytest.fixture()
def cli_key(fernet_key: bytes) -> Iterator[bytes]:
    """get_key импортирован в cli.py на уровне модуля — патчим там."""
    with patch("privacy_gateway.cli.get_key", return_value=fernet_key):
        yield fernet_key


def _run_prepare(signing_profile: Path, *args: str) -> int:
    return run_cli("prepare", "--signing-profile", str(signing_profile), *args)


def _artifact_paths(out_dir: Path) -> tuple[Path, Path, Path]:
    return (
        out_dir / "prompt.txt",
        out_dir / "route.json",
        out_dir / "manifest.json",
    )


def _expected_ok_line(out_dir: Path) -> str:
    prompt_path, route_path, manifest_path = _artifact_paths(out_dir)
    return f"OK: {prompt_path} / {route_path} / {manifest_path}\n"


def _empty_restore_result(text: str = "восстановлено") -> RestoreResult:
    return RestoreResult(restored_text=text, strict=True)


# ---------------------------------------------------------------------------
# prepare: успех, layout, отсутствие утечек
# ---------------------------------------------------------------------------


def test_prepare_success_exit_code_and_stdout(
    signing_profile: Path,
    tmp_path: Path, cli_key: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    """Успех prepare: код 0, точная строка stdout, пустой stderr."""
    src = input_file(tmp_path, SYNTH_TEXT)
    out_dir = tmp_path / "out"

    code = _run_prepare(signing_profile, str(src), "--out", str(out_dir))

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == _expected_ok_line(out_dir)
    assert captured.err == ""


def test_prepare_success_artifact_layout(
    signing_profile: Path,
    tmp_path: Path,
    cli_key: bytes,
) -> None:
    """Артефакты лежат непосредственно в --out DIR, без подкаталогов."""
    src = input_file(tmp_path, SYNTH_TEXT)
    out_dir = tmp_path / "out"

    code = _run_prepare(signing_profile, str(src), "--out", str(out_dir))

    prompt_path, route_path, manifest_path = _artifact_paths(out_dir)
    assert code == 0
    assert prompt_path.is_file()
    assert route_path.is_file()
    assert manifest_path.is_file()
    subdirs = [p.name for p in out_dir.iterdir() if p.is_dir()]
    assert subdirs == []


def test_prepare_artifacts_have_no_plaintext(
    signing_profile: Path,
    tmp_path: Path, cli_key: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    """Исходные значения и ключ не попадают в артефакты и вывод."""
    src = input_file(tmp_path, SYNTH_TEXT)
    out_dir = tmp_path / "out"

    code = _run_prepare(signing_profile, str(src), "--out", str(out_dir))

    prompt_path, route_path, _ = _artifact_paths(out_dir)
    prompt = prompt_path.read_text(encoding="utf-8")
    route_raw = route_path.read_text(encoding="utf-8")
    captured = capsys.readouterr()
    assert code == 0
    assert SYNTH_EMAIL not in prompt
    assert SYNTH_EMAIL not in route_raw
    assert SYNTH_EMAIL not in captured.out
    assert not KEY_MATERIAL_RE.search(captured.out)


def test_prepare_source_ref_is_file_name(
    signing_profile: Path,
    tmp_path: Path,
    cli_key: bytes,
) -> None:
    """source_ref в route.json равен имени входного файла."""
    src = input_file(tmp_path, SYNTH_TEXT)
    out_dir = tmp_path / "out"

    code = _run_prepare(signing_profile, str(src), "--out", str(out_dir))

    route_data = json.loads((out_dir / "route.json").read_text(encoding="utf-8"))
    assert code == 0
    assert route_data["source_ref"] == "input.txt"


def test_prepare_source_ref_is_stdin(
    signing_profile: Path,
    tmp_path: Path,
    cli_key: bytes,
) -> None:
    """При вводе через '-' source_ref равен 'stdin'."""
    out_dir = tmp_path / "out"
    fake_stdin = _FakeStdin(SYNTH_TEXT.encode("utf-8"))

    with patch.object(sys, "stdin", fake_stdin):
        code = _run_prepare(signing_profile, "-", "--out", str(out_dir))

    route_data = json.loads((out_dir / "route.json").read_text(encoding="utf-8"))
    assert code == 0
    assert route_data["source_ref"] == "stdin"


# ---------------------------------------------------------------------------
# prepare: коды 1 / 2 / 3 / 4
# ---------------------------------------------------------------------------


def test_prepare_pending_maps_to_code_2(
    signing_profile: Path,
    tmp_path: Path, cli_key: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    """PENDING из конвейера → код 2 и точная строка stderr."""
    src = input_file(tmp_path, SYNTH_TEXT)
    out_dir = tmp_path / "out"
    pending = PipelineResult(
        status=ProcessingStatus.PENDING,
        message="Validation PENDING.",
    )

    with patch("privacy_gateway.cli.prepare_pipeline", return_value=pending):
        code = _run_prepare(signing_profile, str(src), "--out", str(out_dir))

    captured = capsys.readouterr()
    assert code == 2
    assert captured.err == "PENDING: Validation PENDING.\n"
    assert captured.out == ""
    assert not out_dir.exists()


def test_prepare_blocked_maps_to_code_3(
    signing_profile: Path,
    tmp_path: Path, cli_key: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    """BLOCKED из конвейера → код 3 и точная строка stderr."""
    src = input_file(tmp_path, SYNTH_TEXT)
    out_dir = tmp_path / "out"
    blocked = PipelineResult(
        status=ProcessingStatus.BLOCKED,
        message="Validation BLOCKED.",
    )

    with patch("privacy_gateway.cli.prepare_pipeline", return_value=blocked):
        code = _run_prepare(signing_profile, str(src), "--out", str(out_dir))

    captured = capsys.readouterr()
    assert code == 3
    assert captured.err == "BLOCKED: Validation BLOCKED.\n"
    assert captured.out == ""


def test_prepare_unexpected_error_maps_to_code_1(
    signing_profile: Path,
    tmp_path: Path, cli_key: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    """Непредвиденная ошибка конвейера → код 1 и точная строка stderr."""
    src = input_file(tmp_path, SYNTH_TEXT)
    out_dir = tmp_path / "out"

    with patch(
        "privacy_gateway.cli.prepare_pipeline",
        side_effect=RuntimeError("сбой конвейера"),
    ):
        code = _run_prepare(signing_profile, str(src), "--out", str(out_dir))

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == "Unexpected error: сбой конвейера\n"
    assert captured.out == ""


def test_prepare_keystore_error_maps_to_code_4(
    signing_profile: Path,
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """KeystoreError от get_key() → код 4, ключ и значения не выводятся."""
    src = input_file(tmp_path, SYNTH_TEXT)
    out_dir = tmp_path / "out"

    with patch(
        "privacy_gateway.cli.get_key",
        side_effect=KeystoreError("небезопасный backend"),
    ):
        code = _run_prepare(signing_profile, str(src), "--out", str(out_dir))

    captured = capsys.readouterr()
    assert code == 4
    assert captured.err == "Key-store error: небезопасный backend\n"
    assert captured.out == ""
    assert SYNTH_EMAIL not in captured.err
    assert not KEY_MATERIAL_RE.search(captured.err)


# ---------------------------------------------------------------------------
# prepare: overwrite (CLI-флаг и routing YAML объединяются по or)
# ---------------------------------------------------------------------------


def test_prepare_existing_artifacts_blocked_without_overwrite(
    signing_profile: Path,
    tmp_path: Path, cli_key: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    """Без --overwrite существующие артефакты дают BLOCKED и код 3."""
    src = input_file(tmp_path, SYNTH_TEXT)
    out_dir = tmp_path / "out"

    assert _run_prepare(signing_profile, str(src), "--out", str(out_dir)) == 0
    capsys.readouterr()

    code = _run_prepare(signing_profile, str(src), "--out", str(out_dir))

    captured = capsys.readouterr()
    assert code == 3
    assert captured.err == (
        "BLOCKED: Output file(s) already exist: prompt.txt, "
        "route.json, manifest.json, route.json.sig. Use --overwrite to allow "
        "replacement.\n"
    )


def test_prepare_overwrite_flag_allows_replacement(
    signing_profile: Path,
    tmp_path: Path, cli_key: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI-флаг --overwrite разрешает замену артефактов."""
    src = input_file(tmp_path, SYNTH_TEXT)
    out_dir = tmp_path / "out"

    assert _run_prepare(signing_profile, str(src), "--out", str(out_dir)) == 0
    capsys.readouterr()

    code = _run_prepare(signing_profile, str(src), "--out", str(out_dir), "--overwrite")

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == _expected_ok_line(out_dir)


def test_prepare_overwrite_from_routing_config_allows_replacement(
    signing_profile: Path,
    tmp_path: Path, cli_key: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    """overwrite: true из routing YAML разрешает замену без CLI-флага."""
    src = input_file(tmp_path, SYNTH_TEXT)
    out_dir = tmp_path / "out"
    routing = tmp_path / "routing.yaml"
    routing.write_text("overwrite: true\n", encoding="utf-8")

    assert _run_prepare(signing_profile, str(src), "--out", str(out_dir)) == 0
    capsys.readouterr()

    code = _run_prepare(
        signing_profile,
        str(src),
        "--out",
        str(out_dir),
        "--routing",
        str(routing),
    )

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == _expected_ok_line(out_dir)


# ---------------------------------------------------------------------------
# restore: отчёт, вывод, коды
# ---------------------------------------------------------------------------


def test_restore_report_lists_all_four_categories(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Отчёт stderr: missing, unknown, malformed, duplicated — точные строки."""
    reply = input_file(tmp_path, SYNTH_LLM_REPLY)
    route_path = tmp_path / "route.json"
    result = RestoreResult(
        restored_text="восстановлено",
        tokens_expected={"EMAIL_1", "EMAIL_2", "EMAIL_3"},
        tokens_found={"EMAIL_1"},
        tokens_missing={"EMAIL_2"},
        tokens_unknown={"HOST_9"},
        tokens_malformed=["email_1"],
        tokens_duplicated={"EMAIL_1"},
        warnings=["Токен отсутствует в ответе LLM: EMAIL_2"],
        strict=False,
    )

    with patch("privacy_gateway.restore.restore_text", return_value=result):
        code = run_cli(
            "restore",
            str(reply),
            "--route",
            str(route_path),
            "--lenient",
        )

    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == (
        "WARNING: Токен отсутствует в ответе LLM: EMAIL_2\n"
        "Restored: 1/3 tokens\n"
        "  Missing from response: 1 (['EMAIL_2'])\n"
        "  Unknown tokens: 1 (['HOST_9'])\n"
        "  Malformed candidates: 1 (['email_1'])\n"
        "  Duplicate tokens: 1 (['EMAIL_1'])\n"
    )


def test_restore_manifest_override_is_passed_through(
    signing_profile: Path,
    tmp_path: Path,
) -> None:
    """CLI передаёт выбранный manifest в restore_text(manifest_path_override=)."""
    reply = input_file(tmp_path, SYNTH_LLM_REPLY)
    route_path = tmp_path / "route.json"
    manifest_path = tmp_path / "other-manifest.json"
    mock_restore: MagicMock = MagicMock(return_value=_empty_restore_result())

    with patch("privacy_gateway.restore.restore_text", mock_restore):
        code = run_cli(
            "restore",
            str(reply),
            "--route",
            str(route_path),
            "--signing-profile", str(signing_profile),
            "--manifest",
            str(manifest_path),
        )

    assert code == 0
    mock_restore.assert_called_once_with(
        llm_response=SYNTH_LLM_REPLY,
        route_path=route_path,
        manifest_path_override=manifest_path,
        strict=True,
        signing_profile_dir=signing_profile,
        legacy_unsigned=False,
        response_had_bom=False,
        response_requires_json=False,
    )


def test_restore_stdout_has_no_added_newline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Без --out результат печатается print(..., end='') без перевода строки."""
    reply = input_file(tmp_path, SYNTH_LLM_REPLY)
    route_path = tmp_path / "route.json"
    result = _empty_restore_result("текст без перевода строки")

    with patch("privacy_gateway.restore.restore_text", return_value=result):
        code = run_cli("restore", str(reply), "--route", str(route_path))

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == "текст без перевода строки"


def test_restore_stdout_preserves_own_trailing_newline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Собственный перевод строки в тексте не удваивается печатью."""
    reply = input_file(tmp_path, SYNTH_LLM_REPLY)
    route_path = tmp_path / "route.json"
    result = _empty_restore_result("текст с переводом\n")

    with patch("privacy_gateway.restore.restore_text", return_value=result):
        code = run_cli("restore", str(reply), "--route", str(route_path))

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == "текст с переводом\n"


def test_restore_out_prints_ok_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """С --out результат пишется в файл, stdout — точная строка OK."""
    reply = input_file(tmp_path, SYNTH_LLM_REPLY)
    route_path = tmp_path / "route.json"
    out_path = tmp_path / "restored.txt"
    result = _empty_restore_result("итоговый текст")

    with patch("privacy_gateway.restore.restore_text", return_value=result):
        code = run_cli(
            "restore",
            str(reply),
            "--route",
            str(route_path),
            "--out",
            str(out_path),
        )

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == f"OK: {out_path}\n"
    assert out_path.read_text(encoding="utf-8") == "итоговый текст"


def test_restore_existing_out_without_overwrite_maps_to_code_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Существующий --out без --overwrite → код 3, файл не изменён."""
    reply = input_file(tmp_path, SYNTH_LLM_REPLY)
    route_path = tmp_path / "route.json"
    out_path = tmp_path / "restored.txt"
    out_path.write_text("исходное содержимое", encoding="utf-8")
    result = _empty_restore_result("новый текст")

    with patch("privacy_gateway.restore.restore_text", return_value=result):
        code = run_cli(
            "restore",
            str(reply),
            "--route",
            str(route_path),
            "--out",
            str(out_path),
        )

    captured = capsys.readouterr()
    assert code == 3
    assert captured.err == (
        "Restored: 0/0 tokens\nError: File already exists: "
        f"{out_path}"
        ". Use --overwrite to replace it.\n"
    )
    assert captured.out == ""
    assert out_path.read_text(encoding="utf-8") == "исходное содержимое"
    assert "новый текст" not in captured.out
    assert "новый текст" not in captured.err


def test_restore_write_error_maps_to_code_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """ConfigurationError из write_restored даёт код 3 (#28, ADR-31).

    Отказ записи результата — ожидаемый операционный отказ окружения,
    а не непредвиденная внутренняя ошибка. Текст stderr не меняется.
    """
    reply = input_file(tmp_path, SYNTH_LLM_REPLY)
    route_path = tmp_path / "route.json"
    out_path = tmp_path / "restored.txt"
    result = _empty_restore_result("секретный результат")

    with patch("privacy_gateway.restore.restore_text", return_value=result):
        with patch(
            "privacy_gateway.restore.write_restored",
            side_effect=ConfigurationError("нет доступа к каталогу"),
        ):
            code = run_cli(
                "restore",
                str(reply),
                "--route",
                str(route_path),
                "--out",
                str(out_path),
            )

    captured = capsys.readouterr()
    assert code == 3
    assert captured.err == (
        "Restored: 0/0 tokens\nWrite error: нет доступа к каталогу\n"
    )
    assert captured.out == ""
    assert "секретный результат" not in captured.err


def test_restore_input_error_maps_to_code_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Недоступный входной файл → код 3 и точная строка stderr."""
    missing = tmp_path / "missing.txt"
    route_path = tmp_path / "route.json"

    code = run_cli("restore", str(missing), "--route", str(route_path))

    captured = capsys.readouterr()
    assert code == 3
    assert captured.err == (
        "Cannot read LLM response: Cannot access file: 'missing.txt'.\n"
    )
    assert captured.out == ""


def test_restore_configuration_error_maps_to_code_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """ConfigurationError из restore_text → код 3."""
    reply = input_file(tmp_path, SYNTH_LLM_REPLY)
    route_path = tmp_path / "route.json"

    with patch(
        "privacy_gateway.restore.restore_text",
        side_effect=ConfigurationError("route.json повреждён"),
    ):
        code = run_cli("restore", str(reply), "--route", str(route_path))

    captured = capsys.readouterr()
    assert code == 3
    assert captured.err == "Configuration error: route.json повреждён\n"
    assert captured.out == ""


def test_restore_restore_error_maps_to_code_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """RestoreError из restore_text → код 3."""
    reply = input_file(tmp_path, SYNTH_LLM_REPLY)
    route_path = tmp_path / "route.json"

    with patch(
        "privacy_gateway.restore.restore_text",
        side_effect=RestoreError("route.json не найден"),
    ):
        code = run_cli("restore", str(reply), "--route", str(route_path))

    captured = capsys.readouterr()
    assert code == 3
    assert captured.err == "Restore error: route.json не найден\n"
    assert captured.out == ""


def test_restore_keystore_error_maps_to_code_4(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """KeystoreError из restore_text → код 4, ключ не выводится."""
    reply = input_file(tmp_path, SYNTH_LLM_REPLY)
    route_path = tmp_path / "route.json"

    with patch(
        "privacy_gateway.restore.restore_text",
        side_effect=KeystoreError("ключ не найден"),
    ):
        code = run_cli("restore", str(reply), "--route", str(route_path))

    captured = capsys.readouterr()
    assert code == 4
    assert captured.err == "Key-store error: ключ не найден\n"
    assert not KEY_MATERIAL_RE.search(captured.err)


def test_restore_strict_error_maps_to_code_5(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """RestoreStrictError из restore_text → код 5 (ADR-21)."""
    reply = input_file(tmp_path, SYNTH_LLM_REPLY)
    route_path = tmp_path / "route.json"

    with patch(
        "privacy_gateway.restore.restore_text",
        side_effect=RestoreStrictError("неизвестный токен"),
    ):
        code = run_cli("restore", str(reply), "--route", str(route_path))

    captured = capsys.readouterr()
    assert code == 5
    assert captured.err == "Strict token rejection: неизвестный токен\n"
    assert captured.out == ""


# ---------------------------------------------------------------------------
# key rotate и `pgw key` без подкоманды
# ---------------------------------------------------------------------------


def test_key_rotate_success(
    fernet_key: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    """key rotate: код 0, точный stdout, ключевой материал не выводится."""
    with patch("privacy_gateway.keystore.rotate_key", return_value=fernet_key):
        code = run_cli("key", "rotate")

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == (
        "Rotation completed. The new key is active. The previous key "
        "is retained to read manifests from the previous generation.\n"
    )
    assert captured.err == ""
    assert not KEY_MATERIAL_RE.search(captured.out)


def test_key_rotate_key_not_found_maps_to_code_4(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """key rotate без ключа → код 4 и точная строка stderr."""
    with patch(
        "privacy_gateway.keystore.rotate_key",
        side_effect=KeyNotFoundError("активный ключ отсутствует"),
    ):
        code = run_cli("key", "rotate")

    captured = capsys.readouterr()
    assert code == 4
    assert captured.err == (
        "Key not found. Run 'pgw key create' first. Details: активный"
        " ключ отсутствует\n"
    )
    assert captured.out == ""


def test_key_rotate_keystore_error_maps_to_code_4(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """key rotate при ошибке keystore → код 4 и точная строка stderr."""
    with patch(
        "privacy_gateway.keystore.rotate_key",
        side_effect=KeystoreError("небезопасный backend"),
    ):
        code = run_cli("key", "rotate")

    captured = capsys.readouterr()
    assert code == 4
    assert captured.err == "Key-store error: небезопасный backend\n"
    assert captured.out == ""
    assert not KEY_MATERIAL_RE.search(captured.err)


def test_key_without_subcommand_exits_with_code_3(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`pgw key` без подкоманды — usage error: код 3, stdout пуст (ADR-30).

    До #30 ветка в main() вызывала parser.parse_args(["key", "--help"]),
    help-action завершал процесс кодом 0, а sys.exit(1) был недостижим.
    После required=True отсутствие подкоманды обрабатывает argparse,
    а _parse_args() транслирует usage error в код 3 (ADR-29).
    """
    code = run_cli("key")
    captured = capsys.readouterr()
    assert code == 3
    assert captured.out == ""
    assert captured.err.startswith("usage: pgw key")
    assert "error" in captured.err


# ---------------------------------------------------------------------------
# argparse: usage error -> код 3 (#26, ADR-29)
# ---------------------------------------------------------------------------


_USAGE_ERROR_CASES = [
    pytest.param(("prepare",), id="missing-positional"),
    pytest.param(("restore", "REPLY"), id="missing-required-option"),
    pytest.param(("--unknown-option",), id="unknown-option"),
    pytest.param(("unknown-command",), id="unknown-command"),
    pytest.param((), id="missing-command"),
    pytest.param(("key",), id="missing-key-subcommand"),
    pytest.param(("key", "unknown"), id="unknown-key-subcommand"),
]


@pytest.mark.parametrize("argv", _USAGE_ERROR_CASES)
def test_argparse_usage_error_exits_with_code_3(
    argv: tuple[str, ...],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Ошибка разбора argv завершает CLI кодом 3, а не 2 (#26, ADR-29).

    Осознанная смена контракта: код 2 остаётся только за PENDING.
    """
    resolved = tuple(
        str(input_file(tmp_path, SYNTH_LLM_REPLY)) if item == "REPLY" else item
        for item in argv
    )

    code = run_cli(*resolved)

    captured = capsys.readouterr()
    assert code == 3
    assert captured.out == ""
    assert captured.err.startswith("usage: pgw")
    assert "error:" in captured.err


def test_argparse_usage_error_stderr_is_byte_identical(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Переопределяется только код завершения: stderr argparse не меняется."""
    from privacy_gateway.cli import _build_parser

    with patch.object(sys, "argv", ["pgw", "prepare"]):
        parser = _build_parser()
        with pytest.raises(SystemExit) as raw_exc:
            parser.parse_args(["prepare"])
    raw_err = capsys.readouterr().err
    assert exit_code(raw_exc.value) == 2

    code = run_cli("prepare")
    cli_err = capsys.readouterr().err

    assert code == 3
    assert cli_err == raw_err


def test_argparse_usage_error_code_3_in_subprocess(tmp_path: Path) -> None:
    """Код 3 виден вызывающему процессу, а не только через SystemExit."""
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "from privacy_gateway.cli import main; main()",
            "prepare",
        ],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )

    assert proc.returncode == 3
    assert proc.stdout == ""
    assert "usage:" in proc.stderr


def test_help_exits_with_code_0(capsys: pytest.CaptureFixture[str]) -> None:
    """``--help`` не затронут перехватом: код 0 (страховка от широкого catch)."""
    code = run_cli("--help")

    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""


def test_key_help_exits_with_code_0(capsys: pytest.CaptureFixture[str]) -> None:
    """Явный `pgw key --help` остаётся успешным кодом 0 (ADR-30)."""
    code = run_cli("key", "--help")
    captured = capsys.readouterr()
    assert code == 0
    assert captured.out != ""
    assert captured.err == ""


def test_key_without_subcommand_code_3_in_subprocess(tmp_path: Path) -> None:
    """Реальный код процесса для `pgw key` равен 3, а не только SystemExit.code."""
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "from privacy_gateway.cli import main; main()",
            "key",
        ],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert proc.returncode == 3
    assert proc.stdout == ""
    assert "usage:" in proc.stderr


def test_restore_mkdir_failure_maps_to_code_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Отказ создания родительского каталога --out → код 3 (#36, ADR-33).

    Реальный write_restored доходит до подменённого Path.mkdir; права
    файловой системы не меняются, поэтому тест стабилен и на Windows.
    """
    reply = input_file(tmp_path, SYNTH_LLM_REPLY)
    route_path = tmp_path / "route.json"
    out_path = tmp_path / "nested" / "restored.txt"
    result = _empty_restore_result("секретный результат")
    real_mkdir = Path.mkdir

    def fake_mkdir(self: Path, *args: Any, **kwargs: Any) -> None:
        if self == out_path.parent:
            raise PermissionError("mkdir denied")
        real_mkdir(self, *args, **kwargs)

    with patch("privacy_gateway.restore.restore_text", return_value=result):
        with patch.object(Path, "mkdir", fake_mkdir):
            code = run_cli(
                "restore",
                str(reply),
                "--route",
                str(route_path),
                "--out",
                str(out_path),
            )

    captured = capsys.readouterr()
    assert code == 3
    assert captured.err == (
        "Restored: 0/0 tokens\nWrite error: Could not write the r"
        "esult to "
        f"{out_path}"
        ": mkdir denied\n"
    )
    assert captured.out == ""
    assert "секретный результат" not in captured.err
    assert not out_path.parent.exists()
