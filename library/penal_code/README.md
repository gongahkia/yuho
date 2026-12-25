# Penal Code 1871: encoded sections

Forty-one sections, each a folder with `statute.yh` (the encoding) and `source.txt` (the section's text). `act.toml` records where the text came from.

```console
$ yuho check library/penal_code
$ yuho test library/penal_code/s300_murder/statute.yh
$ yuho ask library/penal_code/s299_culpable_homicide/statute.yh
```

The Penal Code is the proof that Yuho's criminal vocabulary works: `actus_reus`, `mens_rea`, `circumstance`, exceptions, illustrations and penalties.

## Status

- Every section passes `yuho check`, and the test suite fails if one stops passing. There are 148 tests in the source files.
- Forty were drafted by Claude Sonnet through `yuho draft`; section 415 was written by hand.
- Claude then read each draft's elements, exceptions and penalty against its text and corrected eleven: sections 85, 88, 300, 302, 304, 304A, 322, 323, 325, 351 and 420.
- **No section has been reviewed by a lawyer.** Tests and illustrations were read less closely than elements.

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

The general exceptions (sections 76 to 106) are encoded as provisions of their own. They are not yet linked to each offence.

## The text

`source.txt` comes from the whole-Act page of Singapore Statutes Online saved on 25 December 2026, which states "Current version as at 25 Dec 2026". It may not be the law in force when you read this: check <https://sso.agc.gov.sg/Act/PC1871>.

- The text was taken from the saved page by `yuho import-sso`. No words were changed.
- Section 90 is not encoded. An earlier export was missing words there; the present text is complete, and the section has not been drafted again.
- Amendment notes and footnotes are not included.
- About 65% of the operative words of these sections are quoted by an encoding. `yuho check` lists the rest for each file.

Singapore legislation is subject to copyright of the Singapore Government. See [NOTICE](../../NOTICE).
