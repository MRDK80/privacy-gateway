# ADR-520: Reject the small bilingual spaCy pair for integration

Status: evaluated for #520; candidate rejected under the frozen
[preregistration](ner-next-experiment.md). No runtime or routing change.

## Decision

The pair of `ru_core_news_sm` and `en_core_web_sm` 3.8.0 with spaCy 3.8.18
meets all three resource limits, but combined quality passes **zero of six**
RU/EN × PERSON/ORG/LOC groups. Do not integrate this candidate. Keep the
current detector and dictionary behavior. A later model or overlap policy
requires its own preregistration and a fresh holdout.

## Frozen inputs and separation

The evaluator, baseline scorer, dictionary and protocol were frozen at
roadmap SHA `dbfddded594ede17c8c44f9570bbcb7f34003f09` before the new
corpus was authored. The local preregistration digest is
`09b2af687a6669dd3019b9e54d70fdb489b9c2908d20216efea4aa84b9eb6ba4`.
The publisher's model wheel SHA-256 digests are:

| Wheel | SHA-256 |
| --- | --- |
| `ru_core_news_sm-3.8.0-py3-none-any.whl` | `69978d47b43e2c4f329bebdb155e8e9d3861bba1a58ba25551419dae7d7e07fc` |
| `en_core_web_sm-3.8.0-py3-none-any.whl` | `1932429db727d4bff3deed6b34cfc05df17794f4a52eeb26cf8928f7c1a0fb85` |

Both downloaded release wheels matched those hashes. All dependencies were
staged locally and installed into a separate Python 3.12.3 venv with
`--no-index --find-links`; `pip check` passed. Only `tok2vec` and `ner` were
loaded in each model, and the expected labels were present. The installed
versions and synthetic smoke inference were verified before the sealed corpus
was read.

An independent author created 40 synthetic documents per surrounding
language, 10 mixed-language documents per bucket, at least 24 gold mentions
of each type per language, and entity-free, dictionary, repeated-name and
boundary cases. A different reviewer checked the JSONL layout, Unicode
half-open offsets, labels, coverage and disjointness from both #429 splits
without seeing model predictions. The custodian sealed the 80-document file
at SHA-256 `c24c21d4f20b579ae6e6b8c857943c2226f11505197ae97d0c7f206393e6b2db`.
The evaluator checked this digest before model loading. Raw cases and
individual predictions remain local.

## Paired quality

The same document was scored in baseline, model-only and combined modes.
Entries are exact-match `TP/FP/FN`. The final columns are combined precision
and recall; both must reach 0.80 and 0.75 respectively in **every** row.

| Language/type | Baseline | Model-only | Combined | Combined precision | Combined recall |
| --- | --- | --- | --- | ---: | ---: |
| RU PERSON | 1/3/35 | 34/43/2 | 34/45/2 | 0.430 | 0.944 |
| RU ORG | 1/3/23 | 0/9/24 | 1/9/23 | 0.100 | 0.042 |
| RU LOC | 0/0/25 | 10/12/15 | 10/12/15 | 0.455 | 0.400 |
| EN PERSON | 1/3/35 | 35/33/1 | 34/32/2 | 0.515 | 0.944 |
| EN ORG | 1/3/23 | 1/15/23 | 2/17/22 | 0.105 | 0.083 |
| EN LOC | 0/0/25 | 6/0/19 | 6/0/19 | 1.000 | 0.240 |

The combined ceilings under the fixed baseline have at least 0.885 possible
precision and 0.958 possible recall in every row, so no row was structurally
unreachable. Model-only ORG recall is 0/24 RU and 1/24 EN; LOC recall is
10/25 RU and 6/25 EN. Thus most missed gold spans were model recognition
errors. Combining with the baseline loses one exact EN PERSON TP (35 → 34)
and retains baseline false positives. The combined RU PERSON TP count remains
34. Mixed-document diagnostics were also recorded; combined ORG had zero
exact TPs in either mixed-language bucket. These observations explain the
rejection without altering the frozen merge rule or thresholds.

## Resources

Three fresh processes loaded both CPU models on one logical core of the AMD
Ryzen 5 5600 (Linux Mint 22.3, Python 3.12.3). Each ran an untimed pass and
8,000 timed calls (100 passes × 80 documents). Mean process CPU and
nearest-rank warm p95 are in milliseconds per document. Peak RSS covers the
complete process, including model load.

| Run | Mean CPU (≤30) | Warm p95 (≤50) | Peak RSS KiB (≤524,288) |
| --- | ---: | ---: | ---: |
| 1 | 5.774 | 6.999 | 333,376 |
| 2 | 5.685 | 6.894 | 333,452 |
| 3 | 5.744 | 6.953 | 333,552 |

All three resource runs passed. The limits here are the explicit 30/50/512 MiB
values in this experiment's preregistration. The later 75/95/1792 MiB budget
in [the #429 baseline document](ner-baseline.md) belongs to a different adopted
experiment and was not substituted.

## Artifact terms and limits

The bundled model LICENSE files state MIT. The RU wheel attributes Nerus
(MIT). The EN wheel attributes OntoNotes 5 (commercial source licensed by
Explosion), ClearNLP conversion (citation, no code packaged), and WordNet 3.0
(notice-preserving license). The LDC catalog was temporarily unavailable at
inspection. This evaluation used the wheels locally; it makes no decision
about redistribution or source-data rights. See the [RU release](https://github.com/explosion/spacy-models/releases/tag/ru_core_news_sm-3.8.0),
[EN release](https://github.com/explosion/spacy-models/releases/tag/en_core_web_sm-3.8.0),
and [WordNet terms](https://wordnet.princeton.edu/license-and-commercial-use).

This fixed synthetic corpus is small and may not resemble production text.
Only Linux CPU was measured locally; no Windows model runtime, real PII,
external LLM, or end-to-end keyring workflow was evaluated. The candidate was
rejected, so the task introduces no model dependency or production NER change.
