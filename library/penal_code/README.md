# Penal Code 1871: encoded sections

The whole Code: 523 sections, each a folder with `statute.yh` (the encoding) and `source.txt` (the section's text). `act.toml` records where the text came from.

```console
$ yuho check library/penal_code
$ yuho test library/penal_code/s300_murder/statute.yh
$ yuho ask library/penal_code/s299_culpable_homicide/statute.yh
```

The Penal Code is the proof that Yuho's criminal vocabulary works: `actus_reus`, `mens_rea`, `circumstance`, exceptions and their provisos, general exceptions, illustrations that run, and penalties.

## Status

- Every section passes `yuho check`, and the test suite fails if one stops passing. There are 617 provisions and 2,250 tests in the source files.
- 269 of the Code's 283 illustrations are run against the encoding on every check, and all 269 agree with it. 134 run on the facts the illustration states alone; the others also need a fact it leaves unsaid, written on an `assume` line.
- **Two tiers.** The 41 sections named under "The audit" below were drafted by Claude Sonnet through `yuho draft` (section 415 by hand), read against their text, corrected and audited. The other 482 were drafted by twenty Claude agents in batches and have only passed the check and their own tests. Nobody has read them against their sections.
- The split between stated and assumed facts was made by Claude agents, who were not equally strict. Read an `assume` line as a prompt to check the illustration, not as settled.
- **No section has been reviewed by a lawyer.**

## Known in the unread drafts

The agents who drafted the 482 sections reported these, and none is fixed:

- **Uneven style.** "Fine or caning" is `optional one_of` in most sections and `any_of` in section 420. Some agents link a fault word such as "intentionally" to its definition in sections 26A to 26H and some do not. Definition sections use `conditions` in some files and `elements` in others.
- **`refers` where `cites` fits.** Sections 411, 413 and 414 use `refers 410` for what a person believes about the property. A belief does not need the other section made out.
- **New constructs barely used.** `cites`, `refers part`, `from` and a penalty's `refers` were added after most drafts were written. Only sections 97, 334, 334A and 335 use them so far.
- **A stale illustration.** Section 118's illustration speaks of a punishment section 395 no longer carries.

## Other people

Fifteen sections turn on what someone else did, and say so with `roles`:

| Section | Role | Decided on that person's facts |
|---|---|---|
| 34 Common intention | `doer`, one of the several persons | "a criminal act is done": any offence |
| 105(2) The 6 ways of entry | `wrongdoer` | criminal force (350) and assault (351) |
| 109 Abetment where the act is committed | `principal`, the person abetted | "the act abetted is committed": any offence |
| 134 Abetment of assault by a serviceman | `serviceman` | "if such assault be committed": section 351 |
| 149 Offence by a member of an unlawful assembly | `member` | "an offence is committed by any member": any offence |
| 150 Hiring persons to join an unlawful assembly | `person_hired` | the penalty only: the punishment of that person's offence |
| 155, 156 Riot for a person's benefit | `rioter` | "a riot is committed": section 146 |
| 164 Public servant abetting sections 162 and 163 | `offender` | sections 162 and 163 |
| 212 Harbouring an offender | `offender` | "an offence has been committed": any offence |
| 215 Taking a gift to help recover property | `offender` | "by any offence punishable under this Code": any offence |
| 335A(3) Unlawful act | `actor`, a person other than A | "constitutes an offence": any offence |
| 394 Hurt in committing robbery | `robber`, the companion who causes the hurt | section 321 |
| 396 Gang-robbery with murder | `killer`, the one who commits murder | section 300 |
| 410 Stolen property | `offender`, whoever committed the tainting offence | sections 378, 383, 390, 403, 405, 415 |

- **Wrong before.** Sections 105(2), 155, 156, 164, 394, 396 and 410 used to decide the other person's act on the accused's own facts: whether the landowner rioted, whether the public servant took the bribe, whether the lookout caused the hurt.
- Section 109's tests show the point of section 108: a child of 8 who takes the watch is excepted, and the abettor is still liable. Section 335A(3) says the same in words: an act that would be an offence but for the actor's age or unsoundness of mind is still unlawful.
- The penalties of sections 109 and 150 are `refers offence of …`: with the other person named, the answer gives the punishment of each offence made out against that person, such as section 379's for a theft.
- Each section keeps tests that state the condition directly, with nobody named.
- **"Act" is wider than "offence".** Sections 34 and 109 say "act": it may be done without being an offence of the doer, as by an agent with no guilty mind, or by several whose acts only together make the offence. Their conditions use `includes`, not `refers`: an offence made out against the person named shows the condition, and nothing about that person rules it out. Where it is not shown, state the condition itself. The other thirteen sections say "offence", "riot", "assault" or "murder", and use `refers`.
- **Left as plain facts, on purpose.**
  - Sections 110 to 114 speak of the "act" done by the person abetted, with an intention or effect that differs from the abettor's. That act need not be an offence of that person, so no section decides it.
  - Sections 115 and 116 need the offence *not* to be committed in consequence. "No offence at all" cannot be shown from one person's facts.
  - Sections 132 and 138 turn on mutiny and insubordination, which this Code does not define.
  - Sections 201 to 203, 213, 214 and 216A turn on what the accused knows or believes, or is paid for, not on whether an offence was committed. Section 216 turns on a conviction, charge or order.
  - Sections 118 to 120 take "if the offence is committed" as a factor that grades the penalty, and a factor cannot refer.
  - Sections 304C and 460 are another person's act taken as a plain fact. In 304C the person may be the accused.
- The Code's references were read through for this list; its plain conditions were searched by their words, not read one by one.

## Illustrations

Claude agents added the facts, and Claude read what they wrote. Many facts are not in an illustration's words and are given because its conclusion requires them, so those runs confirm less than they seem to.

Running them found two encodings that passed the check and were wrong, both now corrected:

- **Section 403.** The finder's exception stopped before its proviso, so a finder who kept the property knowing the owner came out excused. It now has an `unless` block. Its illustrations are labelled by the Explanation they belong to, as the Act has them.
- **Section 99.** The right of private defence, which is the section's result, was listed as a condition. It is now an effect.

Fourteen illustrations are quoted but not run, because the language cannot yet state what they conclude:

| Section | Illustrations |
|---|---|
| 144, 148, 158, 407 | The section's one illustration |
| 300 | Exception 1 (f): guilt through another's act |
| 377BN(3), 377C(3) | Each illustration |
| 415 | (k): explains what deceiving means |
| 427 | (a), (b) |
| 499 | Sixth Exception (a), (b), (c) |

## The audit

Three Claude agents compared the first 41 sections with Singapore sources found by web search: Court of Appeal and High Court judgments, the Penal Code Review Committee's report and the 2020 Revised Edition. They did not fetch Singapore Statutes Online. Fixes they had tried on a copy are applied. The encodings that passed every check and gave a wrong answer:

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

- Section 107 defines abetment and is still written as an offence, like sections 299, 378 and 415.
- Sections 319 to 322 are definitions written as offences.
- Whether "fine or caning" in sections 304 and 325 allows both.
- Whether an assault needs the victim to apprehend force in fact.
- The date "below 10" in sections 82 and 83 took effect.

The agents read many judgments through a summarising tool. Check a paragraph reference before relying on it.

## References between sections

There are 530 references across the Code and every one names an encoded provision. These were written by hand for the first 41 sections:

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

Sections 76 to 85, 87 to 89 and 92 to 96 are written as `general_exception`. Each is weighed for every offence here once a fact of it is stated:

```console
$ yuho trace library/penal_code/s378_theft/statute.yh --given dishonest_intention,movable_property,in_possession,no_consent,moves_property,82.child_under_ten
```

gives "excepted", with section 82 named. Section 94 excludes murder through `refers 300`. Inside a general exception that asks what is charged: the same duress facts leave a charge under section 300 or 302 made out, and still excuse a theft even if murder's facts are also stated. Its other exclusion, offences against the State punishable with death, is quoted only: none is encoded.

Sections 97, 99 and 100 describe the right of private defence and are ordinary provisions. Section 96 refers to section 97.

## The text

`source.txt` comes from the whole-Act page of Singapore Statutes Online saved on 25 December 2026, which states "Current version as at 25 Dec 2026". It may not be the law in force when you read this: check <https://sso.agc.gov.sg/Act/PC1871>.

- The text was taken from the saved page by `yuho import-sso`. No words were changed.
- Amendment notes and footnotes are not included.
- About 85% of the operative words of the Code are quoted by an encoding. `yuho check` lists the rest for each file.

Singapore legislation is subject to copyright of the Singapore Government. See [NOTICE](../../NOTICE).

## What drafting the Code showed about the language

- **It needed seven additions, none tied to a section.** References joined by `and`; a reference to a named part alone (`refers part`); a link that decides nothing (`cites`); words quoted from another section (`from`); a punishment that is another section's (`refers` in a penalty); other people (`roles`, `refers … of role`), for liability that turns on what someone else did; and a one-way reference (`includes`), for words wider than the section they point at. Fifteen sections name another person, among them 34, 109, 149, 394, 396 and 410. Each was added because several unrelated sections needed it, and each is in the grammar, the specification and the random-Act tests.
- **What it could not say** is listed under [what the specification does not cover](../../prototype/docs/specification.md#7-what-this-does-not-cover).
