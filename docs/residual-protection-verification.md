# Verification of explicitly marked private values

This report records the combined verification for
[#560](https://github.com/MRDK80/allonym/issues/560) after the PERSON, METRIC,
and DURATION changes in [ADR-556](ADR-556-contextual-residual-protection.md).
The product behavior compared here is pinned to the #555 baseline
`385b9b27623e25bd4a46e5d09e2c0749a40507c3` and the integrated roadmap
`263763981e053deb55c67a12665c828c44100abc`. The latter follows #557, #558 and
#559. The report itself has no runtime changes.

## Frozen matrix

The original 80 synthetic RU/EN fixtures and benchmark from #516 were replayed
with the same registered scoring rules and detector options. The registration
SHA-256 was `19246f2a41c0866038fce79095155f43418c4ee52bf65f40249e95759de08d7c`.
The original benchmark bytes were used. A local adapter resolved the renamed
package imports on the candidate.

| Measure | #555 baseline | Integrated roadmap |
| --- | ---: | ---: |
| Detector true positives | 30 | 34 |
| Detector false positives | 2 | 2 |
| Detector false negatives | 10 | 6 |
| Detector true negatives | 38 | 38 |
| Private target values still present in OK outbound text | 6 | 0 |
| Blocked positives | 12 | 12 |

The six outbound misses at baseline comprised one RU case and one EN case
for each of the three target classes. On the roadmap, the original detector
oracle still counts the two person cases as false negatives because it
expects the audit subtype `DICTIONARY_OOV`; the product uses `PERSON`.
The protected values and the actual token type are checked separately.
The other four false negatives are the RU and EN IPv6 and Bearer cases.
Independent validation still blocks all four. Eight positive secret cases
also remain blocked. The two false positives are the previously recorded
public endpoint-notation cases.

## Independent holdout and interfaces

A separate contributor fixed seed `56091991` and registered the held-out
inventory before measuring candidate behavior. The case SHA-256 was
`d6e7965ac8aef63db604222287a0147a0614d0ac4bef64ab42379f3935df5784`.
All **90/90** checks passed. There were 45 checks per language, 30 per format,
and 18 combinations of class, language, and format. The table reports only
aggregate results.

| Scenario | Passed | Total |
| --- | ---: | ---: |
| Marked private values with public neighbors | 36 | 36 |
| Standalone public controls | 18 | 18 |
| Conflicting marks | 18 | 18 |
| Routing denials | 6 | 6 |
| Nonstring private fields | 12 | 12 |

Another **23/23** pinned CLI and Library API scenarios passed. They exercised
prepare and strict restore for RU/EN text, JSON and YAML, including exact
characters and line endings for text, decoded structure, types and values
for structured data, and refusal without export. The runs used synthetic
data and in-process test keys, with local temporary artifacts.

## Limits

These finite fixtures measure the approved explicit markings. They do not
establish population recall or replace manual review before external
handoff. The existing independent validator can still refuse some recognized
labels or longer structured keys. The checks apply to the pinned source,
not every possible profile or external consumer. Release approval is tracked
separately in [#554](https://github.com/MRDK80/allonym/issues/554).
