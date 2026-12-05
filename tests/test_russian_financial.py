"""ADR-488 acceptance cases for the Russian part of the opt-in profile."""

from pathlib import Path
from unittest.mock import patch

import pytest

from privacy_gateway.detector import detect_entities, load_config
from privacy_gateway.models import ProcessingStatus
from privacy_gateway.pipeline import PipelineResult, prepare_pipeline
from privacy_gateway.restore import restore_text
from privacy_gateway.routing import RoutingConfig

INVOICE = (
    "ИНН/КПП: 0173123456 / 014301009\n"
    "ИНН физлица: 017312345673\n"
    "БИК: 049999987\n"
    "р/с: 40702 810 1 0000 0123456\n"
    "к/с: 30101810600000000987\n"
    "Номер заказа: 014301009\n\n"
    "Russian Tax ID: 0173123456\n"
    "Russian BIK: 049999987\n"
    "Settlement account: 40702-810-1-0000-0123456\n"
    "Correspondent account: 30101810600000000987\n"
)


@pytest.fixture
def config(tmp_path: Path) -> Path:
    path = tmp_path / "entities.yaml"
    path.write_text("financial_identifiers: true\n", encoding="utf-8")
    return path


def prepare(
    text: str,
    config: Path,
    signing_profile: Path,
    fernet_key: bytes,
    routing: RoutingConfig | None = None,
) -> PipelineResult:
    return prepare_pipeline(
        text=text,
        source_ref="synthetic.txt",
        routing_cfg=routing or RoutingConfig(),
        key=fernet_key,
        out_dir=config.parent / "out",
        overwrite=False,
        entities_config_path=config,
        signing_profile_dir=signing_profile,
    )


def test_diagnostics_and_signed_round_trip(
    config: Path, signing_profile: Path, fernet_key: bytes
) -> None:
    findings = detect_entities(INVOICE, load_config(config))
    assert [
        (item.entity_type.value, INVOICE[item.start : item.end]) for item in findings
    ] == [
        ("RUINN", "0173123456"),
        ("RUKPP", "014301009"),
        ("RUINN", "017312345673"),
        ("RUBIK", "049999987"),
        ("RUACCOUNT", "40702 810 1 0000 0123456"),
        ("RUCORR", "30101810600000000987"),
        ("RUINN", "0173123456"),
        ("RUBIK", "049999987"),
        ("RUACCOUNT", "40702-810-1-0000-0123456"),
        ("RUCORR", "30101810600000000987"),
    ]
    result = prepare(INVOICE, config, signing_profile, fernet_key)
    assert result.status == ProcessingStatus.OK
    assert result.prompt_path and result.route_path
    protected = result.prompt_path.read_text(encoding="utf-8")
    assert protected == (
        "ИНН/КПП: [RUINN_1] / [RUKPP_1]\n"
        "ИНН физлица: [RUINN_2]\n"
        "БИК: [RUBIK_1]\n"
        "р/с: [RUACCOUNT_2]\n"
        "к/с: [RUCORR_1]\n"
        "Номер заказа: 014301009\n\n"
        "Russian Tax ID: [RUINN_1]\n"
        "Russian BIK: [RUBIK_1]\n"
        "Settlement account: [RUACCOUNT_1]\n"
        "Correspondent account: [RUCORR_1]\n"
    )
    with patch("privacy_gateway.restore.get_all_keys", return_value=[fernet_key]):
        restored = restore_text(
            protected, result.route_path, signing_profile_dir=signing_profile
        )
    assert restored.restored_text == INVOICE


@pytest.mark.parametrize(
    "text",
    [
        "Russian Tax ID: 0173123457",
        "ИНН физлица: 017312345674",
        "КПП: 0143А1009",
        "БИК: 349999987",
        "БИК: 049999987\nр/с: 40702810100000123457",
        "БИК: 049999987\nк/с: 30101810600000000988",
        "БИК: 049999987\nБИК: 149999987\nр/с: 40702810100000123456",
        "БИК: 049999987\nAccount number: 40702810100000123456",
        "Tax jurisdiction: RU\nTax jurisdiction: US\nTax ID: 0173123456",
        "ИНН: 01731234560",
        "ИНН: [RUINN_1]",
    ],
)
def test_invalid_or_unresolved_fields_block(
    text: str, config: Path, signing_profile: Path, fernet_key: bytes
) -> None:
    result = prepare(text, config, signing_profile, fernet_key)
    assert result.status == ProcessingStatus.BLOCKED
    assert not (config.parent / "out").exists()


def test_independent_scan_keeps_tax_cue_after_legacy_replacement(
    config: Path, signing_profile: Path, fernet_key: bytes
) -> None:
    config.write_text(
        'financial_identifiers: true\ndictionary:\n  ORG: ["RU"]\n',
        encoding="utf-8",
    )
    source = "Tax jurisdiction: RU\nTax ID: 0173123456"
    findings = detect_entities(source, load_config(config))
    legacy = [item for item in findings if item.entity_type.value == "ORG"]
    assert legacy
    with patch("privacy_gateway.pipeline.detect_entities", return_value=legacy):
        result = prepare(source, config, signing_profile, fernet_key)
    assert result.status == ProcessingStatus.BLOCKED
    assert not (config.parent / "out").exists()


def test_independent_guard_blocks_field_missed_by_detector_grammar(
    config: Path, signing_profile: Path, fernet_key: bytes
) -> None:
    source = "- ИНН: 0173123456"
    assert detect_entities(source, load_config(config)) == []
    result = prepare(source, config, signing_profile, fernet_key)
    assert result.status == ProcessingStatus.BLOCKED
    assert not (config.parent / "out").exists()


def test_tab_after_colon_preserves_field_layout(
    config: Path, signing_profile: Path, fernet_key: bytes
) -> None:
    source = "ИНН:\t 0173123456\tНомер заказа: 014301009\n"
    prepared = prepare(source, config, signing_profile, fernet_key)
    assert prepared.status == ProcessingStatus.OK
    assert prepared.prompt_path and prepared.route_path
    protected = prepared.prompt_path.read_text(encoding="utf-8")
    assert protected == "ИНН:\t [RUINN_1]\tНомер заказа: 014301009\n"
    with patch("privacy_gateway.restore.get_all_keys", return_value=[fernet_key]):
        restored = restore_text(
            protected, prepared.route_path, signing_profile_dir=signing_profile
        )
    assert restored.restored_text == source


def test_disabled_and_cross_block_generic_fields(
    config: Path, signing_profile: Path, fernet_key: bytes
) -> None:
    text = "Tax jurisdiction: RU\n\nTax ID: 0173123456\nOrder No.: 014301009\n"
    assert detect_entities(text, load_config(config)) == []
    config.write_text("financial_identifiers: false\n", encoding="utf-8")
    source = "ИНН: 0173123456\n"
    assert detect_entities(source, load_config(config)) == []
    result = prepare(source, config, signing_profile, fernet_key)
    assert result.status == ProcessingStatus.OK
    assert result.prompt_path
    assert result.prompt_path.read_text(encoding="utf-8") == source


@pytest.mark.parametrize(
    "source",
    [
        "Bank country: RU\nБанковские реквизиты:\n"
        "Settlement account: 40702101100000123456\n",
        "Tax jurisdiction: RU\n- Buyer: Buyer A\nTax ID: 0173123456\n",
    ],
)
def test_new_section_does_not_inherit_country(
    source: str, config: Path, signing_profile: Path, fernet_key: bytes
) -> None:
    config.write_text(
        "financial_identifiers: true\nenabled_regex_types: [EMAIL]\n",
        encoding="utf-8",
    )
    assert detect_entities(source, load_config(config)) == []
    result = prepare(source, config, signing_profile, fernet_key)
    assert result.status == ProcessingStatus.OK
    assert result.prompt_path
    assert result.prompt_path.read_text(encoding="utf-8") == source


def test_routing_block_cannot_be_hidden_by_financial_overlap(
    config: Path, signing_profile: Path, fernet_key: bytes
) -> None:
    config.write_text(
        'financial_identifiers: true\ndictionary:\n  ORG: ["0173123456"]\n',
        encoding="utf-8",
    )
    source = "ИНН: 0173123456"
    result = prepare(
        source,
        config,
        signing_profile,
        fernet_key,
        RoutingConfig(block_unconditionally=["ORG"]),
    )
    assert result.status == ProcessingStatus.BLOCKED
    assert not (config.parent / "out").exists()


def test_field_forms_and_block_boundaries(config: Path) -> None:
    config.write_text(
        "financial_identifiers: true\nenabled_regex_types: [EMAIL]\n", encoding="utf-8"
    )
    text = (
        "Tax jurisdiction: RU\n"
        "Tax ID = «0173123456»; КПП | 0143A1009\n"
        "Buyer: synthetic\n"
        "Tax ID: 0173123456\n"
        'Order No.: "Russian Tax ID: 0173123456"\n'
        "Bank country: RU\n"
        "BIC: 149999987\n"
        "Settlement account: 40702\u00a0810\u00a01\u00a00000\u00a00123456\n"
        "Beneficiary bank: synthetic\n"
        "BIC: 149999987\n"
    )
    entities = detect_entities(text, load_config(config))
    spans = [(item.entity_type.value, text[item.start : item.end]) for item in entities]
    assert spans == [
        ("RUINN", "0173123456"),
        ("RUKPP", "0143A1009"),
        ("RUBIK", "149999987"),
        ("RUACCOUNT", "40702\u00a0810\u00a01\u00a00000\u00a00123456"),
    ]


def test_routing_exclusion_blocks_prepare(
    config: Path, signing_profile: Path, fernet_key: bytes
) -> None:
    result = prepare(
        "ИНН: 0173123456",
        config,
        signing_profile,
        fernet_key,
        RoutingConfig(tokenize_types=[]),
    )
    assert result.status == ProcessingStatus.BLOCKED
    assert not (config.parent / "out").exists()


def test_financial_manifest_values_do_not_depend_on_diagnostic_fingerprint(
    config: Path, signing_profile: Path, fernet_key: bytes
) -> None:
    text = (
        "Email: synthetic@example.com\n"  # pragma: allowlist secret
        "ИНН: 0173123456\n"
        "ИНН физлица: 017312345673\n"
    )
    with patch("privacy_gateway.detector._safe_fingerprint", return_value="0" * 12):
        prepared = prepare(text, config, signing_profile, fernet_key)
    assert prepared.status == ProcessingStatus.OK
    assert prepared.prompt_path and prepared.route_path
    protected = prepared.prompt_path.read_text(encoding="utf-8")
    with patch("privacy_gateway.restore.get_all_keys", return_value=[fernet_key]):
        restored = restore_text(
            protected, prepared.route_path, signing_profile_dir=signing_profile
        )
    assert restored.restored_text == text
