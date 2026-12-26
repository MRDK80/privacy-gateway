"""Public strict TSV preparation and restoration coverage for ADR-597."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from allonym import DetectionError, GatewayConfig, PrivacyGateway, StrictTokenError
from allonym.artifact_signing import (
    ArtifactIntegrityError,
    sign_route,
    signature_path,
)
from allonym.artifact_signing import signing_profile as load_signing_profile
from allonym.restore import restore_text
from tests.conftest import run_cli

_SOURCE = (
    "id\tописание\tcontact\n"
    "001\tПапка\\tА, копия\tsam@example.test\n"
    "002\t Public \t"
)


@pytest.fixture(autouse=True)
def synthetic_keys(monkeypatch: pytest.MonkeyPatch, fernet_key: bytes) -> None:
    monkeypatch.setattr("allonym.cli.get_key", lambda: fernet_key)
    monkeypatch.setattr("allonym.keystore.get_key", lambda: fernet_key)
    monkeypatch.setattr("allonym.restore.get_all_keys", lambda: [fernet_key])


@pytest.fixture()
def gateway(tmp_path: Path, signing_profile: Path) -> PrivacyGateway:
    return PrivacyGateway(GatewayConfig(
        signing_profile_dir=signing_profile, workspace_dir=tmp_path / "workspace",
        strict=False,
    ))


def test_library_restores_after_changing_record_breaks(gateway: PrivacyGateway) -> None:
    prepared = gateway.prepare(_SOURCE, input_format="tsv")
    try:
        protected = _SOURCE.replace("sam@example.test", "[EMAIL_1]")
        assert prepared.text == protected.replace("\n", "\r\n") + "\r\n"
        restored = gateway.restore(protected, context=prepared.context)
        assert restored.text == _SOURCE.replace("\n", "\r\n") + "\r\n"
        assert restored.tokens_restored == 1
    finally:
        gateway.discard(prepared.context)


@pytest.mark.parametrize("change", ["cell", "row_order", "column_order", "header"])
def test_library_refuses_changes_before_manifest_access(
    gateway: PrivacyGateway, monkeypatch: pytest.MonkeyPatch, change: str,
) -> None:
    prepared = gateway.prepare(_SOURCE, input_format="tsv")
    try:
        records = prepared.text.removesuffix("\r\n").split("\r\n")
        rows = [record.split("\t") for record in records]
        if change == "cell":
            rows[2][1] = "Modified"
        elif change == "row_order":
            rows[1], rows[2] = rows[2], rows[1]
        elif change == "column_order":
            rows = [list(reversed(row)) for row in rows]
        else:
            rows[0][1] = "Title"

        def unexpected_manifest(*_args: object) -> bytes:
            pytest.fail("Changed TSV must be rejected before manifest access")

        monkeypatch.setattr("allonym.restore.read_signed_manifest", unexpected_manifest)
        response = "\n".join("\t".join(row) for row in rows)
        with pytest.raises(StrictTokenError):
            gateway.restore(response, context=prepared.context)
    finally:
        gateway.discard(prepared.context)


@pytest.mark.parametrize(
    "source",
    [
        'id\tnote\n1\t"one\ttwo\nthree"',
        "id\tnote\n1\t ＋synthetic",
        "id\tnote\n1\t[",
        "sam@example.test\tnote\n1\tPublic",
    ],
)
def test_library_blocks_unsafe_tsv(gateway: PrivacyGateway, source: str) -> None:
    with pytest.raises(DetectionError):
        gateway.prepare(source, input_format="tsv")


def test_cli_round_trip_and_signed_format_binding(
    tmp_path: Path, signing_profile: Path, capsysbinary: pytest.CaptureFixture[bytes],
) -> None:
    source = tmp_path / "source.tsv"
    source.write_bytes(_SOURCE.encode("utf-8"))
    out = tmp_path / "prepared"
    auth = ("--signing-profile", str(signing_profile))
    assert run_cli(
        "prepare", str(source), "--input-format", "tsv", "--out", str(out), *auth,
    ) == 0
    route_path = out / "route.json"
    route = json.loads(route_path.read_bytes())
    protected = (out / "prompt.txt").read_bytes()
    assert route["format_version"] == "2.4"
    assert route["document_format"] == "tsv"
    assert route["tsv_table_sha256"] == hashlib.sha256(protected).hexdigest()
    assert "csv_table_sha256" not in route

    response = tmp_path / "response.tsv"
    response.write_bytes(protected.replace(b"\r\n", b"\n").removesuffix(b"\n"))
    restored = tmp_path / "restored.tsv"
    args = ("restore", str(response), "--route", str(route_path), *auth)
    assert run_cli(*args, "--out", str(restored)) == 0
    assert restored.read_bytes() == (_SOURCE.replace("\n", "\r\n") + "\r\n").encode()

    capsysbinary.readouterr()
    assert run_cli(*args) == 0
    assert capsysbinary.readouterr().out == restored.read_bytes()

    declined = tmp_path / "declined.tsv"
    response.write_bytes(protected.replace(b"Public", b"Changed"))
    assert run_cli(*args, "--out", str(declined), "--lenient") == 5
    assert not declined.exists()

    csv = tmp_path / "response.csv"
    csv.write_bytes(protected)
    assert run_cli(
        "restore", str(csv), "--route", str(route_path), "--out", str(declined), *auth,
    ) != 0
    assert not declined.exists()


def test_signed_tsv_route_requires_its_own_table_digest(
    tmp_path: Path, signing_profile: Path,
) -> None:
    source = tmp_path / "source.tsv"
    source.write_bytes(_SOURCE.encode("utf-8"))
    out = tmp_path / "prepared"
    assert run_cli(
        "prepare", str(source), "--input-format", "tsv", "--out", str(out),
        "--signing-profile", str(signing_profile),
    ) == 0
    route_path = out / "route.json"
    route = json.loads(route_path.read_bytes())
    route["csv_table_sha256"] = route.pop("tsv_table_sha256")
    serialized = json.dumps(route).encode("utf-8")
    route_path.write_bytes(serialized)
    keys = load_signing_profile(signing_profile, out)
    signature_path(route_path).write_bytes(sign_route(keys, serialized))

    with pytest.raises(ArtifactIntegrityError):
        restore_text(
            (out / "prompt.txt").read_bytes().decode("utf-8"),
            route_path,
            signing_profile_dir=signing_profile,
        )


def test_cli_rejects_quoted_tsv_without_output(
    tmp_path: Path, signing_profile: Path,
) -> None:
    source = tmp_path / "source.tsv"
    source.write_bytes(b'id\tnote\n1\t"one\ttwo\nthree"')
    out = tmp_path / "prepared"
    assert run_cli(
        "prepare", str(source), "--input-format", "tsv", "--out", str(out),
        "--signing-profile", str(signing_profile),
    ) != 0
    assert not out.exists()
