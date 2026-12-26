# The Yuho language

A `.yh` file encodes provisions of a Singapore Act. A provision says: **when these conditions are met, this follows.** What follows may be a duty, a ban, a power, a legal result or a punishment.

Every quoted string must be the Act's own wording. `yuho check` looks each one up in the section's text and refuses a file that paraphrases. Your explanation goes in a `///` comment on the line above.

## Layout on disk

```
library/
  pdpa/
    act.toml                      title, source, version, date saved
    s24_protection_of_personal_data/
      statute.yh                  the encoding
      source.txt                  the section's words, as saved
```

A folder with `act.toml` is one Act. Provisions in the same Act can refer to each other. A `.yh` file outside such a folder is checked on its own against `source.txt` beside it, or the file given with `--source`.

## A provision

```
/// what this provision is for
statute 24 "Protection of personal data" {
    definitions { … }
    conditions { … }        // or: elements { … }
    effects { … }
    penalty … { … }
    illustration a { "…" }
    exception label { "…" }
    test "…" { … }
}
```

The number may name a subsection: `statute 26C(2) "Duty to assess"`. Use one block per subsection when subsections apply in different situations. One file may hold several blocks; they share the file's `source.txt`.

Every part is optional. Parts may come in any order.

A section that excuses any offence in its Act ("Nothing is an offence which is done by …") is written `general_exception 82 "…" { … }` in place of `statute`. See [General exceptions](#general-exceptions).

## Conditions

```
conditions {
    condition organisation := "An organisation";
    any_of {
        condition likely_used := "is likely to be used by the organisation to make a decision";
        condition likely_disclosed := "is likely to be disclosed by the organisation to another organisation";
    }
}
```

| Word | Meaning |
|---|---|
| `condition` | A fact that must be so |
| `actus_reus` | For an offence: conduct, or its result |
| `mens_rea` | For an offence: a state of mind |
| `circumstance` | For an offence: any other fact that must exist |
| `all_of { … }` | Every member is needed |
| `any_of { … }` | Any one member is enough |

- `elements` is another word for `conditions`. Use it for offences.
- Members written directly in the block are all needed.
- Names are `lowercase_with_underscores` and unique within a provision.
- A group may be named so another provision can refer to it: `all_of limb_c { … }`.
- A string may skip words with ` … `: `"knowingly sells … to any person"`.

## References between provisions

A condition can be decided by another provision of the same Act. Write `refers` after its string:

```
actus_reus commits_theft := "commits theft" refers 378;
```

| Form | The condition is met when |
|---|---|
| `refers 378` | Section 378 applies (for an offence: is made out) |
| `refers not 299` | Section 299 does not apply, or an exception to it does |
| `refers breach 24` | Section 24's obligation or prohibition was broken |
| `refers 300.intention_to_kill` | Section 300 applies and that element, or named group, of it is met |
| `refers breach 24 or breach 25` | Any one of them |

- A fact stated directly for the condition wins over the reference.
- A section that is not encoded yet is reported as `REF_NOT_ENCODED` (information, not an error). The condition is then asked as a plain fact.
- The check refuses a reference to a name the other provision lacks, to a provision with no duty to breach, or back to itself.

## Effects

```
effects {
    obligation notify_commission := "must notify the Commission as soon as is practicable";
    prohibition transfers_abroad := "must not transfer any personal data to a country or territory outside Singapore";
    permission delegate := "may delegate to another individual the responsibility";
    consequence deemed_satisfied := "is deemed to have satisfied that subsection";
}
```

| Word | Meaning | In a test |
|---|---|---|
| `obligation` | Must be done | `given` when done, `without` when not |
| `prohibition` | Must not be done | `given` when the forbidden thing was done |
| `permission` | Is allowed | Not a fact: leave it out |
| `consequence` | A legal result the section declares | Not a fact: leave it out |

Name an obligation or prohibition after the act itself, because a test states whether that act was done.

## Penalty

Only for a section that itself states a punishment. Each figure must appear in the section.

```
penalty any_of when rash_act {
    imprisonment up to 5 years;
    fine;
}
```

| Form | Meaning |
|---|---|
| `penalty { … }` or `all_of` | Every punishment listed is imposed |
| `any_of` | Any of them, or several together ("or with both") |
| `one_of` | Exactly one |
| `optional fine;` | The court may add it ("shall also be liable to fine") |
| `when limb` | This block applies only where that element is met |
| `imprisonment up to 3 years;` | A maximum |
| `imprisonment at least 2 years up to 10 years;` | A minimum and a maximum |
| `imprisonment for life;` `death;` `caning;` `fine;` | No figure |
| `fine up to $5,000;` `caning at least 6 strokes;` | With a figure |
| `other "the section's words";` | Anything else, quoted |

Groups nest: `one_of { death; all_of { imprisonment for life; optional caning; } }`.

Yuho states the penalty. It does not calculate a sentence.

## Definitions and exceptions

```
definitions {
    movable_property := "The words “movable property” are intended to include corporeal property of every description";
}
exception private_function {
    "does not apply to a stallholder who sells cooked food only at a private function"
}
```

An exception may instead have conditions of its own, all of which are needed:

```
exception minor_with_guardian {
    condition minor := "a person below 18 years of age";
    condition guardian_consents := "with the consent of the guardian" refers 90;
}
```

A proviso goes in an `unless` block inside its exception. Where every condition in it is so, the exception is lost:

```
exception finder_in_good_faith {
    condition finds_property := "finds property not in the possession of any other person";
    condition takes_to_protect_or_restore := "takes such property for the purpose of protecting it for, or of restoring it to the owner";
    unless {
        condition appropriates_to_own_use := "appropriates it to his own use";
        any_of {
            condition owner_discoverable := "when he knows or has the means of discovering the owner";
            condition before_reasonable_steps := "before he has used reasonable means to discover and give notice to the owner …";
        }
    }
}
```

An exception that is raised while its proviso is unknown leaves the outcome `undetermined`.

## Illustrations

An illustration quotes an example the section gives. Add the facts it states and what it concludes, and the check runs it against the encoding:

```
illustration a {
    "A threatens to publish a defamatory libel concerning Z, unless Z gives him money. He thus induces Z to give him money. A has committed extortion."
    given puts_in_fear, induces_delivery, property_or_security_delivered;
    assume intention, dishonesty;
    expect made_out;
}
```

- `given` and `without` hold only what the illustration's own words say. Negate only what its words negate.
- `assume` holds what its words leave unsaid and its conclusion needs. Write `not` before one that is not so: `assume intention, not consent;`.
- An assumed fact counts exactly as a stated one. The line only keeps the two apart, so a reader can see how much of the example the Act actually wrote.
- `expect` is written as in a [test](#tests). Where the illustration concludes about another section, name it: `expect 378 not_made_out;`. Where it concludes about one part, name the part: `expect not theft_limb;`.
- An illustration the encoding decides differently is an error, `ILLUSTRATION_FAILED`. It usually means the encoding is wrong. Do not pick facts to make it pass.
- An illustration with no facts is still checked as a quotation.

`yuho check` reports three counts: illustrations run, those run on stated facts alone (no `assume`), and those run against the provision's whole outcome.

An illustration is the Act's own test of the section. A test you write is yours.

## General exceptions

Some sections excuse any offence in the Act. The Penal Code's sections 76 to 106 are the model:

```
general_exception 82 "Act of a child below 10 years of age" {
    conditions {
        condition child_under_ten := "a child below 10 years of age";
    }
    effects {
        consequence no_offence := "Nothing is an offence which is done";
    }
    test "a nine-year-old" {
        given child_under_ten;
        expect applies;
    }
}
```

- It has `conditions`, never `elements`, and its outcomes are `applies` and `does_not_apply`.
- It is weighed for every offence of the same Act. An offence is excused once a fact of a general exception is stated and that exception applies: `given moves_property, …, 82.child_under_ten` gives `excepted`.
- One that nobody raises does not block the offence. The answer lists it under "General exceptions not considered".
- Raise one by stating a fact of it, or by name: `yuho trace … --raise 82` or `raise_general_exceptions` over MCP. Once raised it is asked about, and until it is decided the offence is `undetermined`.
- Inside a general exception, a reference to an offence asks what is charged. Duress says "except murder": it is lost when the offence being decided is murder or is built on murder, not because murder's facts happen to be stated.
- The ladder gives an offence one box for the Act's general exceptions. It names their sections; their words are in their own sections.
- Where it excludes an offence ("Except murder"), write that as its own exception with `refers`:

```
general_exception 94 "Act to which a person is compelled by threats" {
    …
    exception murder {
        condition is_murder := "Except murder" refers 300;
    }
}
```

- General exceptions are weighed on the provision being decided, not on one reached through `refers`. Duress does not excuse the culpable homicide inside a murder charge.
- A defence that belongs to one section is an `exception` in that section.

## Tests

```
test "data likely to be disclosed and no effort made" {
    given organisation, data_collected, likely_disclosed;
    without make_reasonable_effort;
    expect breached;
}
```

- `given` lists what is so and `without` what is not. Anything left out is **unknown**.
- Write `378.moves_property` for something in another section.
- A test runs every time the file is checked. A wrong expectation is an error.

| `expect` | Meaning |
|---|---|
| `applies` or `made_out` | The conditions are met and no exception was raised |
| `does_not_apply` or `not_made_out` | A needed condition is not met |
| `excepted` | An exception named under `given` applies |
| `undetermined` | Something that matters is unknown |
| `complied` | The provision applies and every duty in it was kept |
| `breached` | The provision applies and a duty in it was broken |

A test can also expect something narrower or further away than its own outcome:

| `expect` | Meaning |
|---|---|
| `expect 378 not_made_out;` | Section 378's outcome on these facts |
| `expect sale;` | The condition, named group or exception `sale` is so |
| `expect not sale;` | It is not so. Unknown satisfies neither form |
| `expect not 378.in_possession;` | The same, for a part of section 378 |

A part that is itself named like an outcome needs its section: `expect not 300.applies;`.

## How a provision is decided

1. Each condition is yes, no or unknown. `all_of` is no if any member is no; `any_of` is yes if any member is yes; otherwise unknown wins.
2. A condition with `refers` takes the other provision's result, unless a fact is stated for it directly.
3. If a needed condition is no, the outcome is `does_not_apply`.
4. If an exception applies, the outcome is `excepted`. An exception with a proviso applies only if the proviso does not. For an offence, a general exception of the Act that a stated fact raises counts too.
5. If the conditions are met: `applies`, or `complied` or `breached` once it is known whether each duty was kept.
6. An exception nobody has raised does not block `applies`. The answer lists it as not known. An exception is raised when a fact of it is stated. One that is raised and cannot yet be decided makes the outcome `undetermined`.
7. When the provision applies, its penalty follows. A block with `when` follows only if that element is met.
8. Provisions that refer to this one are then decided too. This is how a breach reaches the offence that punishes it, and an offence reaches the section that states its punishment.

The [specification](specification.md) states these rules exactly, with the laws they obey and the tests that hold the compiler to them.

For an offence, `applies` is reported as "made out" with liability "liable". Liability here means the elements are met on the facts stated, with no exception raised. It is not a finding of guilt.

`yuho ask` asks only for facts that can still change the answer. Once one member of an `any_of` is yes, the others are not asked. Once a needed condition is no, nothing else is asked.

## Findings

| Code | Severity | Meaning |
|---|---|---|
| `SYNTAX` | error | The file does not parse. The message says what was expected |
| `NO_SOURCE` | error | No statute text to check against |
| `NOT_IN_STATUTE` | error | A quoted string is not the section's wording |
| `JOINED_OTHERWISE` | error | `all_of` over members the section joins with "or", or the reverse |
| `DUPLICATE_NAME` | error | Two things in one provision share a name |
| `PENALTY_NOT_IN_SECTION` | error | A penalty on a section that states no punishment |
| `PENALTY_FIGURE` | error | A figure the section does not mention |
| `PENALTY_WHEN` | error | `when` names no element |
| `REF_NAME`, `REF_BREACH`, `REF_SELF`, `REF_CYCLE` | error | A reference that cannot be followed |
| `REF_NOT_ENCODED` | info | The section referred to is not encoded yet |
| `TEST_NAME` | error | A test or illustration names a fact, a part or a section that is not there, or states a permission or consequence as a fact |
| `TEST_FAILED` | error | A test's expected outcome is not what the facts give |
| `ILLUSTRATION_FAILED` | error | The section's own illustration reaches one outcome and the encoding another |
| `ILLUSTRATION_NOT_RUN` | info | Illustrations that are quoted but carry no facts |
| `NOT_ENCODED` | warning | Operative words of the section that nothing quotes |

**What the check cannot catch.** It proves the quotations, the figures, the references and the tests. It does not prove the structure. A proviso written as a separate exception, or a condition put in the wrong group, quotes the Act perfectly and still passes. Running the section's illustrations catches some of these: in the Penal Code they exposed a finder's exception encoded without its proviso. Most sections have no illustrations, so a person must still read every encoding against its section.

## Commands

| Command | What it does |
|---|---|
| `yuho check FILE.yh` | Check one file and run its tests |
| `yuho check ACT_FOLDER` | Check every provision of an Act |
| `yuho test FILE.yh` | Run the tests and print each trace |
| `yuho trace FILE.yh --given a,b --without c` | Decide one fact pattern: trace, outcome, penalty |
| `yuho ask FILE.yh` | Answer questions about the facts, then get the answer |
| `yuho ladder FILE.yh --output out.mmd` | Write the ladder diagram, its source map and a file the workbench opens |
| `yuho transpile FILE.yh --to english` | Write the provision in plain English, with the Act's words in quotation marks |
| `yuho transpile FILE.yh --to json` | Write the provision as data, each quotation with its place in the statute |
| `yuho transpile FILE.yh --to mermaid` | Write the ladder diagram as Mermaid text |
| `yuho transpile FILE.yh --to yh` | Write the file back out in the standard layout |
| `yuho draft source.txt --section N --title T --output FILE.yh --proposer claude` | Have a model draft a section. This sends the text to the model |
| `yuho lsp` | Language server on stdio |
| `yuho mcp --library library` | MCP server on stdio |

`trace`, `ask`, `ladder` and `transpile` take `--section` to pick one provision of a file that holds several. `trace`, `ask` and `ladder` take `--raise 82,94` to raise general exceptions by section. `trace` and `ask` take `--json`. `transpile` prints unless given `--output`.

## This site

The site is built from this guide, the specification and the library:

```
uv run python tools/build_site.py out/site
python3 -m http.server --directory out/site 8788
```

- **Docs** are this guide, one page a section, with the specification and the grammar.
- **Playground** holds a `.yh` file and the section's words. As you type it shows the check, the tests and illustrations, plain English, the ladder, JSON, Mermaid text and the standard layout.
- **Examples** are the encoded sections in `library/`.

The compiler runs in the page, as Python on WebAssembly ([Pyodide](https://pyodide.org)). The build fetches one pinned Pyodide release, checks each file against a known SHA-256 and serves it from the site itself, so the page loads nothing from another origin and sends what you type nowhere.

## Editor

The language server gives diagnostics as you type, the statute's words on hover, completion of names and section numbers, an outline, and go-to-definition from `refers 300` to the file that encodes section 300.

## For AI agents

The MCP server exposes five tools.

| Tool | Returns |
|---|---|
| `list_acts` | The encoded Acts and where their text came from |
| `list_sections` | An Act's provisions: kind, whether each passes its check, tests and illustrations run |
| `get_section` | Conditions, effects, penalties, exceptions, illustrations and tests with the quoted words, plus the provision in plain English |
| `decide_section` | The outcome, liability, penalty, what follows, `next_question`, and the general exceptions not yet raised |
| `check` | Findings for a drafted `.yh` file against a section's text |

An agent calls `decide_section`, asks the user `next_question` in the statute's words, adds the answer to `given` or `without`, and calls again until `settled` is true.

## Beside L4

Yuho takes its shape from [L4](https://legalese.com/l4), the rules-as-code language from Legalese and the Centre for Computational Law. The L4 column is from L4's reference pages and the `l4-ide` README as read on 25 December 2026. Neither tool was run against the other.

| | L4 | Yuho |
|---|---|---|
| Built for | Contracts and legislation in general | Singapore statutes, criminal law first |
| Rules that define | `DECLARE`, `GIVEN`, `DECIDE`, `MEANS` | `conditions` or `elements`, `definitions` |
| Rules that bind | `PARTY … MUST / MAY / SHANT`, with `WITHIN` deadlines and `HENCE` / `LEST` | `obligation`, `prohibition`, `permission`, `consequence`. No party, deadline or what-happens-next |
| Criminal vocabulary | None found in its reference | `actus_reus`, `mens_rea`, `circumstance`, `penalty`, `general_exception` |
| Tie to the source text | `@ref` cites a source. Nothing checks the wording against it | Every string must be the section's wording, or the file is refused |
| Tests in the source | `#EVAL`, `#ASSERT`, `#CHECK`, `#TRACE` | `test`, and the section's own `illustration` blocks |
| Unknown facts | No null. A `MAYBE` type, and `REFUSE` to decline a case | Yes, no or unknown throughout, and the outcome can be undetermined |
| Types, arithmetic, dates | Numbers with exact arithmetic, dates and times | None. A figure in a penalty is checked against the section, not computed |
| Proof | `l4 prove` checks assertions for every input with an SMT solver | None. Only the fact patterns written as tests and illustrations are run |
| Diagrams | Ladder diagrams and evaluation traces | Ladder diagrams where each box opens the statute's words, and traces |
| Asking for facts | An interview view in its editor | `yuho ask`, and `next_question` for agents |
| For AI agents | MCP server and a REST decision service | MCP server |
| Editor | Language server and a VS Code extension | Language server |
| Drafting with a model | Yes. Type-checked, tested with `#EVAL`, then reviewed by a person | Yes. Checked against the Act's words, tested, then reviewed by a person |

L4 is the larger language: it computes, models time and can prove a property for all inputs. Yuho's own ground is narrower: it will not accept a rule that does not quote the Act, it speaks criminal law, and it runs the Act's own illustrations.

## Adding an Act

1. Save the whole Act from Singapore Statutes Online and index it: `yuho import-sso act.html --output act.zip`.
2. Make a folder with `act.toml` giving `title`, `source`, `url`, `version` and `saved_on`.
3. For each section, make a folder with `source.txt` holding that section's text from the archive.
4. Draft `statute.yh` by hand or with `yuho draft --act FOLDER`, then read it against the section.
5. Run `yuho check FOLDER`.

The text is Singapore Government copyright and its reproduction carries conditions: see [the legislation notice](./legislation-notice.md).
