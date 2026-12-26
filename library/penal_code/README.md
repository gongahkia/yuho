# Penal Code 1871: encoded sections

Forty-one sections, each a folder with `statute.yh` (the encoding) and `source.txt` (the section's text). `act.toml` records where the text came from.

```console
$ yuho check library/penal_code
$ yuho test library/penal_code/s300_murder/statute.yh
$ yuho ask library/penal_code/s299_culpable_homicide/statute.yh
```

The Penal Code is the proof that Yuho's criminal vocabulary works: `actus_reus`, `mens_rea`, `circumstance`, exceptions and their provisos, general exceptions, illustrations that run, and penalties.

## Status

- Every section passes `yuho check`, and the test suite fails if one stops passing. There are 157 tests in the source files.
- 103 of the 105 illustrations in these sections are run against the encoding on every check, and all 103 agree with it. 57 run on the facts the illustration states alone; the other 46 also need a fact it leaves unsaid, written on an `assume` line. Two conclude about another section and are checked against that section. The two not run are section 300 Exception 1 (f), which has two accused, and section 415 (k), which explains a term.
- The split between stated and assumed facts was made by three Claude agents, who were not equally strict. Read an `assume` line as a prompt to check the illustration, not as settled.
- Forty were drafted by Claude Sonnet through `yuho draft`; section 415 was written by hand.
- Claude then read each draft's elements, exceptions and penalty against its text and corrected eleven: sections 85, 88, 300, 302, 304, 304A, 322, 323, 325, 351 and 420.
- Three Claude agents then audited the sections against Singapore case law and reports found by web search. See "The audit" below.
- **No section has been reviewed by a lawyer.** Tests were read less closely than elements.

## Illustrations

Claude agents added the facts, and Claude read what they wrote. Many facts are not in an illustration's words and are given because its conclusion requires them, so those runs confirm less than they seem to.

Running them found two encodings that passed the check and were wrong, both now corrected:

- **Section 403.** The finder's exception stopped before its proviso, so a finder who kept the property knowing the owner came out excused. It now has an `unless` block. Its illustrations are labelled by the Explanation they belong to, as the Act has them.
- **Section 99.** The right of private defence, which is the section's result, was listed as a condition. It is now an effect.

Eleven illustrations are quoted but not run:

| Section | Illustrations | Why |
|---|---|---|
| 79, 80 | 79(f), 80(b) | Each concludes about another offence, not this section |
| 84 | (a) | Negates one limb of three and is silent on the others, so the encoding says undetermined |
| 300 | Exception 1 (f) | The accused is guilty through another's act, which needs abetment |
| 378 | (m), (n) | Turn on a belief in consent that the section has no words for |
| 390 | (d) | Negates one way of committing robbery and is silent on the other |
| 403 | Explanation 2 (a) | Reaches "no offence" without negating a named element |
| 415 | (i), (j), (k) | (i) and (j) state no mental element; (k) explains what deceiving means |

## The audit

Three Claude agents compared these sections with Singapore sources found by web search: Court of Appeal and High Court judgments, the Penal Code Review Committee's report and the 2020 Revised Edition. They did not fetch Singapore Statutes Online. Fixes they had tried on a copy are applied. The encodings that passed every check and gave a wrong answer:

| Section | What was wrong |
|---|---|
| 81 Necessity | Excused a deliberate killing. It now needs "without any intention to cause harm", words taken from illustration (c) |
| 87, 88 Consent | Excused any offence. Each now needs the offence to be one "by reason of any harm" to the person consenting |
| 94 Duress | Its proviso, that the person did not put himself in that position, was missing |
| 96, 97 Private defence | Section 96 applied whenever a right existed, whether or not the act stayed within it |
| 300 Murder | The provisos to Exceptions 1 and 4 did nothing, and Exception 7 stopped before its three limbs |
| 320 Grievous hurt | Paragraph (h) had lost "during the space of 20 days" |
| 321, 322, 340 | No reference to the section each builds on, so each was made out with that section negated |
| 351 Assault | Asked for a third fact, that the gesture would in fact cause apprehension |
| 383 Extortion | "Whether such harm is to be caused legally or illegally" was a required fact |
| 390 Robbery | Made out with no theft and no extortion |
| 405 Criminal breach of trust | "Dishonestly" was fused into the conduct, so illustration (d) could not be stated |
| 420 Cheating | Remote cheating was made out with no deception. It is now two provisions, 420(1) and 420(2) |

Section 34 is now a rule of liability with a consequence, not an offence, and needs participation. Notes carry what the courts add to a section's words where the section has no words to quote, such as section 403's rule that abandoned property cannot be misappropriated.

Left for a lawyer, because the agents found no authority or the point is open:

- Section 107 defines abetment and is still written as an offence, like sections 299, 378 and 415. Sections 108 to 116, which make it punishable, are not encoded.
- Sections 319 to 322 are definitions written as offences.
- Whether "fine or caning" in sections 304 and 325 allows both.
- Whether an assault needs the victim to apprehend force in fact.
- The date "below 10" in sections 82 and 83 took effect.
- Sections 90, 91, 92, 98 and 106A limit the general exceptions and are not encoded. Notes say so where they bite.

The agents read many judgments through a summarising tool. Check a paragraph reference before relying on it.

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
| 417, 420(1), 420(2) Cheating | 415 |
| 321, 322 Causing hurt and grievous hurt | 319, 320, 321 |
| 340 Wrongful confinement | 339 |
| 390 Robbery | 378, 383 |
| 85 Intoxication | 84 |
| 96 Private defence | 97 |

## General exceptions

Sections 79, 80, 81, 82, 83, 84, 85, 87, 88, 94 and 96 are written as `general_exception`. Each is weighed for every offence here once a fact of it is stated:

```console
$ yuho trace library/penal_code/s378_theft/statute.yh --given dishonest_intention,movable_property,in_possession,no_consent,moves_property,82.child_under_ten
```

gives "excepted", with section 82 named. Section 94 excludes murder through `refers 300`. Inside a general exception that asks what is charged: the same duress facts leave a charge under section 300 or 302 made out, and still excuse a theft even if murder's facts are also stated. Its other exclusion, offences against the State punishable with death, is quoted only: none is encoded.

Sections 97, 99 and 100 describe the right of private defence and are ordinary provisions. Section 96 refers to section 97.

## The text

`source.txt` comes from the whole-Act page of Singapore Statutes Online saved on 25 December 2026, which states "Current version as at 25 Dec 2026". It may not be the law in force when you read this: check <https://sso.agc.gov.sg/Act/PC1871>.

- The text was taken from the saved page by `yuho import-sso`. No words were changed.
- Section 90 is not encoded. An earlier export was missing words there; the present text is complete, and the section has not been drafted again.
- Amendment notes and footnotes are not included.
- About 65% of the operative words of these sections are quoted by an encoding. `yuho check` lists the rest for each file.

Singapore legislation is subject to copyright of the Singapore Government. See [NOTICE](../../NOTICE).
