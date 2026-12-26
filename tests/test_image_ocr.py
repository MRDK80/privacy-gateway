"""Synthetic image review regressions using the actual bounded decoder."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
from pathlib import Path
from time import monotonic
from unittest.mock import patch

import pytest

from allonym import (
    ConfigurationError,
    DetectionError,
    GatewayConfig,
    ImageOCRConfig,
    ImageReview,
    PrivacyGateway,
    cli,
    image_ocr,
    image_review_dialog,
)
from allonym.crypto import generate_key
from allonym.image_intake import ImageInputError

_HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
    "left\ttop\twidth\theight\tconf\ttext\n"
)
_EMAIL = "viewer@example.test"
_OCR_TEXT = f"Связь {_EMAIL}\nPublic label"


def _tsv(confidence: str = "95.0") -> bytes:
    return (
        _HEADER
        + f"5\t1\t1\t1\t1\t1\t0\t0\t1\t1\t{confidence}\tСвязь\n"
        + f"5\t1\t1\t1\t1\t2\t0\t0\t1\t1\t95\t{_EMAIL}\n"
        + "5\t1\t1\t1\t2\t1\t0\t0\t1\t1\t95\tPublic label\n"
    ).encode()


@pytest.fixture
def local_image(tmp_path: Path) -> Path:
    image_module = pytest.importorskip("PIL.Image")
    image = image_module.new("RGBA", (16, 8), (250, 0, 0, 0))
    image.putpixel((0, 0), (0, 0, 0, 255))
    exif = image_module.Exif()
    exif[274] = 6
    exif[270] = "synthetic local metadata"
    path = tmp_path / "synthetic-source.png"
    image.save(path, exif=exif)
    return path


@pytest.fixture
def ocr_config(tmp_path: Path) -> ImageOCRConfig:
    digest = hashlib.sha256(b"synthetic configuration").hexdigest()
    return ImageOCRConfig(Path(sys.executable), tmp_path, digest, digest, digest)


@pytest.mark.parametrize("confidence", ["NaN", "101", "-1", "69.9"])
def test_unusable_tsv_refuses(confidence: str) -> None:
    with pytest.raises(ImageInputError):
        image_ocr._transcript(_tsv(confidence))


def test_transcript_keeps_line_order_and_requires_tokens() -> None:
    assert image_ocr._transcript(_tsv()) == _OCR_TEXT
    with pytest.raises(ImageInputError, match="empty"):
        image_ocr._transcript(_HEADER.encode())
    with pytest.raises(ImageInputError, match="invalid"):
        image_ocr._transcript(b"wrong columns")


def test_worker_limits_output_and_deadline() -> None:
    with pytest.raises(ImageInputError, match="Stopped"):
        image_ocr._run_worker(
            [sys.executable, "-c", "print('x' * 200000)"],
            b"",
            timeout=10,
            limit=1024,
            failure="Stopped",
        )
    with pytest.raises(ImageInputError, match="Stopped"):
        image_ocr._run_worker(
            [sys.executable, "-c", "import time; time.sleep(20)"],
            b"",
            timeout=0.1,
            limit=1024,
            failure="Stopped",
        )


def test_engine_pin_mismatch_blocks_before_new_process(
    ocr_config: ImageOCRConfig,
) -> None:
    with patch.object(image_ocr, "_run_worker") as start:
        with pytest.raises(ImageInputError, match="could not be verified"):
            image_ocr._tesseract(b"test", ocr_config)
        start.assert_not_called()


def test_library_reviews_actual_normalized_raster_and_restores(
    local_image: Path, ocr_config: ImageOCRConfig, signing_profile: Path
) -> None:
    image_module = pytest.importorskip("PIL.Image")
    workspace = local_image.parent / "workspace"
    workspace.mkdir()
    gateway = PrivacyGateway(
        GatewayConfig(
            workspace_dir=workspace,
            signing_profile_dir=signing_profile,
        )
    )
    key = generate_key()

    def review(preview: ImageReview) -> bool:
        assert preview.transcript == _OCR_TEXT
        assert _EMAIL not in repr(preview)
        with image_module.open(io.BytesIO(preview.png)) as oriented:
            assert oriented.size == (8, 16)
            assert oriented.getpixel((0, 0)) == (255, 255, 255)
            assert oriented.getpixel((7, 0)) == (0, 0, 0)
            assert not oriented.getexif()
        return True

    with (
        patch.object(image_ocr, "_tesseract", return_value=_tsv()),
        patch("allonym.keystore.get_key", return_value=key),
        patch("allonym.restore.get_all_keys", return_value=[key]),
    ):
        prepared = gateway.prepare_image(local_image, ocr=ocr_config, review=review)
        try:
            assert _EMAIL not in prepared.text
            assert "Public label" in prepared.text
            assert (
                gateway.restore(prepared.text, context=prepared.context).text
                == _OCR_TEXT
            )
        finally:
            gateway.discard(prepared.context)
    assert list(workspace.iterdir()) == []


@pytest.mark.parametrize("decision", ["cancel", "changed", "uncertain", "headless"])
def test_refusal_precedes_text_preparation_and_sanitizes_errors(
    decision: str, local_image: Path, ocr_config: ImageOCRConfig
) -> None:
    def review(_preview: ImageReview) -> bool:
        if decision == "changed":
            local_image.write_bytes(b"synthetic replacement")
        if decision == "headless":
            raise RuntimeError(f"Local details: {local_image}")
        return decision != "cancel"

    tsv = _tsv("50" if decision == "uncertain" else "95")
    with (
        patch.object(image_ocr, "_tesseract", return_value=tsv),
        patch.object(PrivacyGateway, "prepare") as prepare,
    ):
        with pytest.raises(DetectionError) as error:
            PrivacyGateway().prepare_image(local_image, ocr=ocr_config, review=review)
        assert error.value.status == "BLOCKED"
        assert local_image.name not in str(error.value)
        assert _EMAIL not in str(error.value)
        prepare.assert_not_called()


@pytest.mark.parametrize("approved", [True, False])
def test_cli_image_review_uses_signed_text_pipeline(
    approved: bool,
    local_image: Path,
    ocr_config: ImageOCRConfig,
    signing_profile: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = local_image.parent / "protected-local"
    config = local_image.parent / "ocr.json"
    config.write_text(
        json.dumps(
            {
                "executable": str(ocr_config.executable),
                "tessdata": str(ocr_config.tessdata),
                "executable_sha256": ocr_config.executable_sha256,
                "eng_sha256": ocr_config.eng_sha256,
                "rus_sha256": ocr_config.rus_sha256,
            }
        )
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "allonym",
            "prepare-image",
            str(local_image),
            "--ocr-config",
            str(config),
            "--out",
            str(out),
            "--signing-profile",
            str(signing_profile),
        ],
    )
    with (
        patch.object(image_ocr, "_tesseract", return_value=_tsv()),
        patch.object(
            image_review_dialog, "confirm_image_review", return_value=approved
        ),
        patch.object(cli, "get_key", return_value=generate_key()),
    ):
        with pytest.raises(SystemExit) as result:
            cli.main()
    streams = capsys.readouterr()
    assert _EMAIL not in streams.out + streams.err
    assert str(local_image) not in streams.out + streams.err
    assert str(out) not in streams.out + streams.err
    if approved:
        assert result.value.code == 0
        assert (out / "route.json.sig").is_file()
        assert _EMAIL not in (out / "prompt.txt").read_text(encoding="utf-8")
    else:
        assert result.value.code == 3
        assert not out.exists()


def test_cli_usage_does_not_repeat_image_paths(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "allonym",
            "prepare-image",
            "synthetic-private-location.png",
            "--oops",
        ],
    )
    with pytest.raises(SystemExit) as result:
        cli.main()
    assert result.value.code == 3
    assert "synthetic-private-location.png" not in capsys.readouterr().err


def test_blocked_text_cleans_up_and_does_not_expose_transcript(
    local_image: Path, ocr_config: ImageOCRConfig, signing_profile: Path
) -> None:
    base = local_image.parent / "workspace"
    base.mkdir()
    gateway = PrivacyGateway(
        GatewayConfig(
            workspace_dir=base,
            signing_profile_dir=signing_profile,
        )
    )
    synthetic_secret = "ExamplePrivateFixtureOnly"  # pragma: allowlist secret
    tsv = (
        _HEADER + (f"5\t1\t1\t1\t1\t1\t0\t0\t1\t1\t96\tpassword = {synthetic_secret}\n")
    ).encode()
    with (
        patch.object(image_ocr, "_tesseract", return_value=tsv),
        patch("allonym.keystore.get_key", return_value=generate_key()),
    ):
        with pytest.raises(DetectionError) as error:
            gateway.prepare_image(local_image, ocr=ocr_config, review=lambda _: True)
    assert error.value.status == "BLOCKED"
    assert synthetic_secret not in str(error.value)
    assert list(base.iterdir()) == []


def test_invalid_ocr_configuration_raises_public_configuration_error() -> None:
    with pytest.raises(ConfigurationError, match="Invalid local OCR configuration"):
        ImageOCRConfig(Path("relative"), Path("relative"), "", "", "")


@pytest.mark.skipif(os.name != "posix", reason="POSIX process-group test")
def test_deadline_kills_a_worker_group_if_a_child_holds_the_pipe() -> None:
    script = (
        "import subprocess, sys; "
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'])"
    )
    started = monotonic()
    with pytest.raises(ImageInputError, match="Stopped"):
        image_ocr._run_worker(
            [sys.executable, "-c", script],
            b"",
            timeout=1.5,
            limit=1024,
            failure="Stopped",
        )
    assert monotonic() - started < 10
