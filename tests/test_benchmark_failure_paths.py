"""Missing revision replies remain scored against preregistered denominators."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from argparse import Namespace
from pathlib import Path

import pytest
from tools.benchmark import privacy_pipeline as benchmark


def test_worker_read_has_bounded_timeout() -> None:
    worker = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(5)"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        with pytest.raises(TimeoutError):
            benchmark.readline_with_timeout(worker, 0.1)
    finally:
        worker.kill()
        worker.wait(timeout=3)


def test_coordinator_keeps_pair_after_one_worker_times_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = next(case for case in benchmark.fixtures() if case["set"] == "roundtrip")
    known = benchmark.known_correct_control(case)
    benchmark.write(tmp_path / "fixtures.json", [case])
    (tmp_path / "blind-seed").write_text("synthetic-test-seed", encoding="ascii")
    baseline_source = tmp_path / "base"
    candidate_source = tmp_path / "candidate"
    sources = {
        "baseline": {"path": "baseline"},
        "candidate": {"path": "candidate"},
    }
    reg = {
        "git_repository": str(tmp_path),
        "sources": sources,
        "baseline_sha": "a" * 40,
        "candidate_sha": "b" * 40,
        "worker_timeout_seconds": 0.1,
        "digests": {
            "fixtures": benchmark.digest((tmp_path / "fixtures.json").read_bytes())
        },
    }
    monkeypatch.setattr(benchmark, "registration", lambda _folder: reg)
    monkeypatch.setattr(
        benchmark,
        "source_snapshot",
        lambda _repo, source, _sha: sources[
            "baseline" if source == baseline_source else "candidate"
        ],
    )

    class FakePopen:
        def __init__(self, command: list[str], **_kwargs: object) -> None:
            self.name = command[6]
            self.stdin = io.StringIO()
            self.stdout = io.StringIO()
            self.killed = False

        def poll(self) -> int | None:
            return 1 if self.killed else None

        def kill(self) -> None:
            self.killed = True

        def wait(self, timeout: float | None = None) -> int:
            return 1 if self.killed else 0

    def fake_read(worker: FakePopen, _seconds: float) -> str:
        if worker.name == "candidate":
            raise TimeoutError
        return json.dumps({"case_id": case["id"], "observation": known})

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    monkeypatch.setattr(benchmark, "readline_with_timeout", fake_read)
    benchmark.observe_pair(
        Namespace(
            folder=tmp_path,
            baseline_source=baseline_source,
            candidate_source=candidate_source,
        )
    )
    baseline = json.loads((tmp_path / "baseline-observations.json").read_text())
    candidate = json.loads((tmp_path / "candidate-observations.json").read_text())
    assert baseline[0]["observation"]["observation_status"] == "ok"
    assert candidate[0]["observation"]["observation_status"] == "missing"
    assert candidate[0]["observation"]["error"] == "WorkerTimeout"


def test_missing_reply_is_counted_with_fixed_denominator(tmp_path: Path) -> None:
    case = next(
        case
        for case in benchmark.fixtures()
        if case["set"] == "roundtrip" and case["retain"] == [0, 1]
    )
    known = benchmark.known_correct_control(case)
    missing = benchmark.ordered_observations([], [case])[0]
    assert benchmark.observation_status(missing) == "missing"
    assert benchmark.metric(case, missing) == {
        "coverage": [False, False],
        "integrity": False,
        "restoration": False,
    }
    assert benchmark.unexpected_application_error(
        case, dict(known, error="DetectionError")
    )

    fixture_digest = benchmark.write(tmp_path / "fixtures.json", [case])
    benchmark.write(tmp_path / "scoring-cases.json", [case])
    (tmp_path / "blind-seed").write_text("synthetic-test-seed", encoding="ascii")
    controls = ["opaque-control-1", "opaque-control-2"]
    benchmark.write(tmp_path / "controls-map.json", {"ids": controls})
    benchmark.write(tmp_path / "observation-map.json", [0, 0, 0])
    benchmark.write(tmp_path / "blinded-input.json", [])
    registration = {
        "baseline_sha": "a" * 40,
        "candidate_sha": "b" * 40,
        "commands": ["register", f"observe-pair {tmp_path}"],
        "digests": {
            "fixtures": fixture_digest,
            "script": benchmark.digest(Path(benchmark.__file__).read_bytes()),
        },
    }
    benchmark.write(tmp_path / "registration.json", registration)
    leaked = dict(known, protected=known["protected"] + case["slots"][0]["text"])
    changed = dict(known, restored=known["restored"] + "X")
    scores = [
        {
            "case_id": case["id"],
            "metrics": [benchmark.metric(case, known), benchmark.metric(case, missing)],
            "observation_statuses": ["ok", "missing"],
            "unexpected_application_errors": [False, False],
        },
        *[
            {
                "case_id": control_id,
                "metrics": [
                    benchmark.metric(case, known),
                    benchmark.metric(case, fault),
                ],
                "observation_statuses": ["ok", "ok"],
                "unexpected_application_errors": [False, False],
            }
            for control_id, fault in zip(controls, (leaked, changed), strict=True)
        ],
    ]
    benchmark.write(
        tmp_path / "score.json",
        {
            "registration_sha256": benchmark.digest(
                (tmp_path / "registration.json").read_bytes()
            ),
            "blinded_input_sha256": benchmark.digest(
                (tmp_path / "blinded-input.json").read_bytes()
            ),
            "scores": scores,
        },
    )

    benchmark.report(Namespace(folder=tmp_path))
    output = json.loads((tmp_path / "aggregate-report.json").read_text())
    assert output["missing_or_invalid_observations"] == 1
    assert output["observation_failures"]["candidate"] == {"missing": 1, "invalid": 0}
    assert output["unexpected_application_errors"]["candidate"] == 0
    assert output["counts"]["candidate"]["coverage"] == 0
    assert output["transitions"]["coverage"]["pass_to_fail"] == 2
    assert output["accepted"] is False

    evidence = tmp_path / "host-evidence.txt"
    evidence.write_text(
        "synthetic independent host failure evidence\n", encoding="utf-8"
    )
    benchmark.invalidate_infrastructure(
        Namespace(folder=tmp_path, evidence_file=evidence, cause_code="host_storage")
    )
    benchmark.report(Namespace(folder=tmp_path))
    invalid_batch = json.loads((tmp_path / "aggregate-report.json").read_text())
    assert invalid_batch["batch_valid"] is False
    assert invalid_batch["infrastructure_failure"] == "host_storage"
    retry = tmp_path / "retry"
    benchmark.retry_infrastructure(Namespace(folder=tmp_path, destination=retry))
    assert (retry / "registration.json").read_bytes() == (
        tmp_path / "registration.json"
    ).read_bytes()
    assert not (retry / "infrastructure-failure.json").exists()
