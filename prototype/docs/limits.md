# What Yuho does not model

This page is for readers who want to know where the language stops and why. [The guide](language.md) teaches the language and [the specification](specification.md) defines it; section 7 of the specification lists every limit in one line each. This page explains the four that are design decisions.

## Scope

Version 1 models the substantive shape of a provision: who it is about, its conditions, its exceptions, its penalties and its illustrations. Given the facts of a case, it decides what follows from them.

It does not model evidence, procedure or sentencing. The four limits below sit at the edge of that scope. None is a bug: each needs a change to the grammar, the evaluator and every encoded section, and none has been started.

## 1. Defences are one construct, decided one provision at a time

**What the law does.** Criminal law has several kinds of defence. Some sections step aside for another section ("except in the case provided for by section 334"), or rank themselves against one ("subject to", "despite"). A justification, an excuse and an exemption differ in whom they protect.

**What Yuho does.** There is one construct, `exception`, with `general_exception` for the ones that apply to every offence. An exception belongs to one provision and is decided on its own conditions.

An exception can step aside for another section if it is written as a condition that refers to it. Section 324 does this, and the compiler then decides section 334 and excepts section 324:

```
exception grave_and_sudden_provocation {
    condition section_334_case := "except in the case provided for by section 334" refers 334;
}
```

A partial defence also works this way round. Section 304 is "not amounting to murder" through `refers not 300`, so an exception to murder leads to section 304.

**What is missing.**

- **Precedence.** Nothing says that one provision prevails over another. Where two offences both fit the facts, both are reported, and where two penalties both fit, both are reported.
- **Quoted exceptions.** An exception may be only quoted, with no condition. Its value is then unknown until a case states it. Section 323 is written this way, so on facts that make out section 334 it is still reported as made out, with a note that the exception is unknown.
- **Raising.** A general exception is weighed only when a case states one of its facts or raises it by name. Silence means it was not raised, not that it fails.
- **Kinds of defence.** Every exception is personal to the person who raises it. The language cannot say that a justified act is no offence for an accomplice as well.

**What to do about it.** Read "made out" as: the elements are met on the facts stated, and no exception was raised. Write a step-aside as a condition with `refers` wherever the other section is encoded.

## 2. Stated and derived facts are not kept apart

**What the law does.** Some conditions are facts about the world, such as whether property was moved. Others are conclusions that another section defines, such as whether hurt was voluntarily caused.

**What Yuho does.** Both are written as a condition. A conclusion carries a reference, and its value then follows from the other section:

```
actus_reus voluntarily_causes_hurt := "voluntarily causes hurt" refers 321;
```

A case may also state that condition outright, and the statement wins over the reference:

```
given voluntarily_causes_hurt;
```

**What is missing.** The syntax does not mark a condition as something to be asked or something to be worked out. A reader has to look for `refers` to tell. A case can assert a conclusion without its supporting facts. Only a test or an illustration is checked for stating a condition against its own reference; `yuho trace` and `yuho ask` accept it.

**What it does not affect.** Evaluation. No encoding gives a different answer because of this. Marking the two apart would change what a reader sees and what a case may state, and both would still be decided the same way.

## 3. An offence is inferred, not declared

A provision is an offence when it is not a general exception and has an `actus_reus` or `mens_rea` element, or a penalty (specification 4.6). Nothing in a file says so.

This matters because general exceptions are weighed only for an offence, and because `refers offence of role` asks whether another person committed one. A definition written with `actus_reus` counts as an offence, and an offence written with plain conditions and no penalty does not.

The intended fix is a separate keyword for an offence, which need not carry a section number.

## 4. No burden of proof and no presumptions

Every fact is so, not so or unknown, and the three mean the same for everyone. Unknown means that the case did not say. The language cannot say who must prove a fact, to what standard, or that something is presumed until the contrary is shown. "Presumed" and "if he proves" are written as ordinary facts.

This is evidence law, and it is outside the scope above by design.

## Everything else

Arithmetic on amounts and dates, several people in one role, a share of another punishment, time and order between facts, and meanings taken from another Act are also not modelled. Section 7 of [the specification](specification.md) has the full list.
