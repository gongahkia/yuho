<h1 align="center"><code>Yuho</code></h1>

<p align="center"><img src="./assets/logo/yuho_mascot.png" width="40%" height="40%" alt="Yuho mascot"></p>

<p align="center"><em>Checks a reading of a Singapore statute against the statute's own words</em></p>

<p align="center">
  <a href="https://github.com/gongahkia/yuho/releases/tag/1.0.0"><img src="https://img.shields.io/badge/yuho_1.0.0-passing-light_green"></a>
  <a href="https://github.com/gongahkia/yuho/actions/workflows/ci.yml"><img src="https://github.com/gongahkia/yuho/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/Python-3.12-3776ab.svg" alt="Python 3.12">
</p>

## What is Yuho?

`Yuho` takes a passage of statutory English and a proposed reading of it, then checks that reading against the exact words it cites. The reading names the conditions, the alternatives, the exceptions and the consequence. It can come from Yuho's own offline rules or from a language model.

A reading the wording proves is drawn as a diagram, and every box and arrow opens the bytes of the statute that support it. A reading the wording contradicts is refused with a reason. A reading the wording can neither prove nor contradict is shown apart from the verified result, labelled as a model reading.

<p align="center"><img src="./assets/demo/model-reading.jpg" width="90%" alt="Yuho workbench showing a labelled model reading, with a clicked diagram node highlighting its words in the source text"></p>

It's current applications are focused on Singapore Criminal Law *(but really can be applied to any jurisdiction that relies on [statutes](https://www.merriam-webster.com/dictionary/statute))*.

## Rationale

The law is innately complex.  

[Statutes](https://sso.agc.gov.sg/) are not always easy to understand, especially for incoming law students new to [legalese](https://www.merriam-webster.com/dictionary/legalese) and its [logical structure](https://law.stanford.edu/wp-content/uploads/2018/04/ILEI-Forms-of-Legal-Reasoning-2014.pdf).  

Criminal Law is often a [foundational module](https://law.smu.edu.sg/programmes/core-courses-description) most students take in their first year of law school. In particular, Singapore Criminal Law is nearly entirely statute-based, largely focusing on the [Penal Code](https://sso.agc.gov.sg/Act/PC1871).

A language model will turn any provision into a tidy flowchart. A flowchart that drops "until the contrary is proved", or reads "may" as "must", looks just as tidy as a correct one, and a first-year student cannot tell them apart.

`Yuho` seeks to *help law students* see a statute's key elements and its underlying conditional relationships without having to trust the tool. It refuses to guess, it shows where it stopped, and it keeps what it proved separate from what a model merely proposed.

Getting into the specifics, Yuho provides the following four products.

1. [Verifier](./prototype/docs/verifier.md) that admits, labels or refuses a proposed reading using checks on the wording alone, and sends a refusal back for repair. `yuho read` runs it against a model in one command
2. [Compiler](./prototype/docs/architecture.md) that proposes readings offline and grounds them in exact UTF-8 byte ranges
3. [Workbench](./prototype/docs/operations.md) that runs locally in the browser and links every diagram element to its source
4. [CLI tool](./docs/cli-reference.md) for analysis, validation, rendering and import

## One command

```console
$ uv run --project prototype --locked --python 3.12 yuho read passage.txt --proposer claude --output reading
```

<p align="center"><img src="./assets/demo/read.gif" width="90%" alt="Terminal recording: yuho read sends a fictional provision to a model, verifies the draft and writes its diagram, then refuses a careless stand-in model's first draft for dropping the rebuttal and verifies its second"></p>

`yuho read` sends the passage to the model you name, checks the draft, returns a refusal to the model with the reason, and writes the reading, its Mermaid diagram and every draft. `--proposer claude` uses the local [Claude Code](https://claude.com/claude-code) CLI. `--proposer command --run PROGRAM` uses any program that reads a request on stdin and writes a proposal on stdout, so [any model can sit behind it](./prototype/docs/verifier.md#one-command). The first run in the recording is a real model call and its waits are shortened. The second uses a [stand-in](./prototype/examples/verifier/careless_model.py) that drops the rebuttal on purpose.

## How a reading is checked

| Tier | Meaning |
| :--- | :--- |
| Verified | Every group, condition and legal force is proven by the wording |
| Model reading | Nothing written contradicts it, but the wording cannot prove it. Shown beside the withheld result, marked *Model reading, not verified* |
| Stopped | A check refutes it. No diagram is drawn |

Six checks decide the tier. None is written for a particular Act or section.

| Check | What it catches |
| :--- | :--- |
| Exact quotation | A node or link whose cited words are not in the source |
| Coverage | A dropped alternative, condition or rebuttal |
| Negation | A "does not" condition shown as its opposite |
| Exception cue | An "other than" or "unless" exception shown as its opposite |
| Force | "may" read as a duty, "must" or "shall" read as a permission |
| Connectives | An "or" list read as cumulative, or the reverse |

The [worked example](./prototype/examples/verifier) replays eight readings of four fictional provisions.

```console
$ uv run --project prototype --locked --python 3.12 python prototype/examples/verifier/run.py prototype/out/verifier-demo
depot.faithful             MODEL READING  Grouping not proven by the wording.  [4 groups, longest box 7 words]
power.faithful             VERIFIED       Proven by the wording.  [0 groups, longest box 9 words]
power.may-read-as-must     STOPPED        EVIDENCE_SCOPE: The written “may” cannot support the force “require”. Node "eff".
refund.faithful            VERIFIED       Proven by the wording.  [3 groups, longest box 15 words]
refund.qualifier-moved     MODEL READING  Grouping not proven by the wording.  [2 groups, longest box 15 words]
stall.all-instead-of-any   STOPPED        The written connectives contradict a group in this reading.
stall.faithful             VERIFIED       Proven by the wording.  [1 groups, longest box 14 words]
stall.rebuttal-dropped     STOPPED        EVIDENCE_SCOPE: No condition or effect quotes “, until the contrary is shown,” ...

repair: a refused reading goes back with its reason
round 1  STOPPED        EVIDENCE_SCOPE: No condition or effect quotes “, until the contrary is shown,” ...
round 2  VERIFIED       Proven by the wording.
```

The last two lines are the [repair loop](./prototype/docs/verifier.md#repair-loop): a refused reading goes back to its author with the reason, and an unproven one is kept and labelled instead. For `depot.faithful` the verified tier stays withheld, and the model reading is one switch away.

<p align="center"><img src="./assets/demo/verified-tier.jpg" width="90%" alt="Yuho workbench showing the verified tier withholding a reading whose grouping the wording cannot prove"></p>

## Does it hold on statutes it has not seen?

Two rounds of six statutory passages each, written after the code was frozen. A separate agent with no access to the checker wrote, for each passage, one faithful reading and two readings with a single legal relationship changed.

| Round | Faithful readings shown | Altered readings stopped | Altered readings shown as model readings | Altered readings shown as verified |
| :--- | :--- | :--- | :--- | :--- |
| Second, 6 passages | 4 of 6 (2 verified, 2 model readings) | 6 of 12 | 2 of 12 | 0 of 12 |
| Third, 6 passages | 4 of 6 (1 verified, 3 model readings) | 6 of 12 | 2 of 12 | 0 of 12 |

- The four altered readings shown as model readings all move a qualifier to a different limb. No check detects that, which is why the tier carries a label.
- The other eight altered readings were refused together with their faithful version, so they show nothing either way.
- Of the four faithful readings stopped, two hit a gap in the coverage check that was fixed between the rounds and two hit older checks.
- Twelve passages is a small sample. The passages were written from memory of the provisions, and no lawyer reviewed the readings.

With Claude Sonnet subagents drafting the readings, 11 of those 12 passages were shown after the repair loop, and 7 of 8 further passages that nothing had seen. On those eight, a prompt that tells the model what the checks expect cut the requests from 23 to 13.

A separate agent then judged all 28 shown readings against their passages without seeing the tier. It is a model, not a lawyer.

| Tier | Readings | Faithful | Coarse | Misleading |
| :--- | :--- | :--- | :--- | :--- |
| Verified | 18 | 12 | 3 | 3 |
| Model reading | 10 | 9 | 0 | 1 |

**Verified does not yet mean right.** It means the quotes, connectives and force match the wording. Three of the four misleading readings showed an exception or a negation as its opposite. Two checks written after the review refuse those three on the same drafts. On 18 further passages in two runs, 12 were shown and the reviewer judged none misleading (9 faithful, 3 coarse). The negation check fired once on a real draft, which the reviewer judged misleading when shown it unlabelled, and the two checks stopped 5 of 5 injected defects.

**Against the real provisions.** Two Claude Fable 5.2 agents then re-judged 26 of those readings after reading each provision on Singapore Statutes Online. They agreed with the earlier reviewer on 24 of 26. Of 15 verified readings, 7 were faithful, 4 coarse and 4 misleading; of 10 model readings, 9 were faithful. The sample included every reading already called misleading. Three of the five misleading readings are now refused. The other two are definition boxes that were cut short with "…", losing operative words; definitions are now shown whole. Seven of the 26 passages, recalled from memory, differed materially from the law in force.

**With the real command.** `yuho read` then ran once on ten provisions copied from the Acts, not recalled: 9 of 10 were shown in 18 requests (7 verified, 2 model readings). A reviewer judged 6 faithful, 2 coarse and 1 misleading, the last again a cut-off definition, since fixed. The passage never shown was refused by a gap in the coverage check, fixed after the run and not measured since. Every run so far has met one.

Without a proposed reading, the offline rules alone were faithful on 4 of 38 rule units in their last fresh transfer set. See [the method and its limits](./prototype/docs/verifier.md#measured-behaviour).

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
| Input | Paste or highlight statutory English. Optional IF/THEN review notation. A proposed reading as JSON |
| Operation | Local browser workbench and CLI for analysis, validation, rendering and import |
| Semantics | Validated AST with explicit partial interpretations, ambiguity and references outside the selection |
| Verification | Coverage, force and connective checks on a proposed reading, with a separate labelled tier for unproven grouping |
| Corpus | 524 selections in the saved Penal Code, including 135 sections with tables and a schedule with 15 entries |
| Diagrams | Deterministic Mermaid with clickable source ranges |

## Encoded statutes

One of my gripes with most legal DSLs is their lack of examples of the language actually in use.

With this specific trauma in mind, Yuho can import the complete saved Singapore Penal Code and index 523 numbered section bodies and one schedule. Structural presence does not establish legal review or the currency of the saved text.

See the [saved capture workflow](./prototype/docs/operations.md#import-a-saved-penal-code-capture).

## For Language Nerds

Under the hood, `Yuho` preserves the UTF-8 bytes of a selection and proposes rules from its wording and layout. It grounds the rules in exact byte ranges, validates the semantic AST and renders Mermaid and its source map deterministically.

Importantly, `Yuho` records interpreted, partial, ambiguous and unsupported results. It does not assess evidence, establish legal currency or correctness, or determine guilt, liability, conviction, acquittal, sentence, or a court disposition.

For checking, see the [verifier](./prototype/docs/verifier.md), the [AST contract](./prototype/docs/ast-schema.md) and the [offline evaluation workflow](./prototype/docs/experiment.md).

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

4. Have a model read a provision, then open `reading/reading.json` in the workbench with **Open analysis or review JSON**. This sends the passage to the model.

```console
$ uv run --project prototype --locked --python 3.12 yuho read passage.txt --proposer claude --output reading
```

5. Or run the [worked example](./prototype/examples/verifier), which calls no model, and open any file it writes the same way.

```console
$ uv run --project prototype --locked --python 3.12 python prototype/examples/verifier/run.py prototype/out/verifier-demo
```

6. Run `uv run --project prototype --locked --python 3.12 yuho --help` for the CLI commands.

## Other documentaton

* [Getting-started guide](./docs/getting-started.md)
* [Checking a proposed reading](./prototype/docs/verifier.md)
* [CLI reference](./docs/cli-reference.md)
* [Language reference](./docs/language-reference.md) for the archived `.yh` research language, kept in the [research edition](https://github.com/gongahkia/yuho/tree/60d1969da909005fa1e0eb64f3a6ce40fc32cbe2)

## Licence

Yuho's code and original documentation are under the [Apache License 2.0](./LICENSE). Singapore statutory text is not covered by that grant: see [NOTICE](./NOTICE).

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
