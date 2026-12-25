# Personal Data Protection Act 2012: encoded sections

Sixteen sections as 49 provisions. Each folder has `statute.yh` (the encoding) and `source.txt` (the section's text). `act.toml` records where the text came from.

```console
$ yuho check library/pdpa
$ yuho ask library/pdpa/s24_protection_of_personal_data/statute.yh
$ yuho trace library/pdpa/s26d_duty_to_notify_occurrence_of_notifiable/statute.yh --section "26D(1)" --given organisation,assessed_notifiable --without notify_commission
```

The PDPA is the proof that Yuho is not tied to criminal law. Most of it is duties on organisations and powers of the regulator, with a few offences.

## What is encoded

| Part | Sections | What they are |
|---|---|---|
| 3 | 11, 12 | Duties: accountability, policies and practices |
| 4 | 13, 14, 18 | A ban on handling data without consent, with exceptions; deeming rules; a limit on purposes |
| 6 | 23, 24, 25, 26 | Duties of accuracy, protection and retention; a ban on transfers abroad; a power to exempt |
| 6A | 26C, 26D | Duties to assess and notify a data breach, with exceptions and a ban |
| 9B | 48D, 48E | Offences with defences |
| 9C | 48I, 48J | Powers of the Commission, and a cap on its financial penalty |
| 10 | 51 | Offences, with a penalty that depends on who the offender is |

A section with several subsections is one file holding one `statute` block per subsection, such as `statute 26D(2)`.

## References between provisions

| Provision | Refers to |
|---|---|
| 14(3) Consent not validly given | a breach of 14(2) |
| 26D(2) Notify affected individuals | 26D(1) applying |
| 48I(1) Directions | a breach of any encoded duty in Parts 3 to 6A |
| 48J(1) Financial penalty | the same, plus intention or negligence |
| 51(1) Unauthorised requests | not 51(1A), for the porting limb |

So a fact pattern that breaks section 24 carries through to the Commission's powers under sections 48I and 48J.

## Status

- Every provision passes `yuho check`, and the test suite fails if one stops passing. There are 134 tests in the source files.
- All sixteen sections were drafted by Claude Sonnet through `yuho draft`: eleven passed on the first request, and 21 requests were made in all.
- Claude then read each draft against its text and changed thirteen of them. What was wrong:
  - tests that stated a power or a legal result as if it were a fact (sections 14, 26, 48E). The check now refuses this;
  - a duty that quoted only the tail of its sentence, so its box read oddly (sections 12, 18, 24);
  - "Subject to subsection (3)" drafted as an exception (section 26C);
  - two different actors' duties in one provision (section 26C(3));
  - "The Commission" drafted as a condition to be asked about (sections 26, 26D, 48I, 48J);
  - ceilings on a penalty drafted as loose consequences (section 48J).
- **No provision has been reviewed by a lawyer.**

## Limits

- **Amounts and dates are stated, not worked out.** Section 26D(1)'s three calendar days and section 48J(3)'s ceilings are quoted. Yuho does not count days or compute 10% of turnover.
- **Not everything is encoded.** Section 48J(4), (4A), (5) and (5A), the matters listed in section 48J(6), Part 5 and Part 9 are left out. Sections 48I and 51 mention a Part 6B and a section 26H that the saved page does not contain. Section 48I(1) and 48J(1) can be decided from the encoded duties only; for the others, the condition is asked directly.
- **Defined terms are not expanded.** "Organisation", "personal data" and "notifiable data breach" are asked as plain facts. Section 2 and section 26B are not encoded.
- **"In the case of an individual" and "in any other case"** in section 51 are two conditions, one of which you must state.
- About 64% of the operative words of these sections are quoted by an encoding.

## The text

`source.txt` comes from the whole-Act page of Singapore Statutes Online saved on 25 December 2026, which states "Current version as at 25 Dec 2026". It may not be the law in force when you read this: check <https://sso.agc.gov.sg/Act/PDPA2012>.

- The text was taken from the saved page by `yuho import-sso`. No words were changed.
- Amendment notes and footnotes are not included.

Singapore legislation is subject to copyright of the Singapore Government. See [NOTICE](../../NOTICE).
