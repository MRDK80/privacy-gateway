"""Epic #433 local RU/EN acceptance demo using synthetic data and keys."""

import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from privacy_gateway import GatewayConfig, IntegrityError, PrivacyGateway
from tests.conftest import run_cli


@pytest.mark.parametrize("language", ["ru", "en"])
def test_signed_round_trip_and_refusal(
    language: str,
    signing_profile: Path,
    tmp_path: Path,
    fernet_key: bytes,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("privacy_gateway.pipeline.get_key", lambda: fernet_key)
    monkeypatch.setattr("privacy_gateway.keystore.get_key", lambda: fernet_key)
    monkeypatch.setattr("privacy_gateway.restore.get_all_keys", lambda: [fernet_key])
    prefix = "Отправьте ответ " if language == "ru" else "Send a reply to "
    original = prefix + "owner@example.test"
    alternate = prefix + "other@example.test"
    gateway = PrivacyGateway(
        GatewayConfig(workspace_dir=tmp_path, signing_profile_dir=signing_profile)
    )
    pair = gateway.prepare(original)
    other = gateway.prepare(alternate)
    try:
        assert original != pair.text and pair.text == other.text
        assert gateway.restore(pair.text, context=pair.context).text == original

        route = pair.context._route_path
        manifest = route.with_name("manifest.json")
        reply = tmp_path / "reply.txt"
        output = tmp_path / "output.txt"
        reply.write_text(pair.text, encoding="utf-8")
        args = (
            "--json",
            "restore",
            str(reply),
            "--route",
            str(route),
            "--out",
            str(output),
            "--signing-profile",
            str(signing_profile),
        )
        assert run_cli(*args) == 0
        assert output.read_text(encoding="utf-8") == original
        output.unlink()
        capsys.readouterr()

        substitute = other.context._route_path.with_name("manifest.json").read_bytes()
        manifest.write_bytes(substitute)
        metadata = json.loads(route.read_bytes())
        metadata["manifest_sha256"] = hashlib.sha256(substitute).hexdigest()
        route.write_text(json.dumps(metadata), encoding="utf-8")
        with patch("privacy_gateway.restore.get_all_keys") as decrypt_keys:
            with pytest.raises(IntegrityError):
                gateway.restore(pair.text, context=pair.context)
            assert run_cli(*args) == 3
            captured = capsys.readouterr()
            assert json.loads(captured.out)["error"]["code"] == "configuration_error"
            assert original not in captured.out + captured.err
            assert alternate not in captured.out + captured.err
            assert not output.exists()
            decrypt_keys.assert_not_called()
    finally:
        gateway.discard(pair.context)
        gateway.discard(other.context)


def test_legacy_digest_diagnostics_are_redacted(
    signing_profile: Path,
    tmp_path: Path,
    fernet_key: bytes,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import traceback

    monkeypatch.setattr("privacy_gateway.keystore.get_key", lambda: fernet_key)
    gateway = PrivacyGateway(
        GatewayConfig(workspace_dir=tmp_path, signing_profile_dir=signing_profile)
    )
    pair = gateway.prepare("Synthetic email owner@example.test")
    marker = "synthetic-sensitive-field"
    try:
        route = pair.context._route_path
        metadata = json.loads(route.read_bytes())
        metadata.update(format_version="1.1", manifest_sha256=marker)
        route.write_text(json.dumps(metadata), encoding="utf-8")
        reply = tmp_path / "reply.txt"
        reply.write_text(pair.text, encoding="utf-8")
        assert (
            run_cli("restore", str(reply), "--route", str(route), "--legacy-unsigned")
            == 3
        )
        captured = capsys.readouterr()
        assert marker not in captured.err + captured.out
        with pytest.raises(IntegrityError) as failure:
            gateway.restore(pair.text, context=pair.context, legacy_unsigned=True)
        assert marker not in "".join(traceback.format_exception(failure.value))
    finally:
        gateway.discard(pair.context)
