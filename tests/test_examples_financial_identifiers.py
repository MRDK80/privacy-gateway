"""Run the actual #491 example with an isolated signing profile and keyring."""

import runpy
from pathlib import Path
from unittest.mock import patch

import pytest

EXAMPLE = (
    Path(__file__).resolve().parents[1] / "examples" / "07_financial_identifiers.py"
)


def test_financial_example_reports_all_invariants(
    signing_profile: Path,
    fernet_key: bytes,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("PGW_EXAMPLE_SIGNING_PROFILE", str(signing_profile))
    with (
        patch("privacy_gateway.keystore.get_key", return_value=fernet_key),
        patch("privacy_gateway.restore.get_all_keys", return_value=[fernet_key]),
        pytest.raises(SystemExit) as stopped,
    ):
        runpy.run_path(str(EXAMPLE), run_name="__main__")

    assert stopped.value.code == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.splitlines() == [
        "ru_protection_and_restore_exact=True",
        "en_protection_and_restore_exact=True",
        "insufficient_context_unchanged=True",
        "conflicting_context_blocked=True",
        "workspace_clean=True",
    ]
