"""Synthetic, local-only profiling for #522; never touches a real keyring."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import math
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

from privacy_gateway import GatewayConfig, PrivacyGateway
from privacy_gateway.detector import _Candidate, _resolve_overlaps
from privacy_gateway.models import DetectionConfidence, EntityType
from privacy_gateway.signing_keys import SigningKeys


class MemorySigningBackend:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.values[service, username] = password

    def delete_password(self, service: str, username: str) -> None:
        del self.values[service, username]


def p95_ms(samples_ns: list[int]) -> float:
    ordered = sorted(samples_ns)
    return ordered[math.ceil(0.95 * len(ordered)) - 1] / 1_000_000


def peak_rss_kib() -> int | None:
    """Return process RSS high-water mark where the OS exposes it."""
    try:
        resource_module = importlib.import_module("resource")
    except ImportError:
        return None
    usage = getattr(resource_module, "getrusage")(
        getattr(resource_module, "RUSAGE_SELF")
    )
    peak = int(usage.ru_maxrss)
    return peak // 1024 if sys.platform == "darwin" else peak


def make_overlap_candidates(count: int, pattern: str) -> list[_Candidate]:
    if pattern == "disjoint":
        spans = ((4 * index, 4 * index + 3) for index in range(count))
    else:
        spans = ((0, count * 4 - index) for index in range(count))
    return [
        _Candidate(
            entity_type=EntityType.EMAIL,
            start=start,
            end=end,
            confidence=DetectionConfidence.HIGH,
            source="synthetic",
            value="sample",
            priority=2,
        )
        for start, end in spans
    ]


def make_payload(length: int, density: str, fmt: str, depth: int) -> str:
    if density == "dense":
        units = [f"user{index:05d}@example.test " for index in range(length // 24 + 1)]
        content = "".join(units)[:length]
    else:
        content = ("sample text. " * (length // 13 + 1))[:length]
    if fmt == "text":
        return content
    if fmt == "json":
        value: object = {"content": content}
        for _ in range(depth - 1):
            value = {"child": value}
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    lines = ["  " * depth + "content: " + json.dumps(content)]
    for level in reversed(range(depth)):
        lines.insert(0, "  " * level + "child:")
    return "\n".join(lines) + "\n"


def measure_overlap(args: argparse.Namespace) -> dict[str, object]:
    candidates = make_overlap_candidates(args.count, args.pattern)
    for _ in range(2):
        _resolve_overlaps(candidates)
    samples: list[int] = []
    for _ in range(args.reps):
        start = time.perf_counter_ns()
        result = _resolve_overlaps(candidates)
        samples.append(time.perf_counter_ns() - start)
    digest = hashlib.sha256(
        repr([(item.start, item.end, item.priority) for item in result]).encode()
    ).hexdigest()
    tracemalloc.start()
    _resolve_overlaps(candidates)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "mode": "overlap",
        "count": args.count,
        "pattern": args.pattern,
        "accepted": len(result),
        "result_sha256": digest,
        "reps": args.reps,
        "median_wall_ms": statistics.median(samples) / 1_000_000,
        "p95_wall_ms": p95_ms(samples),
        "peak_python_bytes": peak,
        "peak_rss_kib": peak_rss_kib(),
    }


def measure_document(args: argparse.Namespace) -> dict[str, object]:
    payload = make_payload(args.length, args.density, args.format, args.depth)
    key = Fernet.generate_key()
    backend = MemorySigningBackend()
    with tempfile.TemporaryDirectory(prefix="pgw-522-") as temp_dir:
        root = Path(temp_dir)
        profile = root / "profile"
        profile.mkdir(mode=0o700)
        with (
            patch("privacy_gateway.signing_keys._get_backend", lambda: backend),
            patch("privacy_gateway.keystore.get_key", lambda: key),
        ):
            signing = SigningKeys(profile)
            signing.activate(signing.stage_rotation())
            gateway = PrivacyGateway(
                GatewayConfig(
                    signing_profile_dir=profile,
                    workspace_dir=root / "workspace",
                )
            )

            def once() -> tuple[int, str]:
                prepared = gateway.prepare(payload, input_format=args.format)
                try:
                    return prepared.token_count, hashlib.sha256(
                        prepared.text.encode("utf-8")
                    ).hexdigest()
                finally:
                    gateway.discard(prepared.context)

            for _ in range(2):
                once()
            samples: list[int] = []
            result = (0, "")
            for _ in range(args.reps):
                start = time.perf_counter_ns()
                result = once()
                samples.append(time.perf_counter_ns() - start)
            tracemalloc.start()
            once()
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
    return {
        "mode": "document",
        "format": args.format,
        "length_target": args.length,
        "length_actual_bytes": len(payload.encode("utf-8")),
        "density": args.density,
        "depth": args.depth,
        "token_count": result[0],
        "protected_sha256": result[1],
        "reps": args.reps,
        "median_wall_ms": statistics.median(samples) / 1_000_000,
        "p95_wall_ms": p95_ms(samples),
        "peak_python_bytes": peak,
        "peak_rss_kib": peak_rss_kib(),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("overlap", "document"), required=True)
    parser.add_argument("--reps", type=int, default=12)
    parser.add_argument("--count", type=int, default=500)
    parser.add_argument("--pattern", choices=("disjoint", "nested"), default="disjoint")
    parser.add_argument("--format", choices=("text", "json", "yaml"), default="text")
    parser.add_argument("--length", type=int, default=4096)
    parser.add_argument("--density", choices=("sparse", "dense"), default="sparse")
    parser.add_argument("--depth", type=int, default=1)
    args = parser.parse_args()
    if args.reps < 3 or args.count < 1 or args.length < 1 or not 1 <= args.depth <= 64:
        parser.error("invalid benchmark size")
    result = measure_overlap(args) if args.mode == "overlap" else measure_document(args)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
