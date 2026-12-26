"""Public strict CSV preparation and restoration coverage for ADR-596."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path

import pytest

from allonym import DetectionError, GatewayConfig, PrivacyGateway, StrictTokenError
from tests.conftest import run_cli

_SOURCE = (
    'id,note,contact\r\n'
    '001,"Строка, ""А""\nПродолжение",sam@example.test\r\n'
    '002,Public,\r\n'
)


def _rows(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text, newline=""), strict=True))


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


def test_library_restores_cells_after_requoting(gateway: PrivacyGateway) -> None:
    prepared = gateway.prepare(_SOURCE, input_format="csv")
    try:
        protected = _rows(prepared.text)
        assert protected == [
            ["id", "note", "contact"],
            ["001", 'Строка, "А"\nПродолжение', "[EMAIL_1]"],
            ["002", "Public", ""],
        ]
        response = io.StringIO(newline="")
        writer = csv.writer(response, quoting=csv.QUOTE_ALL, lineterminator="\n")
        writer.writerows(protected)
        assert response.getvalue() != prepared.text
        restored = gateway.restore(response.getvalue(), context=prepared.context)
        assert _rows(restored.text) == _rows(_SOURCE)
    finally:
        gateway.discard(prepared.context)


@pytest.mark.parametrize("change", ["cell", "row_order", "column_order", "header"])
def test_library_rejects_modified_cells_before_manifest_access(
    gateway: PrivacyGateway, monkeypatch: pytest.MonkeyPatch, change: str,
) -> None:
    prepared = gateway.prepare(_SOURCE, input_format="csv")
    try:
        rows = _rows(prepared.text)
        if change == "cell":
            rows[2][1] = "Modified"
        elif change == "row_order":
            rows[1], rows[2] = rows[2], rows[1]
        elif change == "column_order":
            rows = [list(reversed(row)) for row in rows]
        else:
            rows[0][1] = "Title"
        response = io.StringIO(newline="")
        csv.writer(response).writerows(rows)

        def unexpected_manifest(*_args: object) -> bytes:
            pytest.fail("Changed CSV must be rejected before manifest access")

        monkeypatch.setattr("allonym.restore.read_signed_manifest", unexpected_manifest)
        with pytest.raises(StrictTokenError):
            gateway.restore(response.getvalue(), context=prepared.context)
    finally:
        gateway.discard(prepared.context)


@pytest.mark.parametrize(
    "source",
    [
        "sam@example.test,note\nid,Public",
        "id,note\n1,＋synthetic",
        'id,note\n1,a"b',
        "id,note\n1,[",
        "id,note\n1,[EMAIL_1]",
    ],
)
def test_library_refuses_unsafe_or_invalid_input(
    gateway: PrivacyGateway, source: str,
) -> None:
    with pytest.raises(DetectionError):
        gateway.prepare(source, input_format="csv")


def test_cli_signed_csv_completes_and_rejects_edited_response(
    tmp_path: Path, signing_profile: Path, capsysbinary: pytest.CaptureFixture[bytes],
) -> None:
    source = tmp_path / "source.csv"
    source.write_bytes(_SOURCE.encode("utf-8"))
    out = tmp_path / "prepared"
    auth = ("--signing-profile", str(signing_profile))
    assert run_cli(
        "prepare", str(source), "--input-format", "csv", "--out", str(out), *auth,
    ) == 0
    route_path = out / "route.json"
    route = json.loads(route_path.read_bytes())
    protected = (out / "prompt.txt").read_bytes()
    assert route["format_version"] == "2.3"
    assert route["document_format"] == "csv"
    assert route["csv_table_sha256"] == hashlib.sha256(protected).hexdigest()

    response = tmp_path / "response.csv"
    response.write_bytes(protected)
    restored = tmp_path / "restored.csv"
    args = ("restore", str(response), "--route", str(route_path), *auth)
    assert run_cli(*args, "--out", str(restored)) == 0
    assert _rows(restored.read_bytes().decode("utf-8")) == _rows(_SOURCE)

    capsysbinary.readouterr()
    assert run_cli(*args) == 0
    assert capsysbinary.readouterr().out == restored.read_bytes()

    changed = tmp_path / "changed.csv"
    response.write_bytes(protected.replace(b"Public", b"Changed"))
    assert run_cli(*args, "--out", str(changed), "--lenient") == 5
    assert not changed.exists()
