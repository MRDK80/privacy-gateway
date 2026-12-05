"""Restoration of synthetic responses using signed structured JSON routes."""

import hashlib
import json
from pathlib import Path

import pytest

from privacy_gateway.artifact_signing import (
    ArtifactIntegrityError,
    sign_route,
    signature_path,
)
from privacy_gateway.artifact_signing import (
    signing_profile as open_signing_profile,
)
from privacy_gateway.manifest import build_manifest, serialize_manifest
from privacy_gateway.models import (
    ConfigurationError,
    EntityType,
    RestoreStrictError,
    TokenRecord,
)
from privacy_gateway.restore import RestoreError, restore_text
from tests.conftest import input_file, run_cli

ORIGINAL = 'Папка "А"\\Вход [TEXT_1]'


@pytest.fixture()
def route(
    tmp_path: Path,
    signing_profile: Path,
    fernet_key: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    monkeypatch.setattr("privacy_gateway.restore.get_all_keys", lambda: [fernet_key])
    record = TokenRecord("[EMAIL_1]", EntityType.EMAIL, "synthetic")
    manifest = serialize_manifest(
        build_manifest([record], [ORIGINAL], fernet_key)
    ).encode("utf-8")
    (tmp_path / "manifest.json").write_bytes(manifest)
    route_bytes = json.dumps({
        "format_version": "2.1",
        "document_format": "json",
        "status": "OK",
        "timestamp": "2026-12-05T00:00:00+00:00",
        "source_ref": "synthetic",
        "manifest_path": "manifest.json",
        "manifest_sha256": hashlib.sha256(manifest).hexdigest(),
        "token_count": 1,
        "token_counts_by_type": {"EMAIL": 1},
        "entity_count_detected": 1,
        "entity_count_tokenized": 1,
    }).encode("utf-8")
    route_path = tmp_path / "route.json"
    route_path.write_bytes(route_bytes)
    keys = open_signing_profile(signing_profile, tmp_path)
    signature_path(route_path).write_bytes(sign_route(keys, route_bytes))
    return route_path


def test_restore_values_once_without_altering_json_types(
    route: Path, signing_profile: Path
) -> None:
    result = restore_text(
        r'{"ru":"\u005bEMAIL_1]","en":["[EMAIL_1]",9007199254740993.25,true,null]}',
        route,
        signing_profile_dir=signing_profile,
    )
    assert result.restored_text is not None
    assert "Папка" not in repr(result)
    assert "9007199254740993.25" in result.restored_text
    restored = json.loads(result.restored_text, parse_float=str)
    assert restored == {
        "ru": ORIGINAL,
        "en": [ORIGINAL, "9007199254740993.25", True, None],
    }
    assert result.tokens_found == {"EMAIL_1"}
    assert result.tokens_duplicated == {"EMAIL_1"}
    assert result.tokens_missing_count == 0


@pytest.mark.parametrize(
    "response",
    [
        r'{"field":1,"\u0066ield":2}',
        r'"\ud800"',
        "NaN",
        "Infinity",
        "\ufeffnull",
        "[] true",
        "[" * 65 + "null" + "]" * 65,
        '"' + "é" * 262144 + '"',
        '"' + "[EMAIL_1]" * 30000 + '"',
    ],
)
def test_invalid_or_oversized_document_produces_no_result(
    route: Path, signing_profile: Path, response: str
) -> None:
    with pytest.raises(RestoreError, match="JSON"):
        restore_text(response, route, signing_profile_dir=signing_profile)


def test_token_in_object_name_is_rejected_even_in_lenient_mode(
    route: Path, signing_profile: Path
) -> None:
    with pytest.raises(RestoreStrictError, match="JSON"):
        restore_text(
            r'{"\u005bEMAIL_1]": 1}', route,
            strict=False, signing_profile_dir=signing_profile,
        )


def test_cli_lenient_restore_reports_counts_without_echoing_candidates(
    route: Path,
    signing_profile: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    response = input_file(
        tmp_path, '{"reply":"[EMAIL_1] [UNKNOWN_37] [synthetic private info]"}'
    )
    output = tmp_path / "restored.json"
    assert run_cli(
        "restore", str(response), "--route", str(route), "--out", str(output),
        "--signing-profile", str(signing_profile), "--lenient",
    ) == 0
    assert json.loads(output.read_text(encoding="utf-8")) == {
        "reply": f"{ORIGINAL} [UNKNOWN_37] [synthetic private info]",
    }
    report = capsys.readouterr().err
    assert "Unknown tokens: 1" in report
    assert "Malformed candidates: 1" in report
    assert "UNKNOWN_37" not in report
    assert "synthetic private info" not in report


def test_cli_rejects_bom_in_signed_json_mode(
    route: Path, signing_profile: Path, tmp_path: Path
) -> None:
    response = input_file(tmp_path, '\ufeff{"reply":"[EMAIL_1]"}')
    output = tmp_path / "restored.json"
    assert run_cli(
        "restore", str(response), "--route", str(route), "--out", str(output),
        "--signing-profile", str(signing_profile),
    ) == 3
    assert not output.exists()


@pytest.mark.parametrize("version,document_format", [("2.0", "json"), ("2.1", None)])
def test_route_revision_cannot_select_inconsistent_json_mode(
    route: Path, signing_profile: Path, version: str, document_format: str | None
) -> None:
    data = json.loads(route.read_bytes())
    data["format_version"] = version
    data["document_format"] = document_format
    raw = json.dumps(data).encode("utf-8")
    route.write_bytes(raw)
    keys = open_signing_profile(signing_profile, route.parent)
    signature_path(route).write_bytes(sign_route(keys, raw))
    with pytest.raises(ArtifactIntegrityError):
        restore_text("null", route, signing_profile_dir=signing_profile)


def test_json_route_is_not_accepted_as_legacy_unsigned(
    route: Path, signing_profile: Path
) -> None:
    with pytest.raises(ConfigurationError):
        restore_text(
            "null", route, signing_profile_dir=signing_profile, legacy_unsigned=True,
        )


@pytest.mark.parametrize("candidate", ["[[EMAIL_1]]", "[EMAIL_1", "EMAIL_1]"])
def test_malformed_json_tokens_never_substitute_a_partial_span(
    route: Path, signing_profile: Path, candidate: str
) -> None:
    response = json.dumps({"reply": candidate})
    with pytest.raises(RestoreStrictError, match="JSON"):
        restore_text(response, route, signing_profile_dir=signing_profile)

    restored = restore_text(
        response, route, strict=False, signing_profile_dir=signing_profile,
    )
    assert restored.restored_text is not None
    assert json.loads(restored.restored_text) == {"reply": candidate}
    assert restored.tokens_found_count == 0
    assert restored.tokens_malformed_count == 1
    assert all(candidate not in warning for warning in restored.warnings)


@pytest.mark.parametrize("suffix", [".txt", ".json"])
@pytest.mark.parametrize("contents", [b'"\xff"', b" " * 524_289])
def test_cli_read_limits_use_authenticated_json_error_category(
    route: Path,
    signing_profile: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    suffix: str,
    contents: bytes,
) -> None:
    response = tmp_path / f"response{suffix}"
    response.write_bytes(contents)
    output = tmp_path / "restored.json"
    assert run_cli(
        "--json", "restore", str(response), "--route", str(route),
        "--out", str(output), "--signing-profile", str(signing_profile),
    ) == 3
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "restore_error"
    assert not output.exists()
