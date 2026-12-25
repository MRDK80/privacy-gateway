"""Installed public command identities for the Allonym rename (#569)."""

from __future__ import annotations

import importlib.metadata
import json
import os
import subprocess
import sys
import sysconfig
from pathlib import Path
from unittest.mock import patch

import pytest

import allonym
from allonym import cli


def _entrypoint(name: str) -> Path:
    suffix = ".exe" if sys.platform == "win32" else ""
    return Path(sysconfig.get_path("scripts")) / (name + suffix)


def _run(name: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(_entrypoint(name)), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
        check=False,
    )


def test_installed_distribution_exposes_both_entrypoints_and_one_version() -> None:
    distribution = importlib.metadata.distribution("allonym")
    assert distribution.version == allonym.__version__
    scripts = {
        entry.name: entry.value
        for entry in distribution.entry_points
        if entry.group == "console_scripts"
    }
    assert scripts == {
        "allonym": "allonym.bootstrap:main",
        "pgw": "allonym.bootstrap:main",
    }
    for name in scripts:
        assert _entrypoint(name).is_file()


@pytest.mark.parametrize("name", ["allonym", "pgw"])
def test_installed_help_names_invoked_alias(name: str) -> None:
    result = _run(name, "--help")
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert result.stdout.startswith(f"usage: {name} ")
    assert "Allonym" in result.stdout


def test_installed_describe_only_changes_program_identity() -> None:
    catalogs = {}
    for name in ("allonym", "pgw"):
        result = _run(name, "--describe")
        assert result.returncode == 0, result.stderr
        assert result.stderr == ""
        catalog = json.loads(result.stdout)
        assert catalog["program"] == name
        catalogs[name] = catalog
    catalogs["allonym"].pop("program")
    catalogs["pgw"].pop("program")
    assert catalogs["allonym"] == catalogs["pgw"]


@pytest.mark.parametrize("args", [("--json", "doctor"), ("--version",)])
def test_installed_aliases_share_safe_refusals(args: tuple[str, ...]) -> None:
    results = {name: _run(name, *args) for name in ("allonym", "pgw")}
    assert results["allonym"].returncode == results["pgw"].returncode == 3
    if args[0] == "--json":
        assert results["allonym"].stderr == results["pgw"].stderr == ""
        assert json.loads(results["allonym"].stdout) == json.loads(
            results["pgw"].stdout
        )
    else:
        assert results["allonym"].stdout == results["pgw"].stdout == ""
        for name, result in results.items():
            assert f"usage: {name}" in result.stderr


@pytest.mark.parametrize("name", ["allonym", "pgw"])
def test_missing_key_hint_names_invoked_alias_without_real_keyring(
    name: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with (
        patch("allonym.keystore.key_exists", return_value=False),
        patch.object(sys, "argv", [name, "key", "status"]),
        pytest.raises(SystemExit) as exc_info,
    ):
        cli.main()
    assert exc_info.value.code == 3
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"Key not found. Run '{name} key create'.\n"
