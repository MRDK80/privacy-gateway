"""Synthetic installed-package migration check for issue #572.

Run with the Python interpreter inside a clean wheel, sdist or pipx install:

    python -I tools/verify_allonym_installed_matrix.py --root DIR --phase legacy-prepare
    python -I tools/verify_allonym_installed_matrix.py --root DIR --phase prepare
    python -I tools/verify_allonym_installed_matrix.py --root DIR --phase verify

The caller keeps DIR across reinstall/upgrade. Only synthetic values and a
file-backed fake keyring are used; no system keyring or network is accessed.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib
import importlib.metadata as metadata
import importlib.util
import io
import json
import os
import sys
from pathlib import Path
from types import ModuleType
from typing import cast
from unittest.mock import patch

SOURCES = {
    "text": "RU: письмо owner@example.test\r\nEN: reply owner@example.test\n",
    "json": '{"ru":"owner@example.test","en":["owner@example.test",7,true,null]}',
    "yaml": "ru: owner@example.test\nen:\n  - owner@example.test\n  - 7\n",
}
SUFFIXES = {"text": ".txt", "json": ".json", "yaml": ".yaml"}
SYNTHETIC_EMAIL = "owner@example.test"


def reject_network(event: str, _args: tuple[object, ...]) -> None:
    if event in {
        "socket.__new__", "socket.connect", "socket.bind", "socket.getaddrinfo"
    }:
        raise AssertionError("network access in installed matrix")


class FileBackend:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _read(self) -> dict[str, str]:
        return json.loads(self.path.read_text("utf-8")) if self.path.exists() else {}

    def _write(self, values: dict[str, str]) -> None:
        fd = os.open(self.path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(values, stream)

    def get_password(self, service: str, user: str) -> str | None:
        return self._read().get(service + "\x00" + user)

    def set_password(self, service: str, user: str, value: str) -> None:
        values = self._read()
        values[service + "\x00" + user] = value
        self._write(values)

    def delete_password(self, service: str, user: str) -> None:
        values = self._read()
        values.pop(service + "\x00" + user, None)
        self._write(values)


def same_document(actual: object, expected: object) -> None:
    assert type(actual) is type(expected)
    if isinstance(expected, dict):
        assert isinstance(actual, dict)
        assert list(actual) == list(expected)
        for key in expected:
            same_document(actual[key], expected[key])
    elif isinstance(expected, list):
        assert isinstance(actual, list)
        assert len(actual) == len(expected)
        for item, wanted in zip(actual, expected, strict=True):
            same_document(item, wanted)
    else:
        assert actual == expected


def same_restoration(kind: str, actual: str, source: str) -> None:
    if kind == "text":
        assert actual == source, (repr(actual), repr(source))
    elif kind == "json":
        same_document(json.loads(actual), json.loads(source))
    else:
        import yaml

        same_document(yaml.safe_load(actual), yaml.safe_load(source))


def run_cli(name: str, *argv: str) -> tuple[int, str, str]:
    distribution = "privacy-gateway" if name == "legacy-pgw" else "allonym"
    public_name = "pgw" if name == "legacy-pgw" else name
    expected = {"pgw"} if name == "legacy-pgw" else {"allonym", "pgw"}
    entries = {
        item.name: item
        for item in metadata.distribution(distribution).entry_points
        if item.group == "console_scripts" and item.name in {"allonym", "pgw"}
    }
    assert set(entries) == expected
    output = io.StringIO()
    errors = io.StringIO()
    saved = sys.argv
    sys.argv = [public_name, *argv]
    try:
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            try:
                entries[public_name].load()()
            except SystemExit as result:
                code = result.code
            else:
                code = 0
    finally:
        sys.argv = saved
    assert isinstance(code, int)
    assert SYNTHETIC_EMAIL not in output.getvalue() + errors.getvalue()
    return code, output.getvalue(), errors.getvalue()


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def watched(root: Path) -> dict[str, str]:
    files = [root / "fake-keyring.json", root / "profile" / "ed25519-keys.json"]
    for kind in SOURCES:
        files.extend(
            [
                root / f"source-{kind}{SUFFIXES[kind]}",
                root / f"cli-{kind}" / "prompt.txt",
                root / f"cli-{kind}" / "manifest.json",
                root / f"cli-{kind}" / "route.json",
                root / f"cli-{kind}" / "route.json.sig",
            ]
        )
    return {path.relative_to(root).as_posix(): digest(path) for path in files}


def prepare(
    root: Path, cli_name: str, keystore: ModuleType, signing_keys: ModuleType
) -> None:
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    (root / "profile").mkdir(mode=0o700)
    config = root / "entities.yaml"
    config.write_text("enabled_regex_types: [EMAIL]\n", encoding="utf-8")
    getattr(keystore, "create_key")()
    keys = getattr(signing_keys, "SigningKeys")(root / "profile")
    keys.activate(keys.stage_rotation())
    for kind, source in SOURCES.items():
        source_path = root / f"source-{kind}{SUFFIXES[kind]}"
        source_path.write_bytes(source.encode("utf-8"))
        code, _, _ = run_cli(
            cli_name, "prepare", str(source_path), "--out", str(root / f"cli-{kind}"),
            "--config", str(config), "--input-format", kind,
            "--signing-profile", str(root / "profile"),
        )
        assert code == 0
        protected = (root / f"cli-{kind}" / "prompt.txt").read_bytes().decode("utf-8")
        assert SYNTHETIC_EMAIL not in protected
    (root / "baseline.json").write_text(json.dumps(watched(root)), encoding="utf-8")


def verify(root: Path) -> None:
    from allonym import GatewayConfig, PrivacyGateway, RestoreContext, StrictTokenError
    from allonym.structured_document import DocumentFormat

    baseline = json.loads((root / "baseline.json").read_text("utf-8"))
    assert watched(root) == baseline
    profile = root / "profile"
    config = root / "entities.yaml"
    for kind, source in SOURCES.items():
        protected = (root / f"cli-{kind}" / "prompt.txt").read_bytes().decode("utf-8")
        response = root / f"response-{kind}{SUFFIXES[kind]}"
        response.write_bytes(protected.encode("utf-8"))
        output = root / f"restored-{kind}{SUFFIXES[kind]}"
        output.unlink(missing_ok=True)
        code, _, _ = run_cli(
            "pgw" if kind == "text" else "allonym", "restore", str(response),
            "--route", str(root / f"cli-{kind}" / "route.json"),
            "--out", str(output), "--signing-profile", str(profile),
        )
        assert code == 0 and output.is_file()
        if kind == "text":
            assert output.read_bytes() == source.encode("utf-8")
        else:
            same_restoration(kind, output.read_bytes().decode("utf-8"), source)
        if kind == "text":
            refused = root / "refused.txt"
            refused.unlink(missing_ok=True)
            response.write_bytes(b"[EMAIL_99]")
            code, _, _ = run_cli(
                "allonym", "restore", str(response),
                "--route", str(root / "cli-text" / "route.json"),
                "--out", str(refused), "--signing-profile", str(profile),
            )
            assert code == 5 and not refused.exists(), (code, refused.exists())

        gateway = PrivacyGateway(
            GatewayConfig(
                entities_config_path=config,
                signing_profile_dir=profile,
                workspace_dir=root / "api-workspaces",
                strict=True,
            )
        )
        pair = gateway.prepare(source, input_format=cast(DocumentFormat, kind))
        assert SYNTHETIC_EMAIL not in pair.text
        try:
            token = RestoreContext.from_token(pair.context.to_token())
            restored = gateway.restore(pair.text, context=token).text
            same_restoration(kind, restored, source)
            if kind == "text":
                try:
                    gateway.restore("[EMAIL_99]", context=token)
                except StrictTokenError:
                    pass
                else:
                    raise AssertionError("strict restore accepted unknown token")
        finally:
            gateway.discard(pair.context)
    assert watched(root) == baseline


def files_only(root: Path) -> None:
    baseline = json.loads((root / "baseline.json").read_text("utf-8"))
    assert watched(root) == baseline


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument(
        "--phase", choices=("legacy-prepare", "prepare", "verify", "files-only"),
        required=True,
    )
    args = parser.parse_args()
    sys.addaudithook(reject_network)
    if args.phase == "files-only":
        files_only(args.root)
        print("installed Allonym files-only PASS")
        return
    import keyring
    legacy = args.phase == "legacy-prepare"
    namespace = "privacy_gateway" if legacy else "allonym"
    package = importlib.import_module(namespace)
    keystore = importlib.import_module(f"{namespace}.keystore")
    signing_keys = importlib.import_module(f"{namespace}.signing_keys")

    assert package.__file__ is not None
    module = Path(package.__file__).resolve()
    assert Path(sys.prefix).resolve() in module.parents
    if not legacy:
        assert importlib.util.find_spec("privacy_gateway") is None
    assert getattr(package, "__version__") == metadata.version(
        "privacy-gateway" if legacy else "allonym"
    )
    keyring.get_keyring = lambda: (_ for _ in ()).throw(
        AssertionError("system keyring access in installed matrix")
    )
    backend = FileBackend(args.root / "fake-keyring.json")
    with (
        patch.object(keystore, "_get_backend", return_value=backend),
        patch.object(signing_keys, "_get_backend", return_value=backend),
    ):
        if args.phase == "verify":
            verify(args.root)
        else:
            prepare(
                args.root, "legacy-pgw" if legacy else "allonym",
                keystore, signing_keys,
            )
    print(f"installed Allonym {args.phase} PASS")


if __name__ == "__main__":
    main()
