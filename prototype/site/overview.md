# Yuho

Yuho is a small language for writing a section of a Singapore Act as rules a computer can check, test and explain. It is modelled on [L4](https://github.com/smucclaw/l4-ide), with the vocabulary of criminal law built in: elements, actus reus, mens rea, exceptions, penalties and illustrations.

A `.yh` file says: **when these conditions are met, this follows.** Every quoted string must be the Act's own wording, and the compiler refuses a file that paraphrases.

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
| A check | Each quotation is found in the section's text. `all_of` and `any_of` are compared with the Act's "and" and "or". Penalty figures are looked up |
| Tests | Tests written in the file run on every check. So do the Act's own illustrations, once given facts |
| Plain English | The provision as sentences, with the Act's words in quotation marks |
| A ladder diagram | Conditions in a row are all needed; conditions stacked are alternatives. Every box opens the words behind it |
| Data | The provision as JSON, each quotation with its place in the text, for another program or an AI agent |

All of these run in the [playground](#/play), in your browser.

## Where to start

- **Try it.** The [playground](#/play) opens on a made-up section you can change.
- **Read real sections.** The [examples](#/examples) are sections of the Penal Code 1871 and the Personal Data Protection Act 2012.
- **Learn the language.** Start with [A provision](#/docs/a-provision).
- **Look something up.** The [specification](#/docs/specification) says exactly how a provision is decided, and the [grammar](#/docs/grammar) is the syntax in full.

## What it does not do

- It does not say what the law is. An encoding is one reading of a section. The check proves its quotations and tests, not that the reading is right.
- It decides so, not so and unknown. It does no arithmetic on amounts, dates or periods.
- The encoded sections were drafted with a language model and read by a law student, not reviewed by a practising lawyer.
