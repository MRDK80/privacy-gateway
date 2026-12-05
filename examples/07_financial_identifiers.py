"""Demonstrate ADR-488 with synthetic Russian and English documents."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from privacy_gateway import (
    DetectionError,
    GatewayConfig,
    PrivacyGateway,
    PrivacyGatewayError,
)

RUSSIAN_INVOICE = (
    "ИНН/КПП: 0173123456 / 014301009\n"
    "ИНН физлица: 017312345673\n"
    "БИК: 049999987\n"
    "р/с:\t40702 810 1 0000 0123456\n"
    "к/с: 30101810600000000987\n"
    "Номер заказа: 014301009\n"
)
RUSSIAN_PROTECTED = (
    "ИНН/КПП: [RUINN_2] / [RUKPP_1]\n"
    "ИНН физлица: [RUINN_1]\n"
    "БИК: [RUBIK_1]\n"
    "р/с:\t[RUACCOUNT_1]\n"
    "к/с: [RUCORR_1]\n"
    "Номер заказа: 014301009\n"
)

ENGLISH_INVOICE = (
    "Russian Tax ID: 0173123456\n\n"
    "EIN: 01-2345007\n"
    "ABA routing number:\t014301009\n"
    "Account number: 0000\u00a07812\n"
    "Order No.: 014301009\n\n"
    "Sort code: 00-12-34\n"
    "Account number: 0000-1234\n\n"
    "IBAN: «gb48\u202ftstq\u202f0012\u202f3400\u202f0012\u202f34»\n"
    "BIC/SWIFT: tstqgb2lxxx\n"
)
ENGLISH_PROTECTED = (
    "Russian Tax ID: [RUINN_1]\n\n"
    "EIN: [USEIN_1]\n"
    "ABA routing number:\t[USABA_1]\n"
    "Account number: [USACCOUNT_1]\n"
    "Order No.: 014301009\n\n"
    "Sort code: [UKSORT_1]\n"
    "Account number: [UKACCOUNT_1]\n\n"
    "IBAN: «[IBAN_1]»\n"
    "BIC/SWIFT: [SWIFTBIC_1]\n"
)
INSUFFICIENT_CONTEXT = "Tax ID: 0173123456\nAccount number: 00001234\n"
CONFLICTING_CONTEXT = (
    "Bank country: US\nSort code: 00-12-34\nAccount number: 00001234\n"
)


def _round_trip(gateway: PrivacyGateway, original: str, expected: str) -> bool:
    prepared = gateway.prepare(original)
    try:
        # The local stand-in returns the protected text verbatim.
        restored = gateway.restore(prepared.text, context=prepared.context)
        return (
            prepared.text == expected
            and restored.text == original
            and restored.tokens_missing == 0
        )
    finally:
        gateway.discard(prepared.context)


def _context_is_blocked(gateway: PrivacyGateway) -> bool:
    try:
        prepared = gateway.prepare(CONFLICTING_CONTEXT)
    except DetectionError as exc:
        return exc.status == "BLOCKED"
    gateway.discard(prepared.context)
    return False


def main() -> int:
    """Verify all protected and restored text without printing source values."""
    profile = Path(os.environ.get("PGW_EXAMPLE_SIGNING_PROFILE", "signing-profile"))
    try:
        with TemporaryDirectory(prefix="pgw-financial-demo-") as directory:
            root = Path(directory)
            config = root / "entities.yaml"
            config.write_text("financial_identifiers: true\n", encoding="utf-8")
            workspace = root / "work"
            workspace.mkdir()
            gateway = PrivacyGateway(
                GatewayConfig(
                    entities_config_path=config,
                    workspace_dir=workspace,
                    signing_profile_dir=profile,
                )
            )
            results = {
                "ru_protection_and_restore_exact": _round_trip(
                    gateway, RUSSIAN_INVOICE, RUSSIAN_PROTECTED
                ),
                "en_protection_and_restore_exact": _round_trip(
                    gateway, ENGLISH_INVOICE, ENGLISH_PROTECTED
                ),
                "insufficient_context_unchanged": _round_trip(
                    gateway, INSUFFICIENT_CONTEXT, INSUFFICIENT_CONTEXT
                ),
                "conflicting_context_blocked": _context_is_blocked(gateway),
                "workspace_clean": not any(workspace.iterdir()),
            }
    except (PrivacyGatewayError, OSError) as exc:
        print(f"financial_demo_error={type(exc).__name__}", file=sys.stderr)
        return 1

    for check, passed in results.items():
        print(f"{check}={passed}")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
