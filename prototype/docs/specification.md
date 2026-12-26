# The Yuho language: specification

This document says exactly what a `.yh` file is and how it is decided. [language.md](language.md) teaches the language; this is the reference it is held to.

Each part names the test that holds the code to it. Where something is not formal, it says so.

## 1. Text

A file is UTF-8 text, read as tokens:

| Token | Form |
|---|---|
| `STRING` | Words in `"quotation marks"`, on one line. `\"` and `\\` stand for `"` and `\` |
| `SECTION` | Digits, then capital letters, then bracketed parts: `300`, `304A`, `26C(3)(a)` |
| `NUMBER` | A `SECTION` that is digits only |
| `MONEY` | `$` and digits, with commas allowed: `$5,000` |
| `WORD` | Letters, digits and `_`, not starting with a digit |
| marks | `{` `}` `;` `,` `.` `:=` |

- Spaces, line breaks, `//` comments and `/* comments */` separate tokens and mean nothing.
- A line starting `///` is a **note** on whatever follows it.
- A `NAME` is a `WORD` that is not one of the language's own words. The list is at the end of [yuho.ebnf](yuho.ebnf).

## 2. Grammar

The grammar is [yuho.ebnf](yuho.ebnf), in EBNF over the tokens above. One rule is outside it: a group's name sits on the same line as its `all_of` or `any_of`.

Held by `tests/test_grammar.py`:

- Every file in the library is a sentence of the grammar.
- Sentences drawn at random from the grammar parse without a problem.
- On sentences damaged by one token (dropped, swapped, added or changed), the grammar and the parser give the same verdict.
- Reading a file, writing its tree back out (`yuho transpile --to yh`) and reading that again gives the same tree. So the tree holds everything a file means, apart from `//` comments and layout.

## 3. A well-formed provision

A file that parses is then checked. Each rule is a finding; an error means the file is not relied on.

| Rule | Finding |
|---|---|
| Every quoted string is found in the section's text | `NOT_IN_STATUTE`, `NO_SOURCE` |
| A name is used once in a provision | `DUPLICATE_NAME` |
| `all_of` and `any_of` agree with the word the Act puts between the members | `JOINED_OTHERWISE` |
| A penalty's figures are in the section, and its `when` names a condition | `PENALTY_FIGURE`, `PENALTY_NOT_IN_SECTION`, `PENALTY_WHEN` |
| A reference names an encoded provision and a part of it, not itself, with no cycle | `REF_NOT_ENCODED`, `REF_NAME`, `REF_SELF`, `REF_CYCLE` |
| `breach` refers to a provision that imposes a duty | `REF_BREACH` |
| A test or illustration names facts and parts that exist, and none both so and not so | `TEST_NAME` |
| A test or illustration gives what it expects | `TEST_FAILED`, `ILLUSTRATION_FAILED` |

**Finding a quotation.** A quotation is split at each `…` into parts. Each part must occur in the section's text, in order, each after the one before. Case, the kind of quotation mark or dash, and the amount of white space are ignored; nothing else is. The check reports the bytes where each part was found.

Held by `test_law_8` in `tests/test_semantics.py`: for every quotation accepted in the library, the bytes reported hold those words.

Not formal: `JOINED_OTHERWISE` and the count of words left unquoted (`NOT_ENCODED`) read English, and are heuristics.

## 4. How a provision is decided

### 4.1 Facts and truth

- A **fact** is a name of a provision, said to be so or not so.
- Truth has three values: **so**, **not so** and **unknown**. A fact nobody stated is unknown, never not so.
- `not`, `all_of` and `any_of` are Kleene's three-valued not, and, or:

| | Result |
|---|---|
| `all_of` | not so if any member is not so; otherwise unknown if any is unknown; otherwise so |
| `any_of` | so if any member is so; otherwise unknown if any is unknown; otherwise not so |
| `not` | swaps so and not so; unknown stays unknown |

### 4.2 The value of a condition

1. If a fact is stated for it, that fact.
2. Otherwise, if it `refers` to provisions that are all encoded: so if any one reference is so (`any_of` over them).
3. Otherwise unknown.

### 4.3 The value of a reference

Decide the provision referred to on the same facts, without the Act's general exceptions. Then:

| Reference | So | Not so | Unknown |
|---|---|---|---|
| `refers 300` | 300 applies, is breached or is complied with | 300 does not apply, or is excepted | 300 is undetermined |
| `refers 300.part` | as above, and the part is so (`all_of` of the two) | | |
| `refers breach 24` | 24 is breached | 24 does not apply, is excepted or is complied with | 24 applies or is undetermined |
| `refers not …` | the `not` of the value above | | |

One case differs. Inside a general exception, a reference to a whole offence (`refers not 300`, "except murder") asks about the charge: it is so when the offence charged is that offence, or is built on it through a reference that has neither `not` nor `breach`.

### 4.4 Exceptions

For each exception of the provision:

1. Its **own value** is the fact stated for its label; otherwise `all_of` its conditions; otherwise (a quoted exception) unknown.
2. With a proviso (`unless`), and unless its own value is not so: its value is `all_of(own value, not all_of(the proviso's conditions))`. Otherwise its value is its own value.
3. It is **raised** when its own value is so, or a fact is stated for its label or any of its conditions.

### 4.5 The outcome

Let *met* be `all_of` the provision's conditions. The first rule that fits gives the outcome:

| # | When | Outcome |
|---|---|---|
| 1 | *met* is not so | `does_not_apply` |
| 2 | An exception's value is so | `excepted` |
| 3 | *met* is unknown, or an exception is raised and its value is unknown | `undetermined` |
| 4 | A duty of the provision was broken | `breached` |
| 5 | It has duties and every one was kept | `complied` |
| 6 | Otherwise | `applies` |

- A **duty** is an `obligation` or a `prohibition`. An obligation is kept when its fact is so, a prohibition when its fact is not so.
- An exception nobody raised does not block the outcome. This is deliberate: a defence is for the accused to raise.
- `made_out` and `not_made_out` are other names for `applies` and `does_not_apply`.
- A provision **has effect** when its outcome is `applies`, `breached` or `complied`.

### 4.6 General exceptions

They are weighed only for the provision being decided (the **charge**), only when it is an offence, and only when rules 1 and 2 did not fit.

A general exception is weighed when a fact of its section is stated, or it is raised by name (`--raise`). Each one weighed is decided as a provision, with the charge known to it (4.3). Then:

| When | Outcome |
|---|---|
| One that was weighed applies | `excepted` |
| Otherwise, one that was weighed is undetermined | `undetermined` |
| Otherwise | the outcome from 4.5 |

### 4.7 Penalties

A penalty is reported only when the provision has effect. One with `when name` is reported unless that condition is not so.

Held by `tests/test_semantics.py`: `tests/reference.py` writes 4.2 to 4.6 out as plainly as possible, and the evaluator must give the same outcome, and the same value for every named part, on random facts over both encoded Acts and forty Acts made at random.

## 5. Tests and illustrations

A test or illustration states facts and what they give.

| Line | Meaning |
|---|---|
| `given a, 4.b;` | These facts are so. `4.b` is a fact of section 4 |
| `without c;` | These facts are not so |
| `assume d, not e;` | Illustrations only. Facts the illustration's words leave unsaid and its conclusion needs: `d` so, `e` not so |
| `expect OUTCOME;` | The provision's outcome on these facts (4.5, 4.6) |
| `expect 378 OUTCOME;` | Section 378's outcome on the same facts, as the charge |
| `expect name;` `expect not name;` | A named part of the provision is so, or not so. Unknown satisfies neither |
| `expect 378.name;` `expect not 378.name;` | The same, for a part of section 378 |

- A **part** is a condition, a named group or an exception. A duty is not one: whether it was kept is a fact.
- An assumed fact counts exactly as a stated one. `assume` changes what is reported, never what is decided.
- `yuho check` counts illustrations run, those run on stated facts alone (no `assume`), and those run against the provision's whole outcome.

## 6. Laws

Each holds for every provision of both encoded Acts and of forty Acts made at random, on facts drawn at random. The numbers match the tests in `tests/test_semantics.py`.

| # | Law |
|---|---|
| 1 | **Total.** Any facts give exactly one outcome, the same each time. No penalty is reported unless the provision has effect. A fact already stated is never asked for |
| 2 | **Complete.** With every fact stated, no outcome is `undetermined` |
| 3 | **Stable.** More facts only add to an outcome, unless they raise or decide a defence: `undetermined` may become anything, `applies` may become `breached` or `complied`, `excepted` may become `does_not_apply`, and nothing else changes. Once decided, whether the provision has effect never flips |
| 4 | **A raised defence blocks.** While an exception is raised and undecided, the provision has no effect. Where an exception's value is so, the outcome is `excepted` or `does_not_apply` |
| 5 | **The interview ends.** Answering each question asked, in any way, reaches an outcome that is not `undetermined`, and no question is asked twice |
| 6 | **General exceptions excuse only offences.** Only a provision that is an offence is excepted by one |
| 7 | **Assumed is stated.** Moving every fact of an illustration between `given` and `assume` changes no result |
| 8 | **Quotations are where reported.** (Section 3) |

Law 3 is the reason an exception must be raised to count. If an unraised exception blocked, no outcome could be reached without first denying every defence in the Act.

## 7. What this does not cover

- Whether an encoding is the right reading of the Act. The laws are about the language, not the law.
- Amounts, dates and periods: the language decides so, not so and unknown, and does no arithmetic.
- More than one accused in one set of facts.
- The plain-English and diagram outputs, which are tested by example, not by law.
