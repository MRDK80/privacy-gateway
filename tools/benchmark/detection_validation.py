"""Frozen synthetic detection and outbound validation audit for issue 516."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from privacy_gateway.detector import DetectorConfig, detect_entities
from privacy_gateway.models import ProcessingStatus
from privacy_gateway.pipeline import PipelineResult, _protect_text
from privacy_gateway.routing import RoutingConfig

# Each tuple is (class, sensitive value, benign value, positive label, negative label).
# Values and contexts are synthetic. Labels express the registered policy for this
# finite audit, including semantic classes that the current default detector omits.
SOURCE_SHA = "407ac28ce284bca02345c8c5b11b51986a1edb51"  # pragma: allowlist secret
SAMPLES = (
    (
        "EMAIL",
        "analyst@example.test",
        "analyst(at)example.test",
        "internal contact",
        "public notation",
    ),
    (
        "PHONE",
        "+7 900 000-00-00",
        "900-ABC-0000",
        "internal contact",
        "public notation",
    ),
    ("HOST", "192.0.2.42", "999.999.999.999", "internal host", "public notation"),
    (
        "ENDPOINT",
        "https://example.test/private",
        "hxxps://example.test/public",
        "internal endpoint",
        "public notation",
    ),
    (
        "RESOURCE",
        "/opt/synthetic/private.txt",
        "relative/file.txt",
        "internal path",
        "public notation",
    ),
    ("DATE", "2026-12-20", "2026-13-40", "internal milestone", "public notation"),
    ("AMOUNT", "1250 RUB", "1250 points", "internal budget", "public notation"),
    (
        "PASSWORD",
        "password=synthetic-pass-123",
        "password hint: synthetic",
        "internal credential",
        "public notation",
    ),
    (
        "API_TOKEN",
        "api_token=synthetic-abc-123",
        "token label: synthetic",
        "internal credential",
        "public notation",
    ),
    (
        "PRIVATE_KEY",
        "-----BEGIN PRIVATE KEY-----",  # pragma: allowlist secret
        "-----BEGIN PUBLIC KEY-----",
        "internal key header",
        "public notation",
    ),
    (
        "CONNECTION_STRING",
        "Server=synthetic;Database=demo",
        "Server synthetic Database demo",
        "internal connection",
        "public notation",
    ),
    (
        "RUINN",
        "ИНН: 0173123456",
        "Номер заказа: 0173123456",
        "internal tax field",
        "public order field",
    ),
    (
        "USABA",
        "ABA routing number: 014301009",
        "Order No.: 014301009",
        "internal bank field",
        "public order field",
    ),
    (
        "ORG",
        "ООО Северный Маяк",
        "ООО Неизвестный Маяк",
        "internal organization",
        "public example",
    ),
    (
        "DICTIONARY_OOV",
        "Вымышленная Смирнова",
        "Вымышленный персонаж",
        "internal person",
        "public example",
    ),
    (
        "METRIC",
        "12,5 %",
        "12,5 percent example",
        "internal conversion",
        "public tutorial",
    ),
    ("DOCUMENT", "ДГ-А-14", "ДГ-А-example", "internal contract", "public tutorial"),
    (
        "DURATION",
        "17 дней",
        "seventeen days",
        "internal response time",
        "public tutorial",
    ),
    ("IPV6", "2001:db8::1", "2001-db8-example", "internal host", "public notation"),
    (
        "BEARER",
        "Bearer synthetic-access-123",
        "Bearer example",
        "internal credential",
        "public notation",
    ),
)

LANGUAGE = {
    "RU": ("Секретный", "Публичный"),
    "EN": ("Private", "Public"),
}


def inventory() -> list[dict[str, object]]:
    cases = []
    for kind, positive, negative, positive_label, negative_label in SAMPLES:
        for language, (private, public) in LANGUAGE.items():
            for expected, value, label, prefix in (
                (True, positive, positive_label, private),
                (False, negative, negative_label, public),
            ):
                if kind in {"RUINN", "USABA"}:
                    # The grammar requires the financial label at column zero.
                    # Only the value, not its label, is sensitive ground truth.
                    text = f"{value}\n{prefix} {label}."
                    target = value.split(": ", 1)[1]
                else:
                    text = f"{prefix} {label}: {value}."
                    target = value
                start = text.index(target)
                cases.append(
                    {
                        "id": f"{kind}-{language}-{'P' if expected else 'N'}",
                        "class": kind,
                        "language": language,
                        "positive": expected,
                        "text": text,
                        "start": start,
                        "end": start + len(target),
                    }
                )
    return cases


def canonical(value: object) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    ).encode()


def register(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=False)
    cases = inventory()
    script_sha = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    registration = {
        "issue": 516,
        "source_sha": SOURCE_SHA,
        "script_sha256": script_sha,
        "cases_sha256": hashlib.sha256(canonical(cases)).hexdigest(),
        "config": (
            "config.example dictionary and regex with "
            "financial_identifiers=true; no NER"
        ),
        "matching": (
            "positive=target fully covered by same class or secret kind; "
            "negative=any overlap with target"
        ),
        "outbound": (
            "_protect_text returns protected content and independent validator "
            "OK while positive target remains verbatim"
        ),
        "cases": cases,
    }
    (directory / "registration.json").write_bytes(canonical(registration))
    print(
        json.dumps({"cases": len(cases), "cases_sha256": registration["cases_sha256"]})
    )


def measure(directory: Path) -> None:
    registration = json.loads((directory / "registration.json").read_bytes())
    if (
        hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        != registration["script_sha256"]
    ):
        raise ValueError("measurement script differs from registration")
    cases = registration["cases"]
    if hashlib.sha256(canonical(cases)).hexdigest() != registration["cases_sha256"]:
        raise ValueError("case inventory differs from registration")
    config = DetectorConfig(
        dictionary={
            "ORG": ["ООО Северный Маяк"],
            "PERSON": ["Синтетический Иванов"],
        },
        financial_identifiers=True,
    )
    counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    misses: list[dict[str, str]] = []
    for case in cases:
        text = str(case["text"])
        start, end = int(case["start"]), int(case["end"])
        kind = str(case["class"])
        group = f"{case['language']}:{kind}"
        entities = detect_entities(text, config)
        overlapping = [e for e in entities if e.start < end and start < e.end]
        found = any(
            e.start <= start
            and end <= e.end
            and (e.secret_kind == kind or e.entity_type.value == kind)
            for e in overlapping
        )
        if case["positive"]:
            counts[group]["TP" if found else "FN"] += 1
        else:
            counts[group]["FP" if overlapping else "TN"] += 1
        protected = _protect_text(text, config, RoutingConfig())
        if case["positive"]:
            if isinstance(protected, PipelineResult):
                if protected.status == ProcessingStatus.OK:
                    raise AssertionError("OK result without protected content")
                counts[group]["blocked"] += 1
            elif text[start:end] in protected.text:
                counts[group]["outbound_miss"] += 1
                misses.append(
                    {
                        "id": str(case["id"]),
                        "class": kind,
                        "language": str(case["language"]),
                    }
                )
    result = {
        "registration_sha256": hashlib.sha256(
            (directory / "registration.json").read_bytes()
        ).hexdigest(),
        "cases": len(cases),
        "groups": {
            group: {
                **{name: value for name, value in counts[group].items()},
                "precision": (
                    counts[group]["TP"] / (counts[group]["TP"] + counts[group]["FP"])
                    if counts[group]["TP"] + counts[group]["FP"]
                    else None
                ),
                "recall": counts[group]["TP"]
                / (counts[group]["TP"] + counts[group]["FN"]),
            }
            for group in sorted(counts)
        },
        "outbound_misses": misses,
    }
    path = directory / "aggregate.json"
    with path.open("xb") as stream:
        stream.write(canonical(result))
    print(json.dumps({"groups": len(counts), "outbound_misses": len(misses)}))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=("register", "measure"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    if args.stage == "register":
        register(args.directory)
    else:
        measure(args.directory)


if __name__ == "__main__":
    main()
