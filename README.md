<h1 align="center"><code>Yuho</code></h1>

<p align="center"><img src="./assets/logo/yuho_mascot.png" width="40%" height="40%" alt="Yuho mascot"></p>

<p align="center"><em>A domain-specific language providing a programmatic representation of Singapore Criminal Law</em></p>

<p align="center"><a href="https://gabrielongzm.com/yuho/"><strong>Documentation, playground and practice</strong></a>: read the language and try it in your browser</p>

<p align="center">
  <a href="https://github.com/gongahkia/yuho/actions/workflows/ci.yml"><img src="https://github.com/gongahkia/yuho/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/Python-3.12-3776ab.svg" alt="Python 3.12">
</p>

## What is Yuho?

`Yuho` is a domain-specific language providing a programmatic representation of Singapore Criminal Law.

It seeks to *help law students* better understand statutes. By allowing users to decide how to represent statutory provisions in `.yh` code, the hope is that the statute's key elements and its underlying conditional relationships surface themselves.

## One section, start to finish

Theft is one sentence of the Penal Code 1871, section 378:

> Whoever, intending to take dishonestly any movable property out of the possession of any person without that person’s consent, moves that property in order to such taking, is said to commit theft.

In `Yuho` that sentence is five quoted phrases. Each gets a name and a kind: the state of mind, what must be true around the act, and the act.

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
    test "taken in good faith, believing it is his own" {
        given movable_property, in_possession, moves_property;
        without dishonest_intention;
        expect not_made_out;
    }
}
```

State some facts and `Yuho` decides the section. A fact nobody stated stays unknown, so the answer below is "undetermined" and not a guess:

```console
$ yuho trace theft.yh --given dishonest_intention,movable_property,in_possession,moves_property
unknown ALL OF (each is needed)
  yes     MENS REA dishonest_intention
  yes     CIRCUMSTANCE movable_property
  yes     CIRCUMSTANCE in_possession
  unknown CIRCUMSTANCE no_consent
  yes     ACTUS REUS moves_property
=> undetermined

Section 378 (Theft): undetermined
  Liability: unknown
  Still unknown: no_consent
```

[Try it in the playground](https://gabrielongzm.com/yuho/#/play), with nothing to install, or [read the guide](https://gabrielongzm.com/yuho/#/docs).

## What you get

- **A check.** `yuho check` runs the tests you wrote and the illustrations the Act itself gives, and finds each quoted phrase in the section's own words. A paraphrase, or an illustration your encoding decides differently, is an error.
- **An answer in three values.** Made out, not made out or undetermined, with the punishment in words. `yuho ask` asks only for the facts that can still change the answer.
- **The rest of criminal law's shape.** Exceptions and their provisos, the general exceptions of the Act, punishments graded by a fact such as a second conviction, and sections that turn on what another person did, as abetment does.
- **The section in other forms.** A ladder diagram where every box opens the Act's words, plain English, JSON and Mermaid.
- **Practice.** [The practice page](https://gabrielongzm.com/yuho/#/practice) sets the Act's illustrations as exercises: mark which elements the facts show, pick the outcome, then see how the rules decide it.
- **Editor and AI support.** A language server for your editor, and an MCP server so that an AI assistant asks the rules instead of guessing at the Act.

## Who it is for

- **Law students and their teachers.** Draft a section yourself and test your reading against fact patterns, or work the Act's own illustrations as exercises.
- **Lawyers and legal-tech builders.** Give facts and get every offence they bear on, which elements are met, which are missing and which defence is open, each step tied to the words of the Act. It is a checklist, not advice.
- **Developers and AI agents.** Use the encoded rules through the command line, JSON or MCP, instead of asking a model to read legislation unaided.

## Rationale

The law is innately complex.  

[Statutes](https://sso.agc.gov.sg/) are not always easy to understand, especially for incoming law students new to [legalese](https://www.merriam-webster.com/dictionary/legalese) and its [logical structure](https://law.stanford.edu/wp-content/uploads/2018/04/ILEI-Forms-of-Legal-Reasoning-2014.pdf).  

Criminal Law is often a [foundational module](https://law.smu.edu.sg/programmes/core-courses-description) most students take in their first year of law school. In particular, Singapore Criminal Law is nearly entirely statute-based, largely focusing on the [Penal Code](https://sso.agc.gov.sg/Act/PC1871).

Students are taught to break a provision into its conditions, its exceptions and what follows: for an offence, actus reus, mens rea, exceptions and punishment. `Yuho` makes that breakdown something you can write, check, run and draw.

## Use it

> [!NOTE]  
> `Yuho` uses Python 3.12 and uv.

```console
$ git clone https://github.com/gongahkia/yuho && cd yuho
$ uv sync --project prototype --locked --python 3.12 --extra lsp --extra mcp
$ alias yuho='uv run --project prototype --locked --extra lsp --extra mcp yuho'
```

| Command | What it does |
|---|---|
| `yuho check FILE.yh` | Check a file and run its tests and illustrations |
| `yuho trace FILE.yh --given a,b --without c` | Decide one fact pattern |
| `yuho ask FILE.yh` | Answer questions, then get the answer |
| `yuho ladder FILE.yh --output out.mmd` | Write the ladder diagram |
| `yuho transpile FILE.yh --to english` | Write the section as plain English, JSON or Mermaid |

[The guide](./prototype/docs/language.md#commands) has every command, and how to set up [your editor](./prototype/docs/language.md#editor) and [an AI assistant](./prototype/docs/language.md#for-ai-agents).

## What is encoded

The encoded Acts are there to show what the language can say, and to give you sections to read, run and practise on.

| Act | Sections | Tests in source |
|---|---|---|
| [Penal Code 1871](./library/penal_code) (Singapore) | 523 | 2,250 |
| [Personal Data Protection Act 2012](./library/pdpa) (Singapore) | 18 | 157 |
| [Theft Act 1968](./library/uk_theft_act) (England and Wales) | 10 | 52 |

Every file passes the check. That is less than it sounds:

- **No section has been reviewed by a lawyer.** An encoding is one reading of a section.
- **Most are unread drafts.** 41 Penal Code sections were drafted by a model, read against their text and audited. The other 482 were drafted by a model and have only passed their own tests. Reading the first 41 found 11 that passed every check and were still wrong.
- **The text may not be the law in force.** Check [Singapore Statutes Online](https://sso.agc.gov.sg/).

The notes for the [Penal Code](./library/penal_code/README.md) and the [PDPA](./library/pdpa/README.md) say how each was drafted and what is known to be wrong.

## Limits

- **Not legal advice.** "Made out" means the elements are met on the facts you state and no exception was raised. `Yuho` does not weigh evidence.
- **The check proves the words, not the structure.** A condition in the wrong group quotes the Act perfectly and still passes. A person has to read every encoding.
- **Defences are decided one provision at a time.** A justification, an excuse and an exemption are all written as an exception. Nothing ranks one provision over another, so where two offences fit the facts, both are reported.
- **Stated and derived facts look the same.** A condition that another section defines can also be stated outright in a case, and the statement wins. This does not change what is decided.
- **What else the language cannot say.** It does no arithmetic on amounts, dates or sentences, has no burden of proof or presumptions, and works out whether a provision is an offence instead of having it declared. [What Yuho does not model](./prototype/docs/limits.md) explains each of these, and [the specification](./prototype/docs/specification.md) lists the rest.

## Documentation

* [Language guide](./prototype/docs/language.md)
* [Specification and grammar](./prototype/docs/specification.md)
* [What Yuho does not model](./prototype/docs/limits.md)
* Library notes: [Penal Code](./library/penal_code/README.md), [PDPA](./library/pdpa/README.md)
* [The older compiler](./prototype/docs/verifier.md), which reads statutory English without a `.yh` file

## Licence

Yuho's code and original documentation are under the [Apache License 2.0](./LICENSE). Statutory text is not covered by that grant: Singapore legislation is Singapore Government copyright, and the Theft Act 1968 is Crown copyright under the Open Government Licence v3.0. See [NOTICE](./NOTICE).

## References

<details>
<summary>Analogues and research</summary>

### Analogues

Yuho takes much inspiration from the following projects.  

* [Natural L4](https://github.com/smucclaw/dsl): Language with an English-like syntax that transpiles to multiple targets, focused on codification of Singapore law at large and Contract Law in specific.
* [Catala](https://github.com/CatalaLang): Language syntax that explicitly mimicks logical structure of the Law, focused on general Socio-fiscal legislature in most jurisidictions.
* [Blawx](https://github.com/Lexpedite/blawx): User-friendly web-based tool for Rules as Code, a declarative logic knowledge representation tool for encoding, testing and using rules.
* [Morphir](https://github.com/finos/morphir): Technology agnostic toolkit for digitisation of business models and their underlying decision logic, enabling automation in fintech.
* [OpenFisca](https://github.com/openfisca/openfisca-core): Open-source platform for modelling social policies through tax and benefits systems across jurisdictions.
* [Docassemble](https://docassemble.org/): Document automation system for generating guided interview documents through a question-and-answer interface.
* [Akoma Ntoso](https://github.com/oasis-open/legaldocml-akomantoso): Standardised XML schema for representing parliamentary, legislative and judiciary documents across jurisdictions.

### Research

Yuho stands on the shoulders of past research and academia.  

* [A Logic for Statutes](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=3088206) by Sarah B Lawsky
* [An End-to-End Pipeline from Law Text to Logical Formulas](https://ebooks.iospress.nl/volumearticle/62060) by Aarne Ranta, Inari Listenmaa, Jerrold Soh and Meng Weng Wong
* [Symbolic and automatic differentiation of languages](https://dl.acm.org/doi/10.1145/3473583) by Conal Elliott
* [Legal Rules, Legal Reasoning, and Nonmonotonic Logic](https://philpapers.org/rec/RIGLRL-2) by Adam W Rigoni
* [Law and logic: A review from an argumentation perspective](https://www.sciencedirect.com/science/article/pii/S0004370215000910) by Henry Prakken and Giovanni Sartor
* [Rules as code: Seven levels of digitisation](https://ink.library.smu.edu.sg/cgi/viewcontent.cgi?article=5051&context=sol_research) by Meng Weng Wong
* [Defeasible semantics for L4](https://ink.library.smu.edu.sg/cclaw/5/) by Guido Governatori and Meng Weng Wong
* [CLAWs and Effect](https://www.lawsociety.org.sg/publication/claws-and-effect/) by Alexis N Chun
* [The LKIF Core Ontology of Basic Legal Concepts](https://ceur-ws.org/Vol-321/paper3.pdf) by Rinke Hoekstra, Joost Breuker, Marcello Di Bello and Alexander Boer
* [ChatGPT, Large Language Models, and Law](https://fordhamlawreview.org/issues/chatgpt-large-language-models-and-law/) by Harry Surden
* [Scaling Laws for Neural Language Models](https://arxiv.org/abs/2001.08361) by Jared Kaplan, Sam McCandlish, Tom Henighan, Tom B Brown, Benjamin Chess, Rewon Child, Scott Gray, Alec Radford, Jeffrey Wu and Dario Amodei
* [Large Language Models in Law: A Survey](https://arxiv.org/pdf/2312.03718) by Jinqi Lai, Wensheng Gan, Jiayang Wu, Zhenlian Qi and Philip S Yu
* [Automating Defeasible Reasoning in Law with Answer Set Programming](http://platon.etsii.urjc.es/~jarias/GDE-2022/GDE-07.pdf) by Lim How Khang, Avishkar Mahajan, Martin Strecker and Meng Weng Wong
* [User Guided Abductive Proof Generation for Answer Set Programming Queries](https://dl.acm.org/doi/10.1145/3551357.3551383) by Avishkar Mahajan, Martin Strecker and Meng Weng Wong
* [Computer-Readable Legislation Project: What might an IDE-like drafting tool look like?](https://osf.io/uk2vy/) by Matthew Waddington, Laurence Diver and Tin San Leon Qiu
* [Normalized Legal Drafting and the Query Method](https://repository.law.umich.edu/articles/29/) by Layman E Allen and C Rudy Engholm
* [An IDE-like tool for legislative drafting](https://crlp-jerseyldo.github.io/work/an-ide-for-legislation) by crlp-jerseyldo.github.io
* [The Grammar And Structure Of Legal Texts](https://academic.oup.com/edited-volume/34877/chapter-abstract/298341735?redirectedFrom=fulltext) by Risto Hiltunen
* [Does Justice Have a Syntax?](https://www.jstor.org/stable/27073484) by Steven L Winter
* [The syntax of legal exceptions: how the absence of proof is a proof of absence thereof](https://www.tandfonline.com/doi/abs/10.1080/20414005.2017.1283567) by Kyriakos N Kotsoglou
* [The British Nationality Act as a logic program](https://www.semanticscholar.org/paper/The-British-Nationality-Act-as-a-logic-program-Sergot-Sadri/16d480717a1d233ae94b09e3b983d8cc96437644) by M Sergot, F Sadri, R Kowalski, F Kriwaczek, P Hammond and H T Cory

</details>
