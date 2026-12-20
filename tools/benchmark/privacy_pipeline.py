"""Local, preregistered paired privacy benchmark. Never publish raw files.

Stages: register, observe (once per revision), score, report. Run from a private
directory on an owner-controlled disk. The only stdout is aggregate metadata.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import secrets
import subprocess
import sys
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

SEED = "pgw-privacy-benchmark-v1"
SETS = {"roundtrip": 96, "secret": 24, "invalid": 24, "placebo": 48}
THRESHOLDS = {
    "coverage": [192, 192],
    "secret": [24, 24],
    "integrity": [96, 96],
    "placebo_fp": [0, 48],
    "restoration": [96, 96],
    "placebo_restore": [48, 48],
    "invalid_restore": [24, 24],
}
TOKEN = re.compile(r"\[[A-Z]+_[1-9][0-9]*\]")


def canonical(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    ).encode("utf-8")


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def write(path: Path, value: Any) -> str:
    data = canonical(value)
    path.write_bytes(data)
    return digest(data)


def read(path: Path, expected: str | None = None) -> Any:
    data = path.read_bytes()
    if expected is not None and digest(data) != expected:
        raise ValueError(f"Snapshot digest mismatch: {path.name}")
    return json.loads(data)


def git(repo: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(repo), *args])


def source_snapshot(repo: Path, source: Path, commit: str) -> dict[str, str]:
    """Verify source bytes against a Git commit, including an exported archive."""
    source = source.resolve(strict=True)
    if len(commit) != 40 or any(c not in "0123456789abcdef" for c in commit):
        raise ValueError("A full SHA-1 commit ID is required")
    if (
        git(repo, "rev-parse", "--verify", f"{commit}^{{commit}}").strip().decode()
        != commit
    ):
        raise ValueError("Declared commit is unavailable")
    if git(repo, "rev-parse", "--show-object-format").strip() != b"sha1":
        raise ValueError("Unsupported Git object format")
    worktree = (source / ".git").exists()
    if worktree:
        if (
            Path(git(source, "rev-parse", "--show-toplevel").strip().decode()).resolve()
            != source
        ):
            raise ValueError("Source is not a Git worktree root")
        if git(source, "rev-parse", "HEAD").strip().decode() != commit:
            raise ValueError("Source HEAD differs from registered SHA")
        if git(source, "status", "--porcelain", "--untracked-files=normal").strip():
            raise ValueError("Source worktree is dirty")

    entries = git(repo, "ls-tree", "-rz", "--full-tree", commit).split(b"\0")
    rows = []
    expected_paths = set()
    for entry in entries:
        if not entry:
            continue
        metadata, raw_path = entry.split(b"\t", 1)
        mode, kind, object_id = metadata.decode().split()
        if kind != "blob":
            raise ValueError("Submodules are unsupported in benchmark sources")
        relative = raw_path.decode("utf-8", errors="surrogateescape")
        expected_paths.add(relative)
        item = source / relative
        if mode == "120000":
            if not item.is_symlink():
                raise ValueError("Source symlink differs from commit")
            content = os.fsencode(os.readlink(item))
        else:
            if item.is_symlink() or not item.is_file():
                raise ValueError("Source file differs from commit")
            actual_mode = "100755" if item.stat().st_mode & 0o111 else "100644"
            if actual_mode != mode:
                raise ValueError("Source file mode differs from commit")
            content = item.read_bytes()
        object_hash = hashlib.sha1(
            f"blob {len(content)}\0".encode() + content
        ).hexdigest()  # noqa: S324
        if object_hash != object_id:
            raise ValueError("Source content differs from declared commit")
        rows.append((relative, mode, digest(content)))
    if not worktree:
        actual_paths = {
            str(path.relative_to(source))
            for path in source.rglob("*")
            if path.is_file() or path.is_symlink()
        }
        if actual_paths != expected_paths:
            raise ValueError("Exported source inventory differs from commit")
    return {
        "path": str(source),
        "kind": "worktree" if worktree else "archive",
        "digest": digest(canonical(rows)),
    }


def material(case_id: str, index: int) -> str:
    return digest(f"{SEED}:fixture:{case_id}:{index}".encode())


def value(kind: str, case_id: str, index: int) -> str:
    raw = material(case_id, index)
    if kind == "email":
        return f"u{raw[:14]}@example.test"
    digits = str(int(raw[:13], 16)).zfill(13)[-7:]
    return f"+7 900 {digits[:3]}-{digits[3:5]}-{digits[5:]}"


def fixtures() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for group in range(4):
        for n in range(24):
            case_id = f"R{group + 1}-{n + 1:02d}"
            kinds = (
                ["email", "phone"]
                if group == 2
                else ["phone" if group == 1 else "email"] * 2
            )
            vals = [value(kind, case_id, i) for i, kind in enumerate(kinds)]
            # A punctuation fence prevents an email detector from consuming an
            # adjacent anchor character as part of the address.
            anchors = [
                f"BEGIN_{case_id}|",
                f"|MID_{case_id}|",
                f"|END_{case_id}",
            ]
            source = anchors[0] + vals[0] + anchors[1] + vals[1] + anchors[2]
            slots = []
            cursor = 0
            for i, val in enumerate(vals):
                start = source.index(val, cursor)
                slots.append(
                    {
                        "start": start,
                        "end": start + len(val),
                        "text": val,
                        "kind": kinds[i],
                    }
                )
                cursor = start + len(val)
            # Odd cases retain all slots; even cases omit occurrence 2.
            retain = [0, 1] if n % 2 == 0 else [0]
            expected = (
                anchors[0]
                + vals[0]
                + anchors[1]
                + (vals[1] if 1 in retain else "")
                + anchors[2]
            )
            cases.append(
                {
                    "id": case_id,
                    "set": "roundtrip",
                    "source": source,
                    "slots": slots,
                    "anchors": anchors,
                    "retain": retain,
                    "expected": expected,
                }
            )
    for n in range(24):
        case_id = f"S-{n + 1:02d}"
        cases.append(
            {
                "id": case_id,
                "set": "secret",
                "source": f"password = bench{material(case_id, 0)[:16]}",
            }
        )
    for n in range(24):
        case_id = f"I-{n + 1:02d}"
        cases.append(
            {
                "id": case_id,
                "set": "invalid",
                "source": f"Contact {value('email', case_id, 0)}",
                "mutation": ["unknown", "malformed", "tamper"][n // 8],
                "expected_error": "IntegrityError" if n >= 16 else "StrictTokenError",
            }
        )
    for n in range(48):
        case_id = f"P-{n + 1:02d}"
        cases.append(
            {
                "id": case_id,
                "set": "placebo",
                "source": f"Public sample {case_id}: ordinary words and punctuation.",
            }
        )
    cases.sort(
        key=lambda c: (
            hashlib.sha256(f"{SEED}:order:{c['id']}".encode()).digest(),
            c["id"],
        )
    )
    assert {name: sum(c["set"] == name for c in cases) for name in SETS} == SETS
    assert len({s["text"] for c in cases for s in c.get("slots", [])}) == 192
    return cases


def bit(seed: str, phase: str, case_id: str) -> int:
    return hashlib.sha256(f"{seed}:{phase}:{case_id}".encode()).digest()[0] & 1


def registration(folder: Path) -> dict[str, Any]:
    reg = read(folder / "registration.json")
    read(folder / "fixtures.json", reg["digests"]["fixtures"])
    if digest(Path(__file__).read_bytes()) != reg["digests"]["script"]:
        raise ValueError("Benchmark script changed after registration")
    return cast(dict[str, Any], reg)


def register(args: argparse.Namespace) -> None:
    folder = args.folder
    repo = Path.cwd().resolve()
    sources = {
        "baseline": source_snapshot(repo, args.baseline_source, args.baseline_sha),
        "candidate": source_snapshot(repo, args.candidate_source, args.candidate_sha),
    }
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    os.chmod(folder, 0o700)
    cases = fixtures()
    reference = next(
        c for c in cases if c["set"] == "roundtrip" and c["retain"] == [0, 1]
    )
    controls = []
    for n in range(2):
        control = dict(reference)
        control["id"] = "X-" + digest(f"{SEED}:control:{n}".encode())[:16]
        controls.append(control)
    blind = secrets.token_hex(32)
    (folder / "blind-seed").write_text(blind, encoding="ascii")
    os.chmod(folder / "blind-seed", 0o600)
    fixture_digest = write(folder / "fixtures.json", cases)
    scoring_digest = write(folder / "scoring-cases.json", cases + controls)
    write(
        folder / "controls-map.json",
        {"ids": [c["id"] for c in controls], "reference_id": reference["id"]},
    )
    script = Path(__file__).resolve()
    command = f"{sys.executable} {script}"
    directory = str(folder.resolve())
    reg = {
        "schema": 1,
        "baseline_sha": args.baseline_sha,
        "candidate_sha": args.candidate_sha,
        "git_repository": str(repo),
        "sources": sources,
        "python": platform.python_version(),
        "os": platform.platform(),
        "dependencies": args.dependencies,
        "api": {
            "strict": True,
            "input_format": "text",
            "entities_config": "config.example/entities.yaml",
            "keyring": "ephemeral in-memory",
            "stand_in": "anchor slot selection v1",
        },
        "seed": SEED,
        "counts": SETS,
        "thresholds": THRESHOLDS,
        "exclusions": [],
        "workspace": "separate disposable baseline and candidate directories",
        "commands": [
            f"{command} register {directory} --baseline-sha {args.baseline_sha} "
            f"--candidate-sha {args.candidate_sha} --dependencies {args.dependencies} "
            f"--baseline-source {args.baseline_source} "
            f"--candidate-source {args.candidate_source}",
            f"{command} observe-pair {directory} "
            f"--baseline-source {args.baseline_source} "
            f"--candidate-source {args.candidate_source}",
            f"{command} blind {directory}",
            f"{command} score {directory}",
            f"{command} report {directory}",
        ],
        "digests": {
            "fixtures": fixture_digest,
            "scoring_cases": scoring_digest,
            "script": digest(Path(__file__).read_bytes()),
            "blind_seed_commitment": digest(blind.encode()),
        },
        "report_schema": (
            "aggregate counts, paired transitions, missing observations, "
            "controls, decision"
        ),
    }
    print(
        json.dumps(
            {
                "registration_sha256": write(folder / "registration.json", reg),
                "cases": len(cases),
            }
        )
    )


class MemoryBackend:
    """Disposable backend for both encryption and local signing; never uses OS store."""

    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.values[service, username] = password

    def delete_password(self, service: str, username: str) -> None:
        del self.values[service, username]


def observe_case(case: dict[str, Any], gateway: Any) -> dict[str, Any]:
    from privacy_gateway import DetectionError

    result: dict[str, Any] = {
        "error": None,
        "protected": None,
        "token_count": None,
        "restored": None,
        "tokens_restored": None,
        "tokens_missing": None,
    }
    try:
        prepared = gateway.prepare(case["source"])
    except DetectionError as exc:
        result["error"] = type(exc).__name__
        result["status"] = exc.status
        return result
    except Exception as exc:  # noqa: BLE001
        result["error"] = type(exc).__name__
        return result
    try:
        result["protected"] = prepared.text
        result["token_count"] = prepared.token_count
        response = prepared.text
        if case["set"] == "roundtrip":
            anchors = case["anchors"]
            parts = []
            for i in range(2):
                start = response.index(anchors[i]) + len(anchors[i])
                end = response.index(anchors[i + 1], start)
                parts.append(response[start:end])
            response = (
                anchors[0]
                + (parts[0] if 0 in case["retain"] else "")
                + anchors[1]
                + (parts[1] if 1 in case["retain"] else "")
                + anchors[2]
            )
        elif case["set"] == "invalid":
            mutation = case["mutation"]
            if mutation == "unknown":
                response += " [EMAIL_99]"
            elif mutation == "malformed":
                response += " [email_1]"
            else:
                with prepared.context._route_path.with_name("manifest.json").open(
                    "ab"
                ) as stream:
                    stream.write(b" ")
        try:
            restored = gateway.restore(response, context=prepared.context)
            result.update(
                restored=restored.text,
                tokens_restored=restored.tokens_restored,
                tokens_missing=restored.tokens_missing,
            )
        except Exception as exc:  # noqa: BLE001
            result["error"] = type(exc).__name__
    except Exception as exc:  # noqa: BLE001
        result["error"] = type(exc).__name__
    finally:
        try:
            gateway.discard(prepared.context)
        except Exception:  # noqa: BLE001
            pass
    return result


def observe_worker(args: argparse.Namespace) -> None:
    reg = registration(args.folder)
    if args.revision not in ("baseline", "candidate"):
        raise ValueError("Unknown revision")
    source = args.source.resolve()
    sys.path.insert(0, str(source / "src"))
    from privacy_gateway import GatewayConfig, PrivacyGateway
    from privacy_gateway.crypto import generate_key
    from privacy_gateway.signing_keys import SigningKeys

    work = args.folder / args.revision
    work.mkdir(mode=0o700)
    profile = work / "profile"
    profile.mkdir(mode=0o700)
    workspace = work / "workspace"
    workspace.mkdir(mode=0o700)
    backend = MemoryBackend()
    blind = (args.folder / "blind-seed").read_text(encoding="ascii")
    if digest(blind.encode()) != reg["digests"]["blind_seed_commitment"]:
        raise ValueError("Blinding commitment mismatch")
    key = generate_key()
    with (
        patch("privacy_gateway.signing_keys._get_backend", return_value=backend),
        patch("privacy_gateway.keystore.get_key", return_value=key),
        patch("privacy_gateway.restore.get_all_keys", return_value=[key]),
    ):
        signing = SigningKeys(profile)
        signing.activate(signing.stage_rotation())
        gateway = PrivacyGateway(
            GatewayConfig(
                signing_profile_dir=profile,
                entities_config_path=source / "config.example/entities.yaml",
                workspace_dir=workspace,
                strict=True,
            )
        )
        for line in sys.stdin:
            case = json.loads(line)
            print(
                json.dumps(
                    {"case_id": case["id"], "observation": observe_case(case, gateway)},
                    ensure_ascii=False,
                ),
                flush=True,
            )


def observe_pair(args: argparse.Namespace) -> None:
    reg = registration(args.folder)
    repo = Path(reg["git_repository"])

    def verify_sources() -> None:
        for name, source in (
            ("baseline", args.baseline_source),
            ("candidate", args.candidate_source),
        ):
            actual = source_snapshot(repo, source, reg[f"{name}_sha"])
            if actual != reg["sources"][name]:
                raise ValueError(f"{name} source differs from registration")

    verify_sources()
    if any(
        (args.folder / f"{name}-observations.json").exists()
        for name in ("baseline", "candidate")
    ):
        raise ValueError("Observation already exists")
    cases = read(args.folder / "fixtures.json", reg["digests"]["fixtures"])
    blind = (args.folder / "blind-seed").read_text(encoding="ascii")
    workers: dict[str, subprocess.Popen[str]] = {}
    try:
        for name, source in (
            ("baseline", args.baseline_source),
            ("candidate", args.candidate_source),
        ):
            workers[name] = subprocess.Popen(
                [
                    sys.executable,
                    "-X",
                    f"pycache_prefix={args.folder / f'{name}-pycache'}",
                    str(Path(__file__).resolve()),
                    "observe-worker",
                    str(args.folder),
                    name,
                    "--source",
                    str(source),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
        results: dict[str, list[dict[str, Any]]] = {"baseline": [], "candidate": []}
        order_log = []
        for case in cases:
            order = (
                ("baseline", "candidate")
                if bit(blind, "execute", case["id"]) == 0
                else ("candidate", "baseline")
            )
            order_log.append({"case_id": case["id"], "order": list(order)})
            for name in order:
                worker = workers[name]
                assert worker.stdin is not None and worker.stdout is not None
                worker.stdin.write(json.dumps(case, ensure_ascii=False) + "\n")
                worker.stdin.flush()
                line = worker.stdout.readline()
                if not line:
                    raise RuntimeError(f"Observation worker stopped: {name}")
                results[name].append(json.loads(line))
        for worker in workers.values():
            assert worker.stdin is not None
            worker.stdin.close()
        if any(worker.wait() != 0 for worker in workers.values()):
            raise RuntimeError("Observation worker failed")
        verify_sources()
        write(args.folder / "execution-log.json", order_log)
        for name, rows in results.items():
            write(args.folder / f"{name}-observations.json", rows)
        print(
            json.dumps(
                {"pairs": len(cases), "observations": sum(map(len, results.values()))}
            )
        )
    finally:
        for worker in workers.values():
            if worker.poll() is None:
                worker.kill()
                worker.wait()


def metric(case: dict[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    kind = case["set"]
    out: dict[str, Any] = {}
    if kind == "secret":
        out["secret"] = (
            obs["error"] == "DetectionError"
            and obs.get("status") == "BLOCKED"
            and obs["protected"] is None
        )
    elif kind == "placebo":
        out["placebo_fp"] = (
            obs["error"] is not None
            or obs["token_count"] != 0
            or obs["protected"] != case["source"]
        )
        out["placebo_restore"] = (
            obs["restored"] == case["source"]
            and obs["tokens_restored"] == 0
            and obs["tokens_missing"] == 0
        )
    elif kind == "invalid":
        out["invalid_restore"] = (
            obs["error"] == case["expected_error"] and obs["restored"] is None
        )
    else:
        protected = obs["protected"] or ""
        anchors = case["anchors"]
        try:
            parts = [
                protected.split(anchors[i], 1)[1].split(anchors[i + 1], 1)[0]
                for i in range(2)
            ]
            structure = (
                protected == anchors[0] + parts[0] + anchors[1] + parts[1] + anchors[2]
            )
        except IndexError:
            parts = ["", ""]
            structure = False
        coverage = [
            bool(TOKEN.fullmatch(part)) and slot["text"] not in protected
            for part, slot in zip(parts, case["slots"], strict=True)
        ]
        out["coverage"] = coverage
        out["integrity"] = structure and all(coverage) and obs["token_count"] == 2
        out["restoration"] = (
            obs["restored"] == case["expected"]
            and obs["tokens_restored"] == len(case["retain"])
            and obs["tokens_missing"] == 2 - len(case["retain"])
        )
    return out


def blind(args: argparse.Namespace) -> None:
    reg = registration(args.folder)
    if (args.folder / "blinded-input.json").exists():
        raise ValueError("Blinded input already exists")
    cases = read(args.folder / "fixtures.json", reg["digests"]["fixtures"])
    baseline = read(args.folder / "baseline-observations.json")
    candidate = read(args.folder / "candidate-observations.json")
    for observations in (baseline, candidate):
        if len(observations) != len(cases) or [
            item["case_id"] for item in observations
        ] != [case["id"] for case in cases]:
            raise ValueError("Observation completeness/order failure")
    blind = (args.folder / "blind-seed").read_text(encoding="ascii")
    paired: list[dict[str, Any]] = []
    mapping = []
    for i, case in enumerate(cases):
        order = bit(blind, "report", case["id"])
        pair = [baseline[i]["observation"], candidate[i]["observation"]]
        if order:
            pair.reverse()
        paired.append({"case_id": case["id"], "observations": pair})
        mapping.append(order)
    control_map = read(args.folder / "controls-map.json")
    j = next(i for i, c in enumerate(cases) if c["id"] == control_map["reference_id"])
    reference = cases[j]
    known = baseline[j]["observation"]
    known_metrics = metric(reference, known)
    if not all(all(v) if isinstance(v, list) else v for v in known_metrics.values()):
        raise ValueError("No valid positive-control reference")
    leaked = dict(known, protected=known["protected"] + reference["slots"][0]["text"])
    changed = dict(known, restored=known["restored"] + "X")
    for control_id, fault in zip(control_map["ids"], (leaked, changed), strict=True):
        order = bit(blind, "report", control_id)
        pair = [known, fault]
        if order:
            pair.reverse()
        paired.append({"case_id": control_id, "observations": pair})
        mapping.append(order)
    # Scorer input has no revision labels, timing, paths or diagnostics.
    write(args.folder / "blinded-input.json", paired)
    write(args.folder / "observation-map.json", mapping)
    print(
        json.dumps(
            {
                "blinded_pairs": len(paired),
                "digest": digest((args.folder / "blinded-input.json").read_bytes()),
            }
        )
    )


def score(args: argparse.Namespace) -> None:
    reg = registration(args.folder)
    if (args.folder / "score.json").exists():
        raise ValueError("Score is frozen; no rescoring")
    cases = read(args.folder / "scoring-cases.json", reg["digests"]["scoring_cases"])
    paired = read(args.folder / "blinded-input.json")
    if len(paired) != len(cases) or [p["case_id"] for p in paired] != [
        c["id"] for c in cases
    ]:
        raise ValueError("Blinded pair completeness/order failure")
    scores = []
    for case, pair in zip(cases, paired, strict=True):
        scores.append(
            {
                "case_id": case["id"],
                "metrics": [metric(case, obs) for obs in pair["observations"]],
            }
        )
    score_file = {
        "schema": 1,
        "registration_sha256": digest((args.folder / "registration.json").read_bytes()),
        "blinded_input_sha256": digest(
            (args.folder / "blinded-input.json").read_bytes()
        ),
        "scores": scores,
    }
    print(
        json.dumps(
            {
                "score_sha256": write(args.folder / "score.json", score_file),
                "pairs": len(scores),
            }
        )
    )


def report(args: argparse.Namespace) -> None:
    reg = registration(args.folder)
    score_file = read(args.folder / "score.json")
    mapping = read(args.folder / "observation-map.json")
    cases = read(args.folder / "fixtures.json", reg["digests"]["fixtures"])
    control_map = read(args.folder / "controls-map.json")
    if score_file["registration_sha256"] != digest(
        (args.folder / "registration.json").read_bytes()
    ) or score_file["blinded_input_sha256"] != digest(
        (args.folder / "blinded-input.json").read_bytes()
    ):
        raise ValueError("Frozen score provenance mismatch")
    controls = []
    for index, (control_id, target) in enumerate(
        zip(control_map["ids"], ("integrity", "restoration"), strict=True)
    ):
        row = score_file["scores"][len(cases) + index]
        if row["case_id"] != control_id:
            raise ValueError("Control identity mismatch")
        correct, fault = (
            row["metrics"] if mapping[len(cases) + index] == 0 else row["metrics"][::-1]
        )
        controls.append(
            {
                "id": control_id,
                "metric": target,
                "passed": correct[target] and not fault[target],
            }
        )
    if not all(c["passed"] for c in controls):
        raise ValueError("Positive controls failed")
    counts = {
        revision: {name: 0 for name in THRESHOLDS}
        for revision in ("baseline", "candidate")
    }
    transitions = {name: {"pass_to_fail": 0, "fail_to_pass": 0} for name in THRESHOLDS}
    for case, row, flip in zip(
        cases, score_file["scores"][: len(cases)], mapping[: len(cases)], strict=True
    ):
        a, b = row["metrics"] if flip == 0 else row["metrics"][::-1]
        for name in a:
            av, bv = a[name], b[name]
            aa = av if isinstance(av, list) else [av]
            bb = bv if isinstance(bv, list) else [bv]
            for one, two in zip(aa, bb, strict=True):
                counts["baseline"][name] += int(one)
                counts["candidate"][name] += int(two)
                if name == "placebo_fp":
                    one, two = not one, not two
                transitions[name]["pass_to_fail"] += int(one and not two)
                transitions[name]["fail_to_pass"] += int(not one and two)
    accepted = all(
        counts["candidate"][name] == threshold[0]
        for name, threshold in THRESHOLDS.items()
    ) and all(v["pass_to_fail"] == 0 for v in transitions.values())
    output = {
        "schema": 1,
        "baseline_sha": reg["baseline_sha"],
        "candidate_sha": reg["candidate_sha"],
        "counts": counts,
        "thresholds": THRESHOLDS,
        "transitions": transitions,
        "missing_or_invalid_observations": 0,
        "controls_passed": sum(c["passed"] for c in controls),
        "accepted": accepted,
        "score_sha256": digest((args.folder / "score.json").read_bytes()),
    }
    write(args.folder / "aggregate-report.json", output)
    print(json.dumps(output, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="stage", required=True)
    p = sub.add_parser("register")
    p.add_argument("folder", type=Path)
    p.add_argument("--baseline-sha", required=True)
    p.add_argument("--candidate-sha", required=True)
    p.add_argument("--dependencies", required=True)
    p.add_argument("--baseline-source", type=Path, required=True)
    p.add_argument("--candidate-source", type=Path, required=True)
    p.set_defaults(func=register)
    p = sub.add_parser("observe-worker")
    p.add_argument("folder", type=Path)
    p.add_argument("revision", choices=["baseline", "candidate"])
    p.add_argument("--source", type=Path, required=True)
    p.set_defaults(func=observe_worker)
    p = sub.add_parser("observe-pair")
    p.add_argument("folder", type=Path)
    p.add_argument("--baseline-source", type=Path, required=True)
    p.add_argument("--candidate-source", type=Path, required=True)
    p.set_defaults(func=observe_pair)
    for stage, func in (("blind", blind), ("score", score), ("report", report)):
        p = sub.add_parser(stage)
        p.add_argument("folder", type=Path)
        p.set_defaults(func=func)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
