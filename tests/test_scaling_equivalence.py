"""Compatibility cases for dense findings and overlap-heavy documents."""

from __future__ import annotations

import random

from privacy_gateway.detector import _Candidate, _resolve_overlaps
from privacy_gateway.models import DetectedEntity, DetectionConfidence, EntityType
from privacy_gateway.tokenizer import tokenize


def _previous_overlap_policy(candidates: list[_Candidate]) -> list[_Candidate]:
    """The acceptance policy before the #522 performance change."""
    ordered = sorted(
        candidates,
        key=lambda item: (
            item.priority,
            -(item.end - item.start),
            item.start,
        ),
    )
    accepted: list[_Candidate] = []
    for candidate in ordered:
        if not any(
            candidate.start < item.end and item.start < candidate.end
            for item in accepted
        ):
            accepted.append(candidate)
    return sorted(accepted, key=lambda item: item.start)


def test_overlap_policy_matches_previous_for_mixed_spans() -> None:
    generator = random.Random(522)
    for _ in range(120):
        candidates = []
        for _ in range(generator.randrange(1, 80)):
            start = generator.randrange(0, 250)
            end = start + generator.randrange(-1, 20)
            candidates.append(
                _Candidate(
                    entity_type=EntityType.EMAIL,
                    start=start,
                    end=end,
                    confidence=DetectionConfidence.HIGH,
                    source="synthetic",
                    value="sample",
                    priority=generator.randrange(0, 10),
                )
            )
        assert _resolve_overlaps(candidates) == _previous_overlap_policy(candidates)


def test_dense_disjoint_tokenization_keeps_document_order() -> None:
    text = "abc " * 1000
    entities = [
        DetectedEntity(
            entity_type=EntityType.EMAIL,
            start=4 * index,
            end=4 * index + 3,
            confidence=DetectionConfidence.HIGH,
            source="synthetic",
            fingerprint="synthetic",
        )
        for index in range(1000)
    ]
    protected, records = tokenize(text, entities)
    assert protected == "[EMAIL_1] " * 1000
    assert len(records) == 1000
    assert [record.source_span for record in records] == [
        (4 * index, 4 * index + 3) for index in range(1000)
    ]


def test_tokenizer_matches_previous_overlap_selection() -> None:
    generator = random.Random(523)
    text = "sample-" * 40
    for _ in range(80):
        entities = []
        for index in range(generator.randrange(1, 45)):
            start = generator.randrange(0, len(text) - 20)
            end = start + generator.randrange(1, 20)
            entities.append(
                DetectedEntity(
                    entity_type=EntityType.EMAIL,
                    start=start,
                    end=end,
                    confidence=DetectionConfidence.HIGH,
                    source="synthetic",
                    fingerprint=f"sample-{index}",
                )
            )
        covered: list[tuple[int, int]] = []
        accepted_indices = set()
        for index, entity in sorted(
            enumerate(entities), key=lambda item: item[1].start, reverse=True
        ):
            if any(
                entity.start < right and left < entity.end
                for left, right in covered
            ):
                continue
            covered.append((entity.start, entity.end))
            accepted_indices.add(index)
        selected = [
            entity for index, entity in enumerate(entities)
            if index in accepted_indices
        ]
        assert tokenize(text, entities) == tokenize(text, selected)
