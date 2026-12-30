# The Yuho language

A `.yh` file encodes provisions of a statute. A provision says: **when these conditions are met, this follows.** What follows may be a duty, a ban, a power, a legal result or a punishment.

The language is built for criminal statutes: an offence is its elements, its exceptions, its punishment and the examples the Act gives. Three Acts are encoded with it, to show what it can say and where it falls short: Singapore's Penal Code and Personal Data Protection Act, and the Theft Act 1968 of England and Wales.

## Two layers of checking

`yuho check` always applies the language's own rules: the file parses, names are unique, references can be followed, and every test and illustration in it comes out as written. These decide whether a file is correct Yuho.

Where the section's words are beside the file, each string is also looked up in them:

| The file has | A string that is not the Act's wording is |
|---|---|
| No Act text | Not compared. `NO_SOURCE` is reported as information |
| Act text | A warning. The string is read as your own wording |
| Act text, and the Act is strict | An error. The file is refused |

An Act is strict when its `act.toml` says `strict = true`, or when you pass `--strict`. Every Act in `library/` is strict: each string in it is the Act's own wording, and your explanation goes in a `///` comment on the line above.

## Layout on disk

```
library/
  pdpa/
    act.toml                      title, source, version, date saved, strict = true
    s24_protection_of_personal_data/
      statute.yh                  the encoding
      source.txt                  the section's words, as saved
```

`act.toml` holds the Act's settings. A mistake in it is an error, not a silent default.

| Setting | Value |
|---|---|
| `title` | The Act's name |
| `strict` | `true` or `false`: whether every string must be the Act's own wording |
| `language` | The version of the language the files are written in, such as `"1"`. Optional |
| `source`, `url`, `version`, `saved_on` | Where the text was read, which version it is, and the day it was saved, as `"2026-12-25"` |
| `jurisdiction`, `licence` | Where the Act is law, and the licence its text is reused under |

Any other name is kept as the Act's own information, unless it is a misspelling of one of these.

A folder with `act.toml` is one Act. Provisions in the same Act can refer to each other. A `.yh` file outside such a folder is checked on its own against `source.txt` beside it, or the file given with `--source`.

## A provision

```
/// what this provision is for
statute 24 "Protection of personal data" {
    definitions { … }
    roles { … }             // other people the section speaks of
    conditions { … }        // or: elements { … }
    effects { … }
    factors { … }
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
| `refers part 466.description` | That part of section 466 is so, whether or not section 466 applies |
| `refers not part 22.immovable` | That part is not so. The part may belong to this very provision |
| `refers breach 24 or breach 25` | Any one of them |
| `refers not 221 and not 222` | Every one of them. A list is joined by `or` or by `and`, never both |

- A fact stated directly for the condition wins over the reference.
- A section that is not encoded yet is reported as `REF_NOT_ENCODED` (information, not an error). The condition is then asked as a plain fact.
- The check refuses a reference to a name the other provision lacks, to a provision with no duty to breach, or back to itself.

**Whole section or part alone.** `refers 300.name` needs section 300 to apply as well. Use `refers part` where the Act points at a description and not at the offence: "a document of the description mentioned in section 466" does not need forgery under section 466 to be made out. Within one provision it lets a condition reuse a group: "except immovable property" is `refers not part 22.immovable`. A condition cannot be decided by a part it sits inside.

### Words wider than the section named

`refers` is two-way: where section 378 is not made out, a condition that `refers 378` is not so. Sometimes the Act's words cover that section and more. Section 109 punishes the abettor "if the act abetted is committed", and section 108 says the person abetted need not have any guilty mind: the act may be committed though no offence is made out against that person. Write `includes` for such a condition:

```
circumstance act_committed := "if the act abetted is committed" includes offence of principal;
```

| What the reference gives | `refers` | `includes` |
|---|---|---|
| So | the condition is so | the condition is so |
| Not so | the condition is not so | the condition is open, and is asked as a fact of its own |
| Unknown | the condition is unknown | the same |

`includes` takes everything `refers` takes (`not`, `part`, `breach`, `or`, `and`, `of` a role). A fact stated for the condition still wins. Use `refers` where the Act's word is the section's own ("commits theft", "a riot is committed"), and `includes` where it is wider ("act", "wrongful act", "harm").

### Citing a section that decides nothing

Often a section names another only to say what its words mean, and the other section's outcome must not decide the condition:

- an offence that is intended, attempted or believed in, not committed: "in order to commit extortion", "knowing it to be stolen property", "if he by that act caused death he would be guilty of murder"
- a defined word inside a state of mind: "with the intention of causing wrongful gain"
- another person's offence: "knowing that an offence under section 121 has been committed"

Write `cites` for these. The fact is still stated by whoever gives the facts; the citation is a checked link for the reader, the editor and an AI agent.

```
mens_rea to_extort := "in order to commit extortion" cites 383;
mens_rea wrongful_gain := "with the intention of causing wrongful gain" cites 23(1).gain, 24;
```

A factor may cite too. `refers` and `cites` can stand on one condition, `refers` first.

### Words from another section

A string is normally the section's own words. Where the Act puts the words elsewhere (a definition that governs a group of sections, a proviso another section imports, an illustration shared by two sections), say so:

```
definitions {
    stamp := "a reference to a Government stamp or stamp includes" from 255;
}
```

The string is then compared with section 255's saved text. `from` works on a definition, role, condition, effect, factor, exception or illustration, and changes nothing that is decided.

## Other people

A provision is decided for one person: the one it would apply to. Many sections also speak of someone else. The abettor is liable because of what the person abetted did; the receiver, because of what the taker did. Declare those people in `roles`, each by the section's words, and say `of` which one a reference is decided:

```
statute 30 "Abetment" {
    roles {
        /// the person abetted
        principal := "any person";
    }

    elements {
        actus_reus instigates := "instigates any person";
        circumstance committed := "the act abetted is committed" refers offence of principal;
    }
}
```

| Form | The condition is met when |
|---|---|
| `refers 378 of principal` | Section 378 applies to whoever is the principal, on that person's own facts |
| `refers offence of principal` | Any offence of the Act is made out against that person |
| `refers part 378.dishonest_intention of taker` | That part of section 378 is so of the taker |
| `refers not 378 of taker` | Section 378 does not apply to the taker |

Every form of reference takes `of`. A test says who fills the role and states that person's facts under their name:

```
test "the abettor answers for the theft" {
    given A as principal;
    given instigates;
    given A: 378.moves_property, 378.dishonest_intention;
    expect made_out;
}

test "a child's defence is the child's own" {
    given A as principal;
    given instigates;
    given A: 378.moves_property, 378.dishonest_intention, 82.child_under_ten;
    expect A: 378 excepted;
}
```

- Facts with no name are about the person the test is about. `given A: …` and `without A: …` are about A.
- `given A as principal;` fills a role of this provision. `given A as 107.principal;` fills a role of section 107, and `given C as principal of A;` says who the principal is for A.
- `expect A: …` decides for A. One test has one `expect`, so the two tests above differ only in that line: the child is excepted, and on the same facts the abettor is still liable.
- One person fills a role. A role may be a thing as well as a person, where the Act's condition is about what was done with it.

**The other person's punishment.** Where the Act punishes this person as the other is punished, write it in the penalty:

```
penalty {
    refers offence of principal;
}
```

With the principal named, the answer lists the penalty of each offence made out against that person, as the Code states it: "Section 379, made out against the principal: imprisonment for up to 3 years, or a fine, or both". An offence the principal is excused from by a general exception still counts, so the abettor of a child is punished as for the theft. With nobody named, the answer gives the punishment in words only. A share of that punishment ("one-fourth part of the longest term") stays `other "…";`.

**When nobody is named.** The condition is then asked as a plain fact, exactly like a condition with no reference: "Is this so: the act abetted is committed?" So a provision with roles still works in `yuho ask` and for an agent that knows only one person's facts. The same happens where following the roles comes back round to the question being decided (A abetted B, who abetted A).

**Saying that someone committed no offence.** `refers offence of principal` is not so only when every offence of the Act is not so for that person. Facts rarely show that. State the condition itself: `without committed;`.

**`refers`, `of` or `cites`?**

| The section's words | Write |
|---|---|
| "commits theft": this person's own act | `refers 378` |
| "the act abetted is committed": another person's act decides this person's liability | `refers offence of principal` |
| "knowing it to be stolen": a belief about an offence, whoever committed it | `cites 410` |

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
| `when limb` | This block applies only where that element, named group or factor is so |
| `when not dwelling` | Only where it is not so |
| `when on_indictment, not dwelling` | Only where every one of these holds |
| `when in_lift or victim_below_14` | Where either holds. `or` binds tighter than the comma |
| `penalty otherwise { … }` | "In any other case": where no penalty with a `when` follows |
| `imprisonment up to 3 years;` | A maximum |
| `imprisonment at least 2 years up to 10 years;` | A minimum and a maximum |
| `imprisonment for life;` `death;` `caning;` `fine;` | No figure |
| `fine up to $5,000;` `caning at least 6 strokes;` | With a figure. A sum keeps its currency sign: `£5,000` |
| `other "the section's words";` | Anything else, quoted |
| `refers 193;` | The punishment section 193 provides ("punished in the same manner as if he gave false evidence") |
| `refers offence of principal;` | The punishment of whichever offence is made out against that person ("the punishment provided for the offence"). See [Other people](#other-people) |

Groups nest: `one_of { death; all_of { imprisonment for life; optional caning; } }`.

Write a figure as a number even where the section spells it out: `imprisonment up to 14 years;` is found in "fourteen years".

Yuho states the penalty. It does not calculate a sentence. A punishment that is a share of another ("one-fourth of the longest term provided for that offence"), is added to another section's, or depends on which offence was abetted stays an `other "…"` string.

## Factors

Some facts do not decide whether an offence is made out. They only decide which punishment follows: the building was a dwelling, it is a second conviction, the trial is on indictment. These are factors:

```
factors {
    on_indictment := "on conviction on indictment";
    /// includes an inhabited vehicle or vessel
    dwelling := "where the offence was committed in respect of a building or part of a building which is a dwelling";
}
penalty when on_indictment, dwelling {
    imprisonment up to 14 years;
}
penalty when on_indictment, not dwelling {
    imprisonment up to 10 years;
}
```

- A factor is stated like any fact: `given dwelling` or `without dwelling`.
- A factor never changes the outcome. Burglary is made out whether or not the building was a dwelling.
- While a factor is unknown, every penalty that depends on it is reported as possible. `yuho ask` asks about a factor only once the provision applies.
- A fact the offence needs is an element, not a factor. Where a limb of the offence carries its own punishment, select on the element: `penalty when rash_act { … }`.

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

An exception belongs to its whole provision. Where a carve-out limits one limb only, either:

- write the limb as a provision of its own, with the exception in it, and `refers` to it; or
- where the section words the carve-out as a negative ("not being an equitable interest …"), write that negative as a condition beside the limb, inside an `all_of`.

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
    scenario "A clinic collects a patient's address and plans to pass it to an insurer. Nobody at the clinic checks that the address is current.";
    given organisation, data_collected, likely_disclosed;
    without make_reasonable_effort;
    expect breached;
}
```

- `scenario` is optional: the same facts told as a short story, in your own words. It decides nothing. The site's practice page shows it to a reader, who works out the answer before seeing it.
- `given` lists what is so and `without` what is not. Anything left out is **unknown**.
- Write `378.moves_property` for something in another section.
- `given A: …` states facts about another person, and `given A as role;` says which role that person fills. See [Other people](#other-people).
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
| `expect A: 378 excepted;` | Any of these, decided for the person named A |

A part that is itself named like an outcome needs its section: `expect not 300.applies;`.

## How a provision is decided

1. Each condition is yes, no or unknown. `all_of` is no if any member is no; `any_of` is yes if any member is yes; otherwise unknown wins.
2. A condition with `refers` takes the other provision's result, unless a fact is stated for it directly. With `of` a role, it is the result for whoever fills that role, on that person's facts; with nobody in the role, the condition is a plain fact.
3. If a needed condition is no, the outcome is `does_not_apply`.
4. If an exception applies, the outcome is `excepted`. An exception with a proviso applies only if the proviso does not. For an offence, a general exception of the Act that a stated fact raises counts too. Only the facts of the person being decided raise one.
5. If the conditions are met: `applies`, or `complied` or `breached` once it is known whether each duty was kept.
6. An exception nobody has raised does not block `applies`. The answer lists it as not known. An exception is raised when a fact of it is stated. One that is raised and cannot yet be decided makes the outcome `undetermined`.
7. When the provision applies, its penalty follows. A block with `when` follows only if everything it names holds. A factor is looked at only here: it never changes steps 1 to 6.
8. Provisions that refer to this one are then decided too. This is how a breach reaches the offence that punishes it, and an offence reaches the section that states its punishment.

The [specification](specification.md) states these rules exactly, with the laws they obey and the tests that hold the compiler to them.

For an offence, `applies` is reported as "made out" with liability "liable". Liability here means the elements are met on the facts stated, with no exception raised. It is not a finding of guilt.

`yuho ask` asks only for facts that can still change the answer. Once one member of an `any_of` is yes, the others are not asked. Once a needed condition is no, nothing else is asked.

## Findings

| Code | Severity | Meaning |
|---|---|---|
| `SYNTAX` | error | The file does not parse. The message says what was expected. An error that only follows from an earlier mistake in the same provision is left out, and nothing else is checked until the file can be read |
| `ACT_FILE` | error | The Act's `act.toml` is not valid TOML, misspells a setting, gives one the wrong kind of value, or asks for another version of the language |
| `DUPLICATE_SECTION` | error | Two provisions of a file, or two files of an Act, have the same number |
| `DUPLICATE_NAME` | error | Two things in one provision share a name. A named group counts |
| `GENERAL_EXCEPTION_SHAPE` | error | A general exception with an `actus_reus` or `mens_rea` element, a factor or a penalty |
| `PENALTY_RANGE` | error | A punishment whose least is more than its most, or an amount of 0 |
| `PENALTY_WHEN` | error | `when` names no element, named group or factor, or `penalty otherwise` stands with no `when` penalty beside it |
| `NO_SOURCE` | info, or error when strict | No Act text beside the file, or none for the section a `from` names, so the wording is compared with none |
| `NOT_IN_STATUTE` | warning, or error when strict | A string is not the section's wording |
| `JOINED_OTHERWISE` | warning, or error when strict | `all_of` over members the section joins with "or", or the reverse. Where the connective joins two sentences and not two conditions, begin the second quotation with it |
| `PENALTY_NOT_IN_SECTION` | warning, or error when strict | A penalty on a section that states no punishment |
| `PENALTY_FIGURE` | warning, or error when strict | A figure the section does not mention |
| `REF_NAME`, `REF_BREACH`, `REF_SELF`, `REF_CYCLE`, `REF_PENALTY` | error | A reference or citation that cannot be followed |
| `REF_ROLE` | error | A reference, in a condition or a penalty, is `of` a role the provision does not declare |
| `REF_NOT_ENCODED` | info | The section referred to is not encoded yet |
| `TEST_NAME` | error | A test or illustration names a fact, a part, a role or a section that is not there, fills one role with two people, or states a permission or consequence as a fact |
| `TEST_FAILED` | error | A test's expected outcome is not what the facts give. Where they give undetermined, the message names the facts still unknown |
| `TEST_CONTRADICTS` | error | A test states a condition one way while the provision it refers to gives it the other way on the test's own facts |
| `ILLUSTRATION_FAILED` | error | The section's own illustration reaches one outcome and the encoding another |
| `ILLUSTRATION_NOT_RUN` | info | Illustrations that are quoted but carry no facts |
| `NOT_ENCODED` | warning | Operative words of the section that nothing quotes |

**What the check cannot catch.** It proves the tests, the references and, for a strict Act, the quotations and the figures. It does not prove the structure. A proviso written as a separate exception, or a condition put in the wrong group, quotes the Act perfectly and still passes. Running the section's illustrations catches some of these: in the Penal Code they exposed a finder's exception encoded without its proviso. Most sections have no illustrations, so a person must still read every encoding against its section.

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
| `yuho transpile FILE.yh --to yh` | Write the file back out in the standard layout. Every `///` note is kept; plain `//` comments are not |
| `yuho --version` | The compiler's version and the version of the language it reads |
| `yuho draft source.txt --section N --title T --output FILE.yh --proposer claude` | Have a model draft a section. This sends the text to the model |
| `yuho lsp` | Language server on stdio |
| `yuho mcp --library library` | MCP server on stdio |

Every command that takes a file takes `--strict`, which makes wording that is not the Act's an error whatever `act.toml` says.

`trace`, `ask`, `ladder` and `transpile` take `--section` to pick one provision of a file that holds several. `trace`, `ask` and `ladder` take `--raise 82,94` to raise general exceptions by section, and `--about "A as principal: 378.moves_property, not 378.consent"` to name another person, the role they fill and what is so of them; repeat it for each person. `trace` and `ask` take `--json`. `transpile` prints unless given `--output`.

## This site

The site is built from this guide, the specification and the library:

```
uv run python tools/build_site.py out/site
python3 -m http.server --directory out/site 8788
```

- **The first page** sets section 378 of the Penal Code beside its encoding. Press a phrase of the Act to say whether it is so, not so or not stated, and the outcome follows.
- **Guide** is this guide, one page a section, with the specification and the grammar.
- **Practice** sets exercises from the library: each illustration of an Act, and each test that has a `scenario`. A reader marks which parts of the section the facts show, picks the outcome, and sees how the rules decide it.
- **Playground** holds a `.yh` file and the section's words. As you type it shows the check, the tests and illustrations, plain English, the ladder, the Mermaid diagram (drawn in the page, top to bottom, with its text beside it) and JSON.
- **Examples** are the encoded sections in `library/`.

The compiler runs in the page, as Python on WebAssembly ([Pyodide](https://pyodide.org)), and [Mermaid](https://mermaid.js.org) draws its diagram in a frame of its own. The build fetches one pinned release of each, checks each file against a known SHA-256 and serves it from the site itself, so the page loads nothing from another origin and sends what you type nowhere.

## Editor

The language server gives diagnostics as you type, the statute's words on hover, completion of names and section numbers, an outline, and go-to-definition from `refers 300` to the file that encodes section 300. It reads the file's syntax tree and tokens, so a section number inside a quotation or a comment is not a reference, and a statement may run over several lines.

Neovim 0.11 or later:

```lua
vim.filetype.add({ extension = { yh = "yuho" } })
vim.lsp.config("yuho", { cmd = { "uv", "run", "--project", "/path/to/yuho/prototype", "--locked", "--extra", "lsp", "yuho", "lsp" }, filetypes = { "yuho" }, root_markers = { "act.toml", "source.txt" } })
vim.lsp.enable("yuho")
```

## For AI agents

Yuho splits the work with an assistant: the assistant reads a story and says which facts it states, and the rules decide what follows. The rules decide whether a section is made out on the facts the assistant states, so a wrong fact gives a wrong answer; a fact nobody stated stays unknown.

The MCP server exposes six tools.

| Tool | Returns |
|---|---|
| `list_acts` | The encoded Acts and where their text came from |
| `list_sections` | An Act's provisions: kind, whether each passes its check, tests and illustrations run. `search` keeps those whose number, title or quoted words match |
| `assess_facts` | A checklist across the Act: every offence the facts bear on, made out first, each with the facts still missing |
| `get_section` | Conditions, effects, penalties, exceptions, illustrations and tests with the quoted words, plus the provision in plain English |
| `decide_section` | The outcome, liability, penalty, what follows, `next_question`, and the general exceptions not yet raised |
| `check` | Findings for a drafted `.yh` file, by the language's rules and, with the section's text, against its words |

An agent calls `decide_section`, asks the user `next_question` in the statute's words, adds the answer to `given` or `without`, and calls again until `settled` is true. Where a section speaks of someone else, `get_section` lists its `roles`, and the agent passes that person in `others`: `{"A": {"as": ["principal"], "given": ["378.moves_property"]}}`. To start from a story with no section in mind, it calls `assess_facts` with the facts it can name.

Any MCP client can start it with this entry:

```json
{ "mcpServers": { "yuho": { "command": "uv", "args": ["run", "--project", "/path/to/yuho/prototype", "--locked", "--extra", "mcp", "yuho", "mcp", "--library", "/path/to/yuho/library"] } } }
```

To add the server to Claude Code, from the repository:

```
claude mcp add yuho -- uv run --project prototype --extra mcp yuho mcp --library library
```

The site also serves [`llms.txt`](https://gabrielongzm.com/yuho/llms.txt): this guide, the specification and the grammar as one plain-text file, and the library as JSON, for an assistant that cannot run the server.

## Beside L4

[L4](https://legalese.com/l4), the rules-as-code language from Legalese and the Centre for Computational Law, is Yuho's reference point for what such a language should offer. The shape is criminal law's own, so the two differ where contracts and offences do. The L4 column is from L4's reference pages and the `l4-ide` README as read on 25 December 2026. Neither tool was run against the other.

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
