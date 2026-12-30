# Overview

Yuho is a domain-specific language providing a programmatic representation of Singapore Criminal Law. It seeks to *help law students* better understand statutes. By allowing users to decide how to represent statutory provisions in `.yh` code, the hope is that the statute's key elements and its underlying conditional relationships surface themselves. A section is written in the terms a student already uses (elements, actus reus, mens rea, exceptions, penalties and the Act's own illustrations) and the computer can check, test and explain it. [L4](https://github.com/smucclaw/l4-ide) is its reference point.

A `.yh` file says: **when these conditions are met, this follows.** The compiler always applies the language's own rules and runs the file's tests. Where an Act is strict, every quoted string must also be the Act's own wording, and a file that paraphrases is refused.

```
statute 378 "Theft" {
    elements {
        all_of {
            mens_rea dishonest_intention := "intending to take dishonestly";
            circumstance movable_property := "any movable property";
            circumstance in_possession := "out of the possession of any person";
            circumstance no_consent := "without that person’s consent";
            actus_reus moves_property := "moves that property in order to such taking";
        }
    }
    test "taking with consent is not theft" {
        given dishonest_intention, movable_property, in_possession, moves_property;
        without no_consent;
        expect not_made_out;
    }
}
```

## What the compiler gives you

| Output | What it is |
|---|---|
| A check | Names, references and tests are checked. In a strict Act each quotation is found in the section's text, `all_of` and `any_of` are compared with the Act's "and" and "or", and penalty figures are looked up |
| Tests | Tests written in the file run on every check. So do the Act's own illustrations, once given facts |
| Plain English | The provision as sentences, with the Act's words in quotation marks |
| A ladder diagram | Conditions in a row are all needed; conditions stacked are alternatives. Every box opens the words behind it |
| Data | The provision as JSON, each quotation with its place in the text, for another program or an AI agent |

All of these run in the [playground](#/play), in your browser.

## Where to start

- **Practise.** The [practice page](#/practice) sets the Act's illustrations and story problems as exercises: mark what the facts show, pick the outcome, then see how the rules decide it.
- **Try it.** The [playground](#/play) opens on a made-up section you can change.
- **Read real sections.** The [examples](#/examples) are sections of Singapore's Penal Code 1871 and Personal Data Protection Act 2012, and the Theft Act 1968 of England and Wales.
- **Learn the language.** Start with [A provision](#/docs/a-provision).
- **Look something up.** The [specification](#/docs/specification) says exactly how a provision is decided, and the [grammar](#/docs/grammar) is the syntax in full.

## What it does not do

- It does not say what the law is. An encoding is one reading of a section. The check proves its quotations and tests, not that the reading is right.
- It decides so, not so and unknown. It does no arithmetic on amounts, dates or periods.
- The encoded sections were drafted with a language model. Some were then read against the Act and audited; most were not, and none is reviewed by a practising lawyer.
