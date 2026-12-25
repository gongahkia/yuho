# Penal Code 1871: encoded sections

Forty-one sections, each a folder with `statute.yh` (the encoding) and `source.txt` (the section's text). `act.toml` records where the text came from.

```console
$ yuho check library/penal_code
$ yuho test library/penal_code/s300_murder/statute.yh
$ yuho ask library/penal_code/s299_culpable_homicide/statute.yh
```

The Penal Code is the proof that Yuho's criminal vocabulary works: `actus_reus`, `mens_rea`, `circumstance`, exceptions and their provisos, general exceptions, illustrations that run, and penalties.

## Status

- Every section passes `yuho check`, and the test suite fails if one stops passing. There are 151 tests in the source files.
- 88 of the 105 illustrations in these sections carry the facts they state and are run against the encoding on every check. All 88 agree with it.
- Forty were drafted by Claude Sonnet through `yuho draft`; section 415 was written by hand.
- Claude then read each draft's elements, exceptions and penalty against its text and corrected eleven: sections 85, 88, 300, 302, 304, 304A, 322, 323, 325, 351 and 420.
- **No section has been reviewed by a lawyer.** Tests were read less closely than elements.

## Illustrations

Claude agents added the facts, and Claude read what they wrote. Many facts are not in an illustration's words and are given because its conclusion requires them, so those runs confirm less than they seem to.

Running them found two encodings that passed the check and were wrong, both now corrected:

- **Section 403.** The finder's exception stopped before its proviso, so a finder who kept the property knowing the owner came out excused. It now has an `unless` block.
- **Section 99.** The right of private defence, which is the section's result, was listed as a condition. It is now an effect.

Seventeen illustrations are quoted but not run:

| Section | Illustrations | Why |
|---|---|---|
| 79, 80 | 79(f), 80(b) | Each concludes about another offence, not this section |
| 84 | (a) | Negates one limb of three and is silent on the others, so the encoding says undetermined |
| 300 | Exception 1 (c), (d), (e) | "Kills Z … this is murder" states no intention or knowledge |
| 300 | Exception 1 (f) | The accused is guilty through another's act, which needs abetment |
| 300 | Exception 4 (a), (b) | Conclude only that the exception does not apply |
| 378 | (m), (n) | Turn on a belief in consent that the section has no words for |
| 390 | (d) | Negates one way of committing robbery and is silent on the other |
| 403, 405 | 403(e), 405(d) | Reach "no offence" without negating a named element |
| 415 | (i), (j), (k) | (i) and (j) state no mental element; (k) explains what deceiving means |

## References between sections

Written by hand, since drafts rarely link sections:

| Section | Refers to |
|---|---|
| 300 Murder | 299 for culpable homicide |
| 302 Punishment for murder | 300, and which limb of it is met |
| 304 Culpable homicide not amounting to murder | 299, and not 300 |
| 304A Death by rash or negligent act | not 299 |
| 323, 325 Punishment for hurt and grievous hurt | 321, 322 |
| 379 Punishment for theft | 378 |
| 417, 420 Cheating | 415 |

## General exceptions

Sections 79, 80, 81, 82, 83, 84, 85, 87, 88, 94 and 96 are written as `general_exception`. Each is weighed for every offence here once a fact of it is stated:

```console
$ yuho trace library/penal_code/s378_theft/statute.yh --given dishonest_intention,movable_property,in_possession,no_consent,moves_property,82.child_under_ten
```

gives "excepted", with section 82 named. Section 94 excludes murder through `refers 300`, so the same duress facts leave a murder made out. Its other exclusion, offences against the State punishable with death, is quoted only: none is encoded.

Sections 97, 99 and 100 describe the right of private defence and are ordinary provisions. Section 96 refers to section 97.

## The text

`source.txt` comes from the whole-Act page of Singapore Statutes Online saved on 25 December 2026, which states "Current version as at 25 Dec 2026". It may not be the law in force when you read this: check <https://sso.agc.gov.sg/Act/PC1871>.

- The text was taken from the saved page by `yuho import-sso`. No words were changed.
- Section 90 is not encoded. An earlier export was missing words there; the present text is complete, and the section has not been drafted again.
- Amendment notes and footnotes are not included.
- About 65% of the operative words of these sections are quoted by an encoding. `yuho check` lists the rest for each file.

Singapore legislation is subject to copyright of the Singapore Government. See [NOTICE](../../NOTICE).
