# The Yuho language: specification

This document says exactly what a `.yh` file is and how it is decided. [language.md](language.md) teaches the language; this is the reference it is held to.

Each part names the test that holds the code to it. Where something is not formal, it says so.

This is **version 1** of the language. `yuho --version` gives the version a compiler reads, the JSON output carries it as `language`, and an Act may ask for one with `language = "1"` in its `act.toml`: a compiler that reads another version refuses the Act and says so.

## 1. Text

A file is UTF-8 text, read as tokens:

| Token | Form |
|---|---|
| `STRING` | Words in `"quotation marks"`, on one line. `\"` and `\\` stand for `"` and `\`; a backslash before anything else is an error |
| `SECTION` | Digits, then capital letters, then bracketed parts: `300`, `304A`, `26C(3)(a)` |
| `NUMBER` | A `SECTION` that is digits only |
| `MONEY` | A currency sign and a whole amount, with commas only between groups of three digits: `$5000`, `$5,000`. No cents |
| `WORD` | Letters, digits and `_`, not starting with a digit |
| marks | `{` `}` `;` `,` `.` `:` `:=` |

- Spaces, line breaks, `//` comments and `/* comments */` separate tokens and mean nothing. So does a byte-order mark.
- A number is not run into a word: `3 years`, not `3years`. A section's letter is a capital, so `300a` is an error and `300A` is a section.
- A line starting `///` is a **note** on what follows it: a provision, definition, role, factor, element, group, effect, penalty, punishment, exception, illustration or test. A note above a block is its first entry's. Anywhere else a note is an error, so the formatter never loses one.
- Each mistake in a file that cannot be read is one `SYNTAX` error. An error that only follows from an earlier mistake in the same provision (a block closed early, a brace never closed, anything after an unclosed quotation) is left out, and nothing else is checked until the file can be read.
- A `NAME` is a `WORD` that is not one of the language's own words. The list is at the end of [yuho.ebnf](yuho.ebnf).

## 2. Grammar

The grammar is [yuho.ebnf](yuho.ebnf), in EBNF over the tokens above. Two rules are outside it. A group's name sits on the same line as its `all_of` or `any_of`. And `offence` is a word of the language only straight after `refers`, `or`, `and` or their `not`; anywhere else it is a name.

Held by `tests/test_grammar.py`:

- Every file in the library is a sentence of the grammar.
- Sentences drawn at random from the grammar parse without a problem.
- On sentences damaged by one token (dropped, swapped, added or changed), the grammar and the parser give the same verdict.
- Reading a file, writing its tree back out (`yuho transpile --to yh`) and reading that again gives the same tree. So the tree holds everything a file means, apart from `//` comments and layout.

## 3. A well-formed provision

A file that parses is then checked. Each rule is a finding; an error means the file is not relied on.

The rules are in two layers. The **language's rules** always apply and need no Act text:

| Rule | Finding |
|---|---|
| A provision's number is used once in a file, and once in an Act | `DUPLICATE_SECTION` |
| A name is used once in a provision, whether it names a condition, a group, an exception, a duty, a factor or a role | `DUPLICATE_NAME` |
| A general exception has no `actus_reus` or `mens_rea` element, no factor and no penalty | `GENERAL_EXCEPTION_SHAPE` |
| A punishment's least is no more than its most, and neither is nothing | `PENALTY_RANGE` |
| A penalty's `when` names conditions, named groups or factors of the provision; `penalty otherwise` stands beside a penalty with a `when` | `PENALTY_WHEN` |
| A reference names an encoded provision and a part of it, not itself, with no cycle. Only `refers part` may name the provision itself, and then not a part the condition is inside | `REF_NOT_ENCODED`, `REF_NAME`, `REF_SELF`, `REF_CYCLE` |
| A citation names an encoded provision and a part of it | `REF_NOT_ENCODED`, `REF_NAME` |
| A penalty's `refers` names another provision that has a penalty | `REF_NOT_ENCODED`, `REF_PENALTY` |
| A reference never names a factor, and names a duty only with `breach` | `REF_NAME` |
| `breach` refers to a provision that imposes a duty, and with a name to a duty of it | `REF_BREACH` |
| A reference `of` a role, in a condition or a penalty, names a role the provision declares in `roles`. Such a reference may name the provision itself, and is not counted as a cycle (4.8 says what a loop gives) | `REF_ROLE` |
| A test or illustration names facts and parts that exist, and none both so and not so of one person | `TEST_NAME` |
| A test or illustration fills roles that exist, each with one person, and says nothing of a person who fills none | `TEST_NAME` |
| A test or illustration states no condition against what its own reference gives on the other facts stated (4.2 rule 1 lets a stated fact win, so such a test no longer follows the Act) | `TEST_CONTRADICTS` |
| A test or illustration gives what it expects | `TEST_FAILED`, `ILLUSTRATION_FAILED` |

The **wording rules** compare the file with the section's text. They are errors only where the Act is strict (`strict = true` in its `act.toml`, or `--strict`); otherwise they are warnings, and a file with no text beside it is not compared at all.

| Rule | Finding |
|---|---|
| Every quoted string is found in the section's text | `NOT_IN_STATUTE`, `NO_SOURCE` |
| `all_of` and `any_of` agree with the word the Act puts between the members | `JOINED_OTHERWISE` |
| A penalty's figures are in the section, which states a punishment | `PENALTY_FIGURE`, `PENALTY_NOT_IN_SECTION` |

A figure is found as digits or as the same number in words, from zero to ninety-nine.

**Finding a quotation.** A quotation is split at each `…` into parts. Each part must occur in the section's text as whole words, in order, each after the one before. Case, the kind of quotation mark or dash, and the amount of white space are ignored; nothing else is. The check reports the bytes where each part was found. A provision numbered with a subsection, such as 26C(2), is searched from its own “(2)” first and from the top of the section only if that fails.

A quotation written `"words" from 255` is searched for in section 255's text instead. No bytes are reported for it, and it adds nothing to the count of words quoted.

Held by `test_law_8` in `tests/test_semantics.py`: for every quotation accepted in the library, the bytes reported hold those words.

Not formal: `JOINED_OTHERWISE` and the count of words left unquoted (`NOT_ENCODED`) read English, and are heuristics.

## 4. How a provision is decided

### 4.1 Facts and truth

- A **fact** is a name of a provision, said to be so or not so of one person.
- A **case** is the facts of the person the question is asked of, who has no name, and of any number of named people, with who fills which role (4.8). A provision is decided for one person, on that person's facts.
- Truth has three values: **so**, **not so** and **unknown**. A fact nobody stated is unknown, never not so.
- `not`, `all_of` and `any_of` are Kleene's three-valued not, and, or:

| | Result |
|---|---|
| `all_of` | not so if any member is not so; otherwise unknown if any is unknown; otherwise so |
| `any_of` | so if any member is so; otherwise unknown if any is unknown; otherwise not so |
| `not` | swaps so and not so; unknown stays unknown |

### 4.2 The value of a condition

1. If a fact is stated for it, that fact.
2. Otherwise, if it `refers` to at least one encoded provision, and every reference `of` a role can be followed (4.8): joined by `or`, so if any one reference is so (`any_of` over them); joined by `and`, so if every one is (`all_of`). A reference to a provision that is not encoded is unknown.
3. Otherwise unknown.

A condition may say `includes` where rule 2 says `refers`. The references are joined and valued in the same way, and then: if the value is so, the condition is so; if it is not so or unknown, the condition is unknown. `includes` can show a condition and never rule it out, for words wider than the provisions named: "the act abetted is committed" is so where an offence is made out against the person abetted, and may be so where none is. An unknown condition with `includes` is asked as a fact of its own. Rule 1 still comes first: a fact stated for the condition wins, even "not so" against what its references show.

`cites` and `from` take no part: a condition with only a citation is a plain fact.

### 4.3 The value of a reference

Decide the provision referred to for the same person, without the Act's general exceptions. Then:

| Reference | So | Not so | Unknown |
|---|---|---|---|
| `refers 300` | 300 applies, is breached or is complied with | 300 does not apply, or is excepted | 300 is undetermined |
| `refers 300.part` | as above, and the part is so (`all_of` of the two) | | |
| `refers part 300.part` | the part is so, whatever the outcome of 300 | the part is not so | the part is unknown |
| `refers breach 24` | 24 is breached | 24 does not apply, is excepted or is complied with | 24 applies or is undetermined |
| `refers breach 24.duty` | 24 has effect and that duty was broken | 24 does not apply or is excepted, or that duty was kept | 24 is undetermined, or whether that duty was kept is unknown |
| `refers not …` | the `not` of the value above | | |

`refers part` may name a part of the provision it stands in. The part is then decided on the same facts by 4.2, as if it stood alone.

A part has its value whatever becomes of the provision: a condition of a proviso is valued even where its exception is never reached.

One case differs. Inside a general exception, a reference to a whole offence (`refers not 300`, "except murder") asks about the charge: it is so when the offence charged is that offence, or is built on it through a `refers` that has neither `not` nor `breach`. An `includes` builds nothing: the condition may be so without that offence.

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

A provision is an **offence** when it is not a general exception and has an `actus_reus` or `mens_rea` element, or a penalty. Nothing in a file declares it; section 7 says why that is a limit.

A general exception is weighed when a fact of its section is stated, or it is raised by name (`--raise`). Each one weighed is decided as a provision, with the charge known to it (4.3). What it comes to for one charge is not carried to another, or to a provision that refers to it outside any charge. Then:

| When | Outcome |
|---|---|
| One that was weighed applies | `excepted` |
| Otherwise, one that was weighed is undetermined | `undetermined` |
| Otherwise | the outcome from 4.5 |

### 4.7 Penalties

A penalty is reported only when the provision has effect. One with `when a, not b` is reported unless it is ruled out: unless `a` is not so, or `b` is so. While either is unknown the penalty is reported as possible. `when a or b, c` holds where `c` holds and either of `a` and `b` does. `penalty otherwise` is the `not` of "some penalty with a `when` holds": it is ruled out once one of them is so, and possible while one is unknown.

A punishment written `refers 193` is reported as the punishment section 193 provides. Nothing is computed from it. One written `refers offence of role` is the punishment of another person's offence, and 4.8 says what it takes.

A **factor** is a fact named in `factors`. It takes part in nothing in 4.2 to 4.6: it is read only by a penalty's `when`. A factor is asked about only once the provision has effect.

Held by `tests/test_semantics.py`: `tests/reference.py` writes 4.2 to 4.6 out as plainly as possible, and the evaluator must give the same outcome, the same value for every named part and the same penalties, on random facts over every encoded Act and forty Acts made at random.

### 4.8 Other people

A provision's `roles` name the people and things it speaks of besides the person it applies to: the person abetted, the taker of the property. A case may say who fills a role: *for person P, the principal of section 107 is A*. One person fills a role.

A reference written `refers R of role`, in a provision being decided for P:

1. Let Q be whoever fills that role of this provision for P.
2. Its value is the value of `refers R` by 4.3, with the provision referred to decided **for Q**: on Q's facts and with Q's roles.
3. `refers offence of role` is `any_of`, over every offence of the Act, of "it has effect for Q". An offence that is undetermined for Q counts as unknown.

A reference **cannot be followed**, and the condition is then unknown by 4.2, when:

- nobody fills the role for P; or
- deciding it comes back to an outcome that is still being decided: the same provision for the same person. Inside `refers offence of role`, an offence that comes back this way counts as unknown and the others are still decided.

Three things follow, and are deliberate:

- **A defence is the person's own.** General exceptions are weighed on the facts of the person decided (4.6), and a reference decides without them (4.3). So a child who takes property is excepted, and the person who set the child to it still has "the act abetted is committed".
- **Questions are about one person.** Deciding for P never asks a fact of anyone else. While a condition with a reference `of` a role is unknown, the question is the condition itself, as a fact of P; stating it settles it by 4.2 rule 1.
- **With nobody named, nothing changes.** A provision with roles, decided on one person's facts, treats each such condition as a plain fact.

**A penalty taken from another person's offence.** A punishment written `refers offence of role`, in a penalty that is reported for P (4.7):

1. Let Q fill that role of this provision for P. With nobody in the role, nothing is taken, and the punishment is reported in words only.
2. Every offence of the Act that has effect for Q, decided as in 4.3 and so without the general exceptions, lends each of its penalties that 4.7 reports for Q. An offence that comes back to an outcome still being decided lends nothing.
3. A penalty so lent may itself hold `refers offence of role`; what that takes is taken too.
4. A penalty taken is certain when the penalty here and the penalty lent both are, and possible while either is.

Nothing is taken unless the provision has effect for P. An offence excused only by a general exception still lends its penalty, as it still makes the condition so.

Held by `test_the_evaluator_decides_for_each_person_exactly_as_the_specification_says` in `tests/test_semantics.py`: on random Acts with roles, with three people and roles filled at random (so that loops occur), the evaluator and the reference evaluator in `tests/reference.py` give the same outcome, values, penalties and penalties taken for each person.

## 5. Tests and illustrations

A test or illustration states facts and what they give.

| Line | Meaning |
|---|---|
| `given a, 4.b;` | These facts are so. `4.b` is a fact of section 4 |
| `without c;` | These facts are not so |
| `given A: a, 4.b;` `without A: c;` | The same, of the person named A. Facts with no name are of the person the test is about |
| `given A as principal;` | A fills that role of this provision, for the person the test is about. `as 107.principal` is a role of section 107, and `as principal of B` is the role for B |
| `assume d, not e;` | Illustrations only. Facts the illustration's words leave unsaid and its conclusion needs: `d` so, `e` not so |
| `scenario "…";` | Tests only, first in the block. The facts told as a story. It decides nothing |
| `expect OUTCOME;` | The provision's outcome on these facts (4.5, 4.6) |
| `expect 378 OUTCOME;` | Section 378's outcome on the same facts, as the charge |
| `expect name;` `expect not name;` | A named part of the provision is so, or not so. Unknown satisfies neither |
| `expect 378.name;` `expect not 378.name;` | The same, for a part of section 378 |
| `expect A: 378 excepted;` `expect A: name;` | Any of the above, decided for A. With no section it is this provision's outcome for A |

- A **part** is a condition, a named group or an exception. A duty is not one: whether it was kept is a fact.
- An assumed fact counts exactly as a stated one. `assume` changes what is reported, never what is decided.
- `yuho check` counts illustrations run, those run on stated facts alone (no `assume`), and those run against the provision's whole outcome.

## 6. Laws

Each holds for every provision of every encoded Act and of forty Acts made at random, on facts drawn at random. The numbers match the tests in `tests/test_semantics.py`.

| # | Law |
|---|---|
| 1 | **Total.** Any facts give exactly one outcome, the same each time. No penalty is reported unless the provision has effect. A fact already stated is never asked for |
| 2 | **Complete.** With every fact stated, no outcome is `undetermined` |
| 3 | **Stable.** More facts of conditions that have no reference only add to an outcome, unless they raise or decide a defence: `undetermined` may become anything, `applies` may become `breached` or `complied`, `excepted` may become `does_not_apply`, and nothing else changes. Once decided, whether the provision has effect never flips |
| 4 | **A raised defence blocks.** While an exception is raised and undecided, the provision has no effect. Where an exception's value is so, the outcome is `excepted` or `does_not_apply` |
| 5 | **The interview ends.** Answering each question asked, in any way, reaches an outcome that is not `undetermined`, and no question is asked twice |
| 6 | **General exceptions excuse only offences.** Only a provision that is an offence is excepted by one |
| 7 | **Assumed is stated.** Moving every fact of an illustration between `given` and `assume` changes no result |
| 8 | **Quotations are where reported.** (Section 3) |
| 9 | **A factor only grades.** Stating a factor either way changes no outcome and no value of any part. It changes only which penalties are reported: so reports a penalty `when` it and rules out one `when not` it |
| 10 | **A citation decides nothing.** Taking every `cites` and every `from` out of an Act changes no outcome, no value of any part, no question and no penalty |
| 11 | **People are separate.** Facts about a person no role leads to change nothing. What people are called changes nothing. Deciding for one person asks only that person's facts. With no role filled, nobody else's facts are read, and the interview of law 5 still ends |
| 12 | **`includes` only shows.** A condition with `includes` is never not so unless a fact says so. On facts where each such condition is stated or its references are so, writing `refers` for every `includes` changes no outcome, no value of any part and no question |

Laws 1 to 10 and 12 are held on one person's facts, where a condition with a reference `of` a role is a plain fact. Law 11 and the comparison in 4.8 hold what happens with several people.

Law 3 is the reason an exception must be raised to count. If an unraised exception blocked, no outcome could be reached without first denying every defence in the Act.

Law 3 is about facts that have no reference behind them. A fact stated for a condition that `refers` or `includes` wins over what the reference gives (4.2 rule 1), so stating one can change any outcome. A test that states one against its own reference is refused (`TEST_CONTRADICTS`); the command line and the interview accept it.

## 7. What this does not cover

- Whether an encoding is the right reading of the Act. The laws are about the language, not the law.
- Amounts, dates and periods: the language decides so, not so and unknown, and does no arithmetic.
- Several people in one role. "Any member of the assembly" is one named person in a case, not all of them at once.
- A share of another punishment: "one-fourth part of the longest term provided for that offence". A penalty can take another person's punishment whole (4.8), not a part of it.
- Which of a person's offences is the one abetted. `refers offence of role` takes the penalty of every offence made out against that person on the facts stated.
- A state of mind "in respect of" one circumstance and not another. A condition is so or not so of a person; it has no object.
- That no offence at all was committed by someone. `refers offence of role` is not so only when every offence of the Act is not so for that person, which facts rarely show. State the condition itself instead.
- What is stated and what is derived are not kept apart. A condition with a reference can also be stated outright, and the statement wins. Only a test is checked for stating one against its reference.
- Whether a provision is an offence is worked out from its parts (4.6), not declared. A definition written with `actus_reus` counts as an offence, and an offence written with `condition` alone and no penalty does not.
- One provision giving way to another: "except in the case provided for by section 334", "subject to", "despite". An exception belongs to one provision and is decided on its own conditions.
- The kinds of defence. A justification, an excuse and an exemption are all an exception, and each is personal to the one who raises it.
- Order between punishments. Where two penalty blocks both fit, both are reported.
- A test's expectation of a punishment. `expect` names one outcome or one part.
- Presumptions and the burden of proof. "Presumed until the contrary is proved" and "if he proves" are stated as ordinary facts.
- Time and order between facts ("at the time of the act").
- Meanings taken from another Act.
- The plain-English and diagram outputs, which are tested by example, not by law.
