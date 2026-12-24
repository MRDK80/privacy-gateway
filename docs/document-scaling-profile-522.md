# Synthetic document scaling profile (#522)

## Scope and method

The baseline is roadmap commit `dbd049899c5838f258eb6bc3e9bb6892e7fe6ac4`.
The optimized runtime was measured at implementation commit
`fdd9d479adbab25240d9094f67bda5621fdb270f`. The benchmark program in
[`tools/benchmark_document_scaling.py`](../tools/benchmark_document_scaling.py)
reproduces the private program used for both measurements. Its RSS helper was
later made portable after Windows CI found a platform-specific type error;
Linux measurement behavior is unchanged. It uses only synthetic text and an
in-memory signing backend and key. It never consults the system keyring, and
the Library `prepare` path writes only to a temporary directory on the local
test disk.

Measurements used Linux Mint 22.3, Python 3.12.3, and an AMD Ryzen 5 5600.
Each case ran in a fresh process, with two warm-up calls and 12 timed document
calls or 20 timed overlap calls. p95 is the nearest-rank wall-time sample;
peak RSS is the process high-water mark, and peak Python allocation is from a
separate `tracemalloc` call after timing. File writes and cleanup are included
in document timings. These single-host samples describe this setup, not an
availability or cross-platform latency guarantee.
On platforms without the POSIX `resource` module, the benchmark reports a null
RSS field while retaining wall time and traced Python allocation.

The document matrix changes text length, finding density, and JSON/YAML
collection depth while staying below the structured-input limits. `dense`
uses repeated synthetic email-like matches; `sparse` has no matches. Structured
cases use about 16 KiB of dense content at requested depths 1 and 32. Actual
byte lengths, token counts, sample summaries and protected-output hashes were
retained with the local benchmark results.

## Results

| Format/case | Actual input | Tokens | p95 before → after (ms) | Peak RSS before → after (MiB) |
| --- | ---: | ---: | ---: | ---: |
| Text sparse | 4,096 B | 0 | 5.94 → 6.23 | 38.7 → 38.3 |
| Text dense | 3,933 B | 171 | 8.70 → 6.63 | 39.8 → 39.5 |
| Text sparse | 16,384 B | 0 | 13.23 → 12.23 | 38.9 → 38.7 |
| Text dense | 15,709 B | 683 | 37.73 → 20.67 | 42.6 → 42.9 |
| Text sparse | 65,536 B | 0 | 40.73 → 39.97 | 39.1 → 38.8 |
| Text dense | 62,813 B | 2,731 | 354.49 → 72.24 | 53.0 → 53.2 |
| JSON dense, depth 1 | 15,723 B | 683 | 73.61 → 55.02 | 42.8 → 42.7 |
| JSON dense, depth 32 | 16,033 B | 683 | 74.70 → 57.06 | 42.8 → 43.0 |
| YAML dense, depth 1 | 15,730 B | 683 | 83.08 → 68.35 | 42.8 → 42.7 |
| YAML dense, depth 32 | 17,001 B | 683 | 87.40 → 72.79 | 43.1 → 42.9 |

All ten document cases produced the same protected-text SHA-256 and token
count before and after the change. The dense 62,813-byte text case improved
about 4.9 times in p95. Its traced peak Python allocation stayed near 6.55
MiB; process peak RSS changed from about 53.0 to 53.2 MiB. Sparse cases did
not materially improve, which is consistent with the overlap scans affecting
high finding counts.

`_resolve_overlaps` was also measured alone with synthetic candidates:

| Candidate pattern | Count | Accepted | p95 before → after (ms) |
| --- | ---: | ---: | ---: |
| Disjoint | 100 | 100 | 0.267 → 0.029 |
| Disjoint | 500 | 500 | 5.661 → 0.149 |
| Disjoint | 2,000 | 2,000 | 100.130 → 0.607 |
| Disjoint | 4,000 | 4,000 | 364.019 → 1.651 |
| Nested | 4,000 | 1 | 1.533 → 0.917 |

The resolver produced the same ordered candidate hashes for all eight isolated
cases. A `cProfile` run of the dense 62,813-byte text case placed 3.60 of
8.50 cumulative seconds in `_resolve_overlaps` across eight calls and 3.52
seconds in `tokenize`, with approximately 29.8 million overlap comparisons in
each. After the change, those calls took 0.30 and 0.19 cumulative seconds,
respectively, in the same profiling setup. Profiling adds overhead, so these
times are evidence for location, not the benchmark latency values above.

## Change and compatibility

The resolver retains its priority, length, start, duplicate and output-order
rules. It keeps accepted positive-length spans ordered by start and checks
only adjacent intervals before insertion. The tokenizer visits findings from
right to left, so its most recently accepted positive-length span is the only
one a new span can intersect. Both functions retain the previous full scan if
any internal span has nonpositive length. Inserting into the resolver's Python
list can still move many entries for adversarial acceptance orders; the change
does not claim a worst-case complexity bound for every candidate pattern. No
public API or token format changed.

The new compatibility tests compare the resolver with the previous selection
policy over seeded mixed spans and compare dense and overlapping tokenization
outputs. The existing synthetic CLI/Library and structured round-trip tests
remain in the full quality gate. The profile does not establish a memory
reduction, prove every possible dynamic integration, or cover inputs above the
document resource limits. A later change to serialization or validation needs
its own measured case and security review.
