<h1 align="center"><code>Yuho</code></h1>

<p align="center"><img src="./assets/logo/yuho_mascot.png" width="40%" height="40%" alt="Yuho mascot"></p>

<p align="center"><em>A Research Language for modelling & evaluating Singapore Criminal Law </em></p>

<p align="center">
  <a href="https://github.com/gongahkia/yuho/releases/tag/1.0.0"><img src="https://img.shields.io/badge/yuho_1.0.0-passing-light_green"></a>
  <a href="https://github.com/gongahkia/yuho/actions/workflows/ci.yml"><img src="https://github.com/gongahkia/yuho/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/GHC-9.8.4-5e5086.svg" alt="GHC 9.8.4">
</p>

## What is Yuho?

`Yuho` is a [domain-specific language](https://en.wikipedia.org/wiki/Domain-specific_language) dedicated to simplifying [legalese](https://www.merriam-webster.com/dictionary/legalese) by providing a programmatic representation of Singapore Law. 

It's current applications are focused on Singapore Criminal Law *(but really can be applied to any jurisdiction that relies on [statutes](https://www.merriam-webster.com/dictionary/statute))*.

## Rationale

The law is innately complex.  

[Statutes](https://sso.agc.gov.sg/) are not always easy to understand, especially for incoming law students new to [legalese](https://www.merriam-webster.com/dictionary/legalese) and its [logical structure](https://law.stanford.edu/wp-content/uploads/2018/04/ILEI-Forms-of-Legal-Reasoning-2014.pdf).  

Criminal Law is often a [foundational module](https://law.smu.edu.sg/programmes/core-courses-description) most students take in their first year of law school. In particular, Singapore Criminal Law is nearly entirely statute-based, largely focusing on the [Penal Code](https://sso.agc.gov.sg/Act/PC1871).

`Yuho` is a DSL that seeks to *help law students* better understand statutes by providing a flexible syntax which affords a programmatic representation of Singapore Criminal Law. By allowing users to decide how to represent stautory provisions in `.yh` code, the hope is that the statute's key elements and its underlying conditional relationships surface themselves. These representations can be coarse or granular, entirely scoped by their use-cases.  

Getting into the specifics, Yuho provides the following four products.

1. [Yuho](./docs/language-reference.md), a DSL made to be readable and codeable by law students and lawyers
2. [Formalised semantic](./docs/formal-semantics) for legal reasoning modelled after the syntactical patterns of the law
3. [CLI tool](./src/Yuho/) for interacting with Yuho's primary functions in the CLI
4. [Transpiler](./src/Yuho) that transpiles to the below targets

## Output formats

> [!TIP]  
> More transpilation outputs [might be added](https://github.com/gongahkia/yuho/issues) in the future!

| Output | Usage |
| :--- | :--- |  
| Mermaid flowchart | Operative rules and their relationships |
| Mermaid mind map | Explicitly labelled illustrations, when present |
| Semantic AST JSON | Grounded rules, dependencies and interpretation status |
| Source map JSON | Exact UTF-8 byte ranges for diagram nodes and links |
| Analysis ZIP | The source, AST, diagrams, maps and a manifest with digests |

## Features

| Surface | Current support |
|---|---|
| Input | Paste or highlight statutory English. Optional IF/THEN review notation |
| Operation | Local browser workbench and CLI for analysis, validation, rendering and import |
| Semantics | Validated AST with explicit partial interpretations, ambiguity and references outside the selection |
| Corpus | 524 selections in the saved Penal Code, including 135 sections with tables and a schedule with 15 entries |
| Diagrams | Deterministic Mermaid with clickable source ranges |

## Encoded statutes

One of my gripes with most legal DSLs is their lack of examples of the language actually in use.

With this specific trauma in mind, Yuho can import the complete saved Singapore Penal Code and index 523 numbered section bodies and one schedule. Structural presence does not establish legal review or the currency of the saved text.

See the [saved capture workflow](./prototype/docs/operations.md#import-a-saved-penal-code-capture).

## For Language Nerds

Under the hood, `Yuho` preserves the UTF-8 bytes of a selection and proposes rules from its wording and layout. It grounds the rules in exact byte ranges, validates the semantic AST and renders Mermaid and its source map deterministically.

Importantly, `Yuho` records interpreted, partial, ambiguous and unsupported results. It does not assess evidence, establish legal currency or correctness, or determine guilt, liability, conviction, acquittal, sentence, or a court disposition.

For checking, see the [AST contract](./prototype/docs/ast-schema.md) and the [offline evaluation workflow](./prototype/docs/experiment.md).

## Usage

> [!NOTE]  
> `Yuho` uses Python 3.12 and uv. The browser workbench uses a local Mermaid bundle.

1. First get `Yuho` on your local machine.

```console
$ git clone https://github.com/gongahkia/yuho && cd yuho
```

2. Install the locked dependencies.

```console
$ uv sync --project prototype --locked --python 3.12
```

3. Prepare Mermaid and start the local workbench. Open the printed address to paste or highlight a provision.

```console
$ npm install --prefix prototype/out/browser-assets --ignore-scripts --save-exact mermaid@11.12.2
$ uv run --project prototype --offline --locked --python 3.12 yuho serve --mermaid-bundle prototype/out/browser-assets/node_modules/mermaid/dist/mermaid.min.js
```

4. Run `uv run --project prototype --locked --python 3.12 yuho --help` for the CLI commands.

## Other documentaton

* [Getting-started guide](./docs/getting-started.md)
* [Language reference](./docs/language-reference.md)
* [CLI reference](./docs/cli-reference.md)

## References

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
