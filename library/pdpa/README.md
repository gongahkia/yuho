# Personal Data Protection Act 2012: encoded sections

Eighteen sections as 60 provisions. Each folder has `statute.yh` (the encoding) and `source.txt` (the section's text). `act.toml` records where the text came from.

```console
$ yuho check library/pdpa
$ yuho ask library/pdpa/s24_protection_of_personal_data/statute.yh
$ yuho trace library/pdpa/s26d_duty_to_notify_occurrence_of_notifiable/statute.yh --section "26D(1)" --given organisation,assessed_notifiable --without notify_commission
```

The PDPA is the proof that Yuho is not tied to criminal law. Most of it is duties on organisations and powers of the regulator, with a few offences.

## What is encoded

| Part | Sections | What they are |
|---|---|---|
| 1 | 4 | Who the data protection Parts place no obligation on |
| 3 | 11, 12 | Duties: accountability, policies and practices |
| 4 | 13, 14, 18 | A ban on handling data without consent, with exceptions; deeming rules; a limit on purposes |
| 6 | 23, 24, 25, 26 | Duties of accuracy, protection and retention; a ban on transfers abroad; a power to exempt |
| 6A | 26C, 26D | Duties to assess and notify a data breach, with exceptions and a ban |
| 9B | 48C, 48D, 48E | Who the Part does not reach and what its terms mean; offences with defences |
| 9C | 48I, 48J | Powers of the Commission, and the caps on its financial penalties |
| 10 | 51 | Offences, with a penalty that depends on who the offender is |

A section with several subsections is one file holding one `statute` block per subsection, such as `statute 26D(2)`.

## References between provisions

| Provision | Refers to |
|---|---|
| Every duty in Parts 3 to 6A | 4(1) and 4(2), as an exception |
| 13 Consent required | 14(1) for consent given, and 14(3) to take it away |
| 14(3) Consent not validly given | a breach of 14(2) |
| 26C(2) Duty to assess | 26C(3)(a), as an exception for a data intermediary |
| 26D(2) exceptions | 26D(6), so the two cannot disagree |
| 48D(1), 48E(1) Offences | 48C(2), as an exception |
| 26D(2) Notify affected individuals | 26D(1) applying |
| 48I(1) Directions | a breach of any encoded duty in Parts 3 to 6A |
| 48J(1) Financial penalty | the same, plus intention or negligence |
| 51(1) Unauthorised requests | not 51(1A), for the porting limb |

So a fact pattern that breaks section 24 carries through to the Commission's powers under sections 48I and 48J.

## Status

- Every provision passes `yuho check`, and the test suite fails if one stops passing. There are 157 tests in the source files.
- Sixteen sections were drafted by Claude Sonnet through `yuho draft`: eleven passed on the first request, and 21 requests were made in all. Sections 4 and 48C were written during the audit below.
- Claude then read each draft against its text and changed thirteen of them. What was wrong:
  - tests that stated a power or a legal result as if it were a fact (sections 14, 26, 48E). The check now refuses this;
  - a duty that quoted only the tail of its sentence, so its box read oddly (sections 12, 18, 24);
  - "Subject to subsection (3)" drafted as an exception (section 26C);
  - two different actors' duties in one provision (section 26C(3));
  - "The Commission" drafted as a condition to be asked about (sections 26, 26D, 48I, 48J);
  - ceilings on a penalty drafted as loose consequences (section 48J).
- Two Claude agents then audited the provisions against the Commission's advisory guidelines, its enforcement guide, the 2020 Amendment Bill and its Explanatory Statement, found by web search. Fixes they had tried on a copy are applied. What was wrong:
  - duties bound an employee, a public agency, or a data intermediary under a written contract, whom section 4 excludes;
  - consent got by deception still excused collection (section 13);
  - "if applicable" sat inside a duty's quotation, so paragraph (b) of section 18 was breached where section 20 does not apply. Section 18 is now two provisions;
  - the same instruction not to notify gave "breached" under 26D(2) and "complied" under 26D(6);
  - section 11(1) was a duty that could be breached alone. The guidelines call it a standard for the other duties, so it is now a consequence. The section does say "must": this one needs a lawyer;
  - both ceilings in section 48J(3) could apply at once, and "in the case of an individual" in section 51 was an element of the offence. Each punishment is now its own provision;
  - the "publicly available" defence in sections 48D and 48E was one fact, not two.
- **No provision has been reviewed by a lawyer.**

## Limits

- **Amounts and dates are stated, not worked out.** Section 26D(1)'s three calendar days and section 48J(3)'s ceilings are quoted. Yuho does not count days or compute 10% of turnover.
- **Not everything is encoded.** Section 48J(5), the matters listed in section 48J(6), sections 48K, 52 and 53, Part 5 and Part 9 are left out, as are the regulations. Sections 48I and 51 mention a Part 6B and a section 26H that the saved page does not contain. Section 48I(1) and 48J(1) can be decided from the encoded duties only; a breach of a duty that is not encoded is asked as its own fact.
- **Defined terms are not expanded.** "Organisation", "personal data" and "notifiable data breach" are asked as plain facts. Section 2 and section 26B are not encoded.
- About 61% of the operative words of these sections are quoted by an encoding.

## The text

`source.txt` comes from the whole-Act page of Singapore Statutes Online saved on 25 December 2026, which states "Current version as at 25 Dec 2026". It may not be the law in force when you read this: check <https://sso.agc.gov.sg/Act/PDPA2012>.

- The text was taken from the saved page by `yuho import-sso`. No words were changed.
- Amendment notes and footnotes are not included.

Singapore legislation is subject to copyright of the Singapore Government. See [NOTICE](../../NOTICE).
