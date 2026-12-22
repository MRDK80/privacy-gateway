"""Synthetic, currently expected gaps found by the issue 516 audit."""

import pytest

from privacy_gateway.detector import DetectorConfig, detect_entities
from privacy_gateway.models import ProcessingStatus
from privacy_gateway.pipeline import PipelineResult, _protect_text
from privacy_gateway.routing import RoutingConfig


@pytest.mark.parametrize("language", ("RU", "EN"))
@pytest.mark.parametrize(
    ("kind", "value"),
    (
        pytest.param(
            "DICTIONARY_OOV", "Вымышленная Смирнова",
            marks=pytest.mark.xfail(reason="issue 516: OOV name remains unprotected"),
        ),
        pytest.param(
            "METRIC", "12,5 %",
            marks=pytest.mark.xfail(reason="issue 516: metric policy pending"),
        ),
        ("DOCUMENT", "ДГ-А-14"),
        pytest.param(
            "DURATION", "17 дней",
            marks=pytest.mark.xfail(reason="issue 516: duration policy pending"),
        ),
    ),
)
def test_positive_value_cannot_leave_in_protected_text(
    language: str, kind: str, value: str
) -> None:
    prefix = "Секретный" if language == "RU" else "Private"
    label = "internal contract" if kind == "DOCUMENT" else kind
    text = f"{prefix} {label}: {value}."
    config = DetectorConfig(
        dictionary={
            "ORG": ["ООО Северный Маяк"],
            "PERSON": ["Синтетический Иванов"],
        },
        financial_identifiers=True,
    )
    result = _protect_text(text, config, RoutingConfig())
    assert (
        isinstance(result, PipelineResult) and result.status != ProcessingStatus.OK
    ) or (not isinstance(result, PipelineResult) and value not in result.text)


@pytest.mark.parametrize("language", ("RU", "EN"))
@pytest.mark.parametrize(
    ("kind", "value", "expected_rule"),
    (
        ("IPV6", "2001:db8::1", "ipv6"),
        ("BEARER", "Bearer synthetic-access-123", "high_entropy"),
    ),
)
def test_independent_validation_blocks_detector_gap(
    language: str, kind: str, value: str, expected_rule: str
) -> None:
    prefix = "Секретный" if language == "RU" else "Private"
    text = f"{prefix} {kind}: {value}."
    result = _protect_text(
        text, DetectorConfig(financial_identifiers=True), RoutingConfig()
    )
    assert isinstance(result, PipelineResult)
    assert result.status == ProcessingStatus.BLOCKED
    assert expected_rule in result.message


@pytest.mark.parametrize("language", ("RU", "EN"))
@pytest.mark.parametrize(
    ("kind", "value"),
    (
        ("IPV6", "2001:db8::1"),
        ("BEARER", "Bearer synthetic-access-123"),
    ),
)
@pytest.mark.xfail(reason="issue 516: detector misses a value blocked later")
def test_detector_reports_value_caught_by_independent_validator(
    language: str, kind: str, value: str
) -> None:
    prefix = "Секретный" if language == "RU" else "Private"
    text = f"{prefix} {kind}: {value}."
    findings = detect_entities(text, DetectorConfig(financial_identifiers=True))
    start = text.index(value)
    end = start + len(value)
    assert any(item.start <= start and end <= item.end for item in findings)


@pytest.mark.parametrize("language", ("RU", "EN"))
@pytest.mark.xfail(reason="issue 516: RESOURCE overlaps benign endpoint notation")
def test_public_endpoint_notation_remains_unchanged(language: str) -> None:
    value = "hxxps://example.test/public"
    prefix = "Публичный" if language == "RU" else "Public"
    text = f"{prefix} notation: {value}."
    result = _protect_text(text, DetectorConfig(), RoutingConfig())
    assert not isinstance(result, PipelineResult)
    assert result.text == text
