"""Synthetic detection and signed round-trip contracts for task #490."""

from pathlib import Path
from unittest.mock import patch

import pytest

from privacy_gateway.detector import DetectorConfig, detect_entities
from privacy_gateway.models import ProcessingStatus
from privacy_gateway.pipeline import PipelineResult, prepare_pipeline
from privacy_gateway.restore import restore_text
from privacy_gateway.routing import RoutingConfig
from privacy_gateway.tokenizer import tokenize as _tokenize

INVOICE = (
    "EIN: 01-2345007\n"
    "ABA routing number:\t014301009\n"
    "Account number: 0000\u00a07812\n"
    "KPP: 014301009\n"
    "Order No.: 014301009\n\n"
    "Sort code: 00-12-34\n"
    "Account number: 0000-1234\n\n"
    "IBAN: «gb48\u202ftstq\u202f0012\u202f3400\u202f0012\u202f34»\n"
    "BIC/SWIFT: tstqgb2lxxx\n"
)
EXPECTED = (
    "EIN: [USEIN_1]\n"
    "ABA routing number:\t[USABA_1]\n"
    "Account number: [USACCOUNT_1]\n"
    "KPP: [RUKPP_1]\n"
    "Order No.: 014301009\n\n"
    "Sort code: [UKSORT_1]\n"
    "Account number: [UKACCOUNT_1]\n\n"
    "IBAN: «[IBAN_1]»\n"
    "BIC/SWIFT: [SWIFTBIC_1]\n"
)


@pytest.fixture
def config(tmp_path: Path) -> Path:
    path = tmp_path / "entities.yaml"
    path.write_text("financial_identifiers: true\n", encoding="utf-8")
    return path


def prepare(
    text: str, config: Path, signing_profile: Path, fernet_key: bytes
) -> PipelineResult:
    return prepare_pipeline(
        text=text,
        source_ref="synthetic.txt",
        routing_cfg=RoutingConfig(),
        key=fernet_key,
        out_dir=config.parent / "out",
        overwrite=False,
        entities_config_path=config,
        signing_profile_dir=signing_profile,
    )


def test_signed_foreign_invoice_round_trip(
    config: Path, signing_profile: Path, fernet_key: bytes
) -> None:
    findings = detect_entities(INVOICE, DetectorConfig(financial_identifiers=True))
    spans = [(f.entity_type.value, INVOICE[f.start : f.end]) for f in findings]
    assert spans == [
        ("USEIN", "01-2345007"),
        ("USABA", "014301009"),
        ("USACCOUNT", "0000\u00a07812"),
        ("RUKPP", "014301009"),
        ("UKSORT", "00-12-34"),
        ("UKACCOUNT", "0000-1234"),
        ("IBAN", "gb48\u202ftstq\u202f0012\u202f3400\u202f0012\u202f34"),
        ("SWIFTBIC", "tstqgb2lxxx"),
    ]
    result = prepare(INVOICE, config, signing_profile, fernet_key)
    assert result.status == ProcessingStatus.OK
    assert result.prompt_path and result.route_path
    protected = result.prompt_path.read_text(encoding="utf-8")
    assert protected == EXPECTED
    with patch("privacy_gateway.restore.get_all_keys", return_value=[fernet_key]):
        restored = restore_text(
            protected, result.route_path, signing_profile_dir=signing_profile
        )
    assert restored.restored_text == INVOICE


@pytest.mark.parametrize(
    "text",
    [
        "EIN: 123-45-0007",
        "EIN: 000000000",
        "ABA routing number: 014301008",
        "US bank account number: ABC",
        "US bank account number: 000-AB12",
        "US bank account number: 000000000000000000",
        "Sort code: 00-12 34",
        "Sort code: 000000",
        "UK bank account number: 0001234",
        "UK bank account number: 000012345",
        "IBAN: GB49 TSTQ 0012 3400 0012 34",
        "IBAN: GB48 TSTQ-0012-3400-0012-34",
        "IBAN: ZZ48 TSTQ 0012 3400 0012 34",
        # Valid MOD 97, but the UK bank prefix requires four letters.
        "IBAN: GB74 0STQ 0012 3400 0012 34",
        "BIC/SWIFT: TSTQGB2LXX",
        "SWIFT: TSTQZZ2L",
        "ABA routing number: 014301009\nSort code: 00-12-34\nAccount number: 00001234",
        "Bank country: US\nSort code: 00-12-34\nAccount number: 00001234",
        "Sort code: 00-12-34\nSort code: 00-12-35\nAccount number: 00001234",
        "Bank country: United Kingdom\nUS bank account number: 00001234",
        "Tax jurisdiction: RU\nEIN: 012345007",
    ],
)
def test_invalid_or_conflicting_foreign_field_blocks(
    text: str, config: Path, signing_profile: Path, fernet_key: bytes
) -> None:
    assert prepare(text, config, signing_profile, fernet_key).status == (
        ProcessingStatus.BLOCKED
    )
    assert not (config.parent / "out").exists()


@pytest.mark.parametrize(
    ("cue", "kind", "value", "token"),
    [
        ("ABA routing number: 014301009", "USABA", "0000 7812", "[USABA_1]"),
        ("Sort code: 00-12-34", "UKSORT", "00001234", "[UKSORT_1]"),
    ],
)
def test_independent_guard_blocks_when_only_country_cue_is_replaced(
    cue: str,
    kind: str,
    value: str,
    token: str,
    config: Path,
    signing_profile: Path,
    fernet_key: bytes,
) -> None:
    text = f"{cue}\nAccount number: {value}\n"
    findings = detect_entities(text, DetectorConfig(financial_identifiers=True))
    routing_only = [
        finding for finding in findings if finding.entity_type.value == kind
    ]
    assert len(findings) == 2 and len(routing_only) == 1
    with (
        patch("privacy_gateway.pipeline.detect_entities", return_value=routing_only),
        patch("privacy_gateway.pipeline.tokenize", wraps=_tokenize) as tokenize,
    ):
        result = prepare(text, config, signing_profile, fernet_key)
    tokenize.assert_called_once()
    partial, records = _tokenize(text, routing_only)
    assert records[0].token == token
    assert f"Account number: {value}" in partial
    assert result.status == ProcessingStatus.BLOCKED
    assert not (config.parent / "out").exists()


def test_explicit_and_insufficient_jurisdiction() -> None:
    source = (
        "Tax jurisdiction: US\n"
        "Tax ID: 01-2345007\n"
        "Employer Identification Number: 012345007\n\n"
        "Bank country: United States\nRouting number: 014301009\n"
        "Account number: 00ABC12\n"
        "- Buyer: Buyer A\nAccount number: 00001234\n\n"
        "IBAN: GB48TSTQ00123400001234\nAccount number: 00001234\n"
        "БИК (СВИФТ): 0STQGB2L\n"
        "BIC: 014301009\n"
    )
    findings = detect_entities(source, DetectorConfig(financial_identifiers=True))
    assert [(f.entity_type.value, source[f.start : f.end]) for f in findings] == [
        ("USEIN", "012345007"),
        ("USABA", "014301009"),
        ("USACCOUNT", "00ABC12"),
        ("IBAN", "GB48TSTQ00123400001234"),
        ("SWIFTBIC", "0STQGB2L"),
    ]


@pytest.mark.parametrize(
    "value",
    [
        "DE17000000010000000002",  # Fully numeric BBAN.
        "FR730000100002A000000000304",  # Alphanumeric account within a numeric frame.
        "RU4701234567812345A00000000000001",  # Russian registry prefix.
        "XK190123000000000001",  # Registry prefix outside the assigned ISO alpha-2 set.
    ],
)
def test_pinned_iban_registry_uses_each_prefixs_own_bban(value: str) -> None:
    source = f"IBAN: {value}"
    findings = detect_entities(source, DetectorConfig(financial_identifiers=True))
    assert [(f.entity_type.value, source[f.start : f.end]) for f in findings] == [
        ("IBAN", value)
    ]


def test_uk_bank_country_and_space_grouping() -> None:
    source = "Bank country: GB\nAccount number: 00 001234\nSort code: 00 12\u00a034"
    findings = detect_entities(source, DetectorConfig(financial_identifiers=True))
    assert [(f.entity_type.value, source[f.start : f.end]) for f in findings] == [
        ("UKACCOUNT", "00 001234"),
        ("UKSORT", "00 12\u00a034"),
    ]


@pytest.mark.parametrize("bic", ["tstqxk2l", "0STQXK2LXXX"])
def test_swift_bic_xk_is_replaced_and_restored(
    bic: str, config: Path, signing_profile: Path, fernet_key: bytes
) -> None:
    source = f"BIC/SWIFT:\t«{bic}»\n"
    result = prepare(source, config, signing_profile, fernet_key)
    assert result.status == ProcessingStatus.OK
    assert result.prompt_path and result.route_path
    protected = result.prompt_path.read_text(encoding="utf-8")
    assert protected == "BIC/SWIFT:\t«[SWIFTBIC_1]»\n"
    with patch("privacy_gateway.restore.get_all_keys", return_value=[fernet_key]):
        restored = restore_text(
            protected, result.route_path, signing_profile_dir=signing_profile
        )
    assert restored.restored_text == source
