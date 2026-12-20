"""Тесты границы OSError в write_restored: подготовка каталога (#36, ADR-33).

Проверяется, что отказ создания родительского каталога — ожидаемый отказ
записи (ConfigurationError), а не-OSError по-прежнему проходит наружу.
Реальные права не меняются: patch адресный, тесты стабильны на Windows.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

import pytest

from privacy_gateway.models import ConfigurationError
from privacy_gateway.restore import write_restored

PLAINTEXT = "Иванов Иван, ivan@example.com"


def _fail_mkdir_for(
    monkeypatch: pytest.MonkeyPatch,
    target: Path,
    exc: BaseException,
) -> None:
    """Подменить Path.mkdir только для target, остальные пути не трогать."""
    real_mkdir = Path.mkdir

    def fake_mkdir(self: Path, *args: Any, **kwargs: Any) -> None:
        if self == target:
            raise exc
        real_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", fake_mkdir)


def _spy_mkstemp(monkeypatch: pytest.MonkeyPatch, calls: list[object]) -> None:
    real_mkstemp = tempfile.mkstemp

    def fake_mkstemp(*args: Any, **kwargs: Any) -> tuple[int, str]:
        calls.append(kwargs)
        return real_mkstemp(*args, **kwargs)

    monkeypatch.setattr(tempfile, "mkstemp", fake_mkstemp)


def test_mkdir_oserror_becomes_configuration_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out_path = tmp_path / "nested" / "restored.txt"
    _fail_mkdir_for(monkeypatch, out_path.parent, PermissionError("mkdir denied"))
    calls: list[object] = []
    _spy_mkstemp(monkeypatch, calls)

    with pytest.raises(ConfigurationError) as excinfo:
        write_restored(PLAINTEXT, out_path)

    assert str(excinfo.value) == (
        f'Could not write the result to {out_path}: mkdir denied'
    )
    assert isinstance(excinfo.value.__cause__, PermissionError)
    assert calls == []
    assert not out_path.parent.exists()
    assert list(tmp_path.iterdir()) == []
    assert PLAINTEXT not in str(excinfo.value)


def test_mkdir_non_oserror_propagates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out_path = tmp_path / "nested" / "restored.txt"
    _fail_mkdir_for(monkeypatch, out_path.parent, RuntimeError("boom"))

    with pytest.raises(RuntimeError, match="boom"):
        write_restored(PLAINTEXT, out_path)

    assert not out_path.exists()
    assert list(tmp_path.iterdir()) == []


def test_missing_parent_directories_are_still_created(tmp_path: Path) -> None:
    out_path = tmp_path / "deep" / "nested" / "restored.txt"

    write_restored(PLAINTEXT, out_path)

    assert out_path.read_text(encoding="utf-8") == PLAINTEXT
    assert list(out_path.parent.glob(".pgw_restore_*")) == []


@pytest.mark.parametrize("ending", ["\n", "\r\n", "\r", "\n\r\n"])
def test_write_restored_preserves_line_endings(
    tmp_path: Path, ending: str
) -> None:
    text = "RU: Анна" + ending + "EN: Anna" + ending
    out_path = tmp_path / "restored.txt"

    write_restored(text, out_path)

    assert out_path.read_bytes() == text.encode("utf-8")


def test_write_restored_failure_does_not_publish_newline_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_path = tmp_path / "restored.txt"
    original = b"original\r\n"
    out_path.write_bytes(original)

    def reject_replace(*_args: object) -> None:
        raise PermissionError("replace denied")

    monkeypatch.setattr("privacy_gateway.restore.os.replace", reject_replace)
    with pytest.raises(ConfigurationError):
        write_restored("RU: Анна\r\nEN: Anna\n", out_path, overwrite=True)

    assert out_path.read_bytes() == original
    assert list(tmp_path.glob(".pgw_restore_*")) == []
