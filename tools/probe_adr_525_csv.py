"""Synthetic CSV parsing probe for proposed ADR-525; not product code."""

from __future__ import annotations

import csv
import io
import subprocess
import sys


def compare_revisions(base: str, head: str) -> None:
    actual = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True
    ).strip()
    if actual != head:
        raise ValueError("checkout is not the requested candidate HEAD")
    for revision in (base, head):
        subprocess.run(
            ["git", "rev-parse", "--verify", f"{revision}^{{commit}}"],
            check=True,
            stdout=subprocess.DEVNULL,
        )
    paths = [
        "docs/ADR-525-format-expansion-evaluation.md",
        "tools/probe_adr_525_csv.py",
    ]
    subprocess.run(["git", "diff", "--check", base, head, "--", *paths], check=True)
    subprocess.run(["git", "diff", "--stat", base, head, "--", *paths], check=True)
    print(f"Pinned comparison: {base} -> {head}")


def parse_table(source: str) -> list[list[str]]:
    rows = list(csv.reader(io.StringIO(source, newline=""), strict=True))
    if not rows or not rows[0] or any(not cell for cell in rows[0]):
        raise ValueError("missing or duplicate headers")
    if len(rows[0]) != len(set(rows[0])):
        raise ValueError("missing or duplicate headers")
    if any(len(row) != len(rows[0]) for row in rows[1:]):
        raise ValueError("inconsistent row width")
    return rows


def main() -> None:
    if len(sys.argv) == 3:
        compare_revisions(sys.argv[1], sys.argv[2])
    elif len(sys.argv) != 1:
        raise SystemExit("usage: probe_adr_525_csv.py [base-sha head-sha]")
    expected = [
        ["language", "note", "contact"],
        ["ru", 'Строка, "А"\nПродолжение', "synthetic@example.test"],
        ["en", "Quoted, value", "example@example.test"],
    ]
    output = io.StringIO(newline="")
    csv.writer(output, lineterminator="\r\n").writerows(expected)
    assert parse_table(output.getvalue()) == expected
    for rejected in (
        "name,name\r\na,b\r\n",
        "name,\r\na,b\r\n",
        "name,note\r\na\r\n",
    ):
        try:
            parse_table(rejected)
        except ValueError:
            continue
        raise AssertionError("refusal candidate was accepted")
    print("CSV synthetic decoded-cell round trip: PASS")
    print("Duplicate/empty-header and row-width probes: PASS")
    print("Product support or export safety: NOT TESTED")


if __name__ == "__main__":
    main()
