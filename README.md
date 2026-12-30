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

An offence is written as a student is taught to read one: its elements (actus reus, mens rea, circumstances), its exceptions and their provisos, the general exceptions of its Act, its punishment and the facts that grade it, and the illustrations the Act itself gives. Underneath, every provision is a rule: **when these conditions are met, this follows.** What follows can be a punishment, a duty, a ban, a power or a legal result. [L4](https://legalese.com/l4) is the reference point for what a rules-as-code language should offer; the shape is criminal law's own.

The compiler checks a file in two layers:

1. **The language's own rules, always.** The file parses, names are unique, every reference can be followed, and every test and illustration in it comes out as written. A fact nobody stated stays unknown, so an answer can be "undetermined".
2. **The Act's wording, where you ask for it.** With the section's text beside the file, each quoted string is looked up in it. In a strict Act a paraphrase is refused, so an encoding cannot drift from the words it encodes. Every Act in this repository is strict.

Three Acts are encoded as proof that the language is enough: Singapore's Penal Code 1871 and Personal Data Protection Act 2012, and the Theft Act 1968 of England and Wales, which is built differently and needed no rule of its own.

A duty from the Personal Data Protection Act 2012:

```
statute 23 "Accuracy of personal data" {
    conditions {
        /// The duty binds an organisation.
        condition organisation := "An organisation";
        condition data_collected := "personal data collected by or on behalf of the organisation";
        any_of {
            condition likely_used_for_decision := "is likely to be used by the organisation to make a decision that affects the individual to whom the personal data relates";
            condition likely_disclosed := "is likely to be disclosed by the organisation to another organisation";
        }
    }
    effects {
        obligation make_reasonable_effort := "must make a reasonable effort to ensure that personal data collected by or on behalf of the organisation is accurate and complete";
    }
    test "data likely to be disclosed and no effort made" {
        given organisation, data_collected, likely_disclosed;
        without make_reasonable_effort;
        expect breached;
    }
}
```

An offence from the Penal Code 1871, in the vocabulary a criminal-law student already uses:

```
statute 379 "Punishment for theft" {
    elements {
        /// decided by section 378
        actus_reus commits_theft := "commits theft" refers 378;
    }
    penalty any_of {
        imprisonment up to 3 years;
        fine;
    }
    test "theft made out under section 378" {
        given 378.dishonest_intention, 378.movable_property, 378.in_possession, 378.no_consent, 378.moves_property;
        expect made_out;
    }
}
```

From files like these Yuho gives you:

- **A check against the Act.** In a strict Act, `yuho check` locates every quotation, reports operative words nobody quoted, refuses a penalty figure the section does not state, refuses `all_of` where the section says "or", and follows every reference.
- **Penalties that are graded.** A `factor` such as a dwelling, a second conviction or trial on indictment selects the punishment and never changes whether the offence is made out.
- **Tests in the source.** A `test` states facts and the outcome you expect. A fact the test does not mention stays unknown, so the answer can be "undetermined".
- **The Act's own illustrations, run.** Give an `illustration` the facts it states and the outcome it reaches, and the check runs it against your encoding. An illustration the encoding decides differently is an error.
- **General exceptions.** A `general_exception` such as infancy or duress is weighed for every offence in its Act. Theft by a child of nine comes out excepted; murder under duress does not, because section 94 excludes murder.
- **More than one person.** A section can name the other people it speaks of (`roles`) and decide a condition on their facts: `"the act abetted is committed" refers offence of principal`. A test states each person's facts under their name. A child set to steal is excepted; on the same facts the person who set the child to it is liable, and is punished as for the theft.
- **An answer in three values.** Applies, does not apply or undetermined; for a duty, complied or breached; for an offence, liability and the penalty in words.
- **Questions, not forms.** `yuho ask` asks only for the facts that can still change the answer, in the Act's words, and stop when it is settled.
- **Practice for students.** [The practice page](https://gabrielongzm.com/yuho/#/practice) sets the Act's illustrations and story problems as exercises: mark which parts of the section the facts show, pick the outcome, then see how the rules decide it.
- **A site to learn and try it.** [The documentation and playground](https://gabrielongzm.com/yuho/) run the real compiler in your browser: type a `.yh` file beside a section's words and see the check, the illustrations and tests, plain English, the ladder and JSON as you type. Nothing you type leaves the page.
- **A stated meaning.** [The specification](./prototype/docs/specification.md) gives the grammar and the rules that decide a provision. The compiler is tested against both: the parser against the grammar on generated and damaged files, the evaluator against a second, plain implementation of the rules on the encoded Acts and on random ones.
- **Rules that reach each other.** A breach of a duty carries through to the regulator's powers; an offence carries through to the section that punishes it.
- **A ladder diagram.** `all_of` runs in series and `any_of` in parallel. Every box opens the words of the Act it quotes.
- **Other forms of the same rule.** `yuho transpile` writes a provision as plain English with the Act's words in quotation marks, as JSON, or as Mermaid.
- **Editor support.** A language server underlines a paraphrase as you type, shows the Act's words on hover, and jumps from `refers 378` to section 378.
- **Rules for AI agents.** An MCP server lets an agent search an Act, read a provision with its quoted words, decide a fact pattern one question at a time, and get a checklist of every offence a set of facts bears on with what each still needs. The agent says which facts a story states; the rules decide what follows.
- **Model drafting, human validation.** `yuho draft` has a model write a section, checks it, and sends the findings back until it passes. A passing draft is still unreviewed.

```mermaid
flowchart LR
    n_start["Section 23: Accuracy of personal data"]
    n_organisation["IF: An organisation"]
    n_data_collected["IF: personal data collected by or on<br/>behalf of the organisation"]
    n_likely_used_for_decision["IF: is likely to be used by the<br/>organisation to make a decision that<br/>affects the individual to whom the<br/>personal data relates"]
    n_likely_disclosed["IF: is likely to be disclosed by the<br/>organisation to another organisation"]
    n_make_reasonable_effort["MUST: must make a reasonable effort to<br/>ensure that personal data collected by or<br/>on behalf of the organisation is accurate<br/>and complete"]
    n_start --> n_organisation
    n_organisation --> n_data_collected
    n_data_collected --> n_likely_used_for_decision
    n_data_collected --> n_likely_disclosed
    n_likely_used_for_decision -->|"then"| n_make_reasonable_effort
    n_likely_disclosed -->|"then"| n_make_reasonable_effort
    classDef yes fill:#dcf5e3,stroke:#2f7d4f,stroke-width:2px
    classDef no fill:#fde2e1,stroke:#b3403a,stroke-width:2px
    classDef unknown fill:#f3f1ea,stroke:#8a8676,stroke-dasharray:4 3
    class n_organisation,n_data_collected,n_likely_disclosed yes
    class n_make_reasonable_effort no
    class n_likely_used_for_decision unknown
```

Green is established by the stated facts, red is not so, dashed is unknown. This is `yuho ladder` on the test above.

## Who it is for

- **Law students and their teachers.** Draft a section yourself: break it into its elements, exceptions and punishment, and test your reading against fact patterns. Or work the Act's own illustrations as exercises. In a strict Act the check stops you writing what the section does not say.
- **Lawyers and legal-tech builders.** Give facts and get every offence they bear on, which elements are met, which are missing and which defence is open, each step tied to the words of the Act. Use it as a checklist behind an intake form or an assistant, not as advice.
- **People who must apply an Act.** Answer a few questions and see which duty applies, whether it was kept, and what follows.
- **Developers and AI agents.** Use the encoded rules through the command line, JSON or MCP, instead of asking a model to read legislation unaided.

## Rationale

The law is innately complex.  

[Statutes](https://sso.agc.gov.sg/) are not always easy to understand, especially for incoming law students new to [legalese](https://www.merriam-webster.com/dictionary/legalese) and its [logical structure](https://law.stanford.edu/wp-content/uploads/2018/04/ILEI-Forms-of-Legal-Reasoning-2014.pdf).  

Criminal Law is often a [foundational module](https://law.smu.edu.sg/programmes/core-courses-description) most students take in their first year of law school. In particular, Singapore Criminal Law is nearly entirely statute-based, largely focusing on the [Penal Code](https://sso.agc.gov.sg/Act/PC1871).

Students are taught to break a provision into its conditions, its exceptions and what follows: for an offence, actus reus, mens rea, exceptions and punishment. `Yuho` makes that breakdown something you can write, check, run and draw. Because every rule is the Act's own words, a student reading an encoding is still reading the Act, and an encoding that says something the section does not say will not compile.

The Penal Code is where `Yuho` started. The same language encodes a regulatory Act, the Personal Data Protection Act, and a criminal statute of another country, the Theft Act 1968.

## Decide a fact pattern

An offence, and the section that punishes it:

```console
$ yuho trace library/penal_code/s378_theft/statute.yh --given dishonest_intention,movable_property,in_possession,no_consent,moves_property
yes     ALL OF (each is needed)
  yes     MENS REA dishonest_intention
  yes     CIRCUMSTANCE movable_property
  yes     CIRCUMSTANCE in_possession
  yes     CIRCUMSTANCE no_consent
  yes     ACTUS REUS moves_property
=> made out

Section 378 (Theft): made out
  Liability: liable
  Section 379 (Punishment for theft): made out
    Liability: liable
    Penalty: imprisonment for up to 3 years, or a fine, or both
```

A duty, and what its breach opens:

```console
$ yuho trace library/pdpa/s24_protection_of_personal_data/statute.yh --given organisation,has_data,protect_against_unauthorised_actions --without prevent_loss_of_storage
...
Section 24 (Protection of personal data): breached
  ...
  Section 48I(1) (Directions for non-compliance): undetermined
  Section 48J(1) (Commission may require a financial penalty): undetermined
  Still unknown: 48I(1).satisfied, 48J(1).satisfied, 48J(1).intentionally, ...
```

`yuho ask FILE.yh` asks for those facts one at a time.

"Liable" means the elements are met on the facts you state, with no exception raised. Yuho does not assess evidence, does not work out an amount, date or sentence, and is not legal advice.

## What the check catches

A paraphrase is refused, with the nearest wording the section does have:

```console
$ yuho check statute.yh
statute.yh:7:31: error NOT_IN_STATUTE: “must protect personal data by taking sensible steps” is not the wording of section 24. The statute has “must protect personal data”. Quote the section, and put your own explanation in a /// comment above the line.
```

| Finding | Meaning |
|---|---|
| `NOT_IN_STATUTE` | A quoted string is not the section's wording |
| `JOINED_OTHERWISE` | `all_of` over members the section joins with "or", or the reverse |
| `PENALTY_NOT_IN_SECTION`, `PENALTY_FIGURE` | A penalty on a section that states none, or a figure it does not mention |
| `REF_NAME`, `REF_BREACH`, `REF_CYCLE` | A reference to something the other provision lacks, or one that loops |
| `TEST_FAILED`, `TEST_NAME` | A test whose expected outcome the facts do not give, or that names nothing in the provision |
| `ILLUSTRATION_FAILED` | The section's own illustration reaches one outcome and the encoding another |
| `NOT_ENCODED` (warning) | Operative words of the section that nothing quotes |

**What it cannot catch.** The check proves the quotations, the figures, the references and the tests. It does not prove the structure. A proviso encoded as a separate exception, or a condition in the wrong group, quotes the Act perfectly and still passes. That is why a person has to read every encoding.

## Encoded Acts

Three Acts of different kinds, to show the language is not tied to one. The two Singapore Acts were saved from Singapore Statutes Online on 25 December 2026, the Theft Act from legislation.gov.uk. Every section passes the check.

| Act | Kind | Sections | Provisions | Tests in source | Illustrations run | Operative words quoted |
|---|---|---|---|---|---|---|
| [Penal Code 1871](./library/penal_code) | Offences, general exceptions, punishments. The whole Code | 523 | 617 | 2,250 | 269 of 283 | 85% |
| [Personal Data Protection Act 2012](./library/pdpa) | Duties, powers, offences | 18 | 60 | 157 | The sections have none | 62% |
| [Theft Act 1968](./library/uk_theft_act) (England and Wales) | Offences built on defined terms | 10 | 18 | 52 | The Act has none | 76% |

The Penal Code is in two parts, and they deserve different trust:

- **41 sections were drafted, read, run and audited.** `yuho draft` with Claude Sonnet drafted them; Claude read each against its text and corrected eleven; six Claude agents then audited them and the PDPA against Singapore case law and reports found by web search, and the fixes are applied. Among encodings that passed every check and were still wrong: duress without its proviso, consent excusing theft, robbery made out with no theft.
- **482 sections were drafted and checked, and nothing more.** Twenty Claude agents drafted the rest of the Code in batches. Each file passes the check and its own tests. None has been read against its section by anyone else. Treat them as first drafts: reading the first 41 found 11 that passed every check and were still wrong.

What drafting the whole Code showed about the language:

- **It needed seven additions, none tied to a section.** References joined by `and`; a reference to a named part alone (`refers part`); a link that decides nothing (`cites`); words quoted from another section (`from`); a punishment that is another section's (`refers` in a penalty); other people (`roles`, `refers … of role`), for liability that turns on what someone else did; and a one-way reference (`includes`), for words wider than the section they point at. Fifteen sections name another person, among them 34, 109, 149, 394, 396 and 410. Each was added because several unrelated sections needed it, and each is in the grammar, the specification and the random-Act tests.
- **The illustrations run.** 269 of the Code's 283 illustrations run against the encodings on every check, and all 269 agree. 134 run on the facts the illustration states alone; the others also need a fact it leaves unsaid, which sits apart on an `assume` line.
- **What it could not say** is listed under [limits in the specification](./prototype/docs/specification.md): several people in one role, a state of mind about one circumstance and not another, presumptions and the burden of proof, time, and a share of another punishment.

The PDPA and the Theft Act were drafted the same way and read by Claude. The Theft Act needed no change to the language.

**Limits.** The readers and auditors were Claude, not lawyers. No section has been reviewed by a qualified person, and the auditors read many judgments through summaries, so their paragraph references need checking. Only part of the PDPA and the Theft Act is encoded. Between 15% and 38% of each Act's operative words are quoted by nothing. The text may not be the law in force: check [Singapore Statutes Online](https://sso.agc.gov.sg/). See the notes for the [Penal Code](./library/penal_code/README.md) and the [PDPA](./library/pdpa/README.md).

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
| `yuho check FILE.yh` or `yuho check ACT_FOLDER` | Check by the language's rules, against the Act's text where there is one, and run the tests. `--strict` refuses wording that is not the Act's |
| `yuho test FILE.yh` | Run the tests and print each trace |
| `yuho trace FILE.yh --given a,b --without c` | Decide one fact pattern |
| `yuho ask FILE.yh` | Answer questions, then get the answer |
| `yuho ladder FILE.yh --output out.mmd` | Write the ladder diagram, its source map and a file the workbench opens |
| `yuho transpile FILE.yh --to english` | Write the provision as plain English, JSON (`--to json`), Mermaid (`--to mermaid`) or `.yh` in the standard layout (`--to yh`) |
| `yuho draft source.txt --section N --title T --output FILE.yh --proposer claude` | Have a model draft a section. This sends the text to the model |
| `yuho lsp` | Language server on stdio |
| `yuho mcp --library library` | MCP server on stdio |

Neovim 0.11 or later:

```lua
vim.filetype.add({ extension = { yh = "yuho" } })
vim.lsp.config("yuho", { cmd = { "uv", "run", "--project", "/path/to/yuho/prototype", "--locked", "--extra", "lsp", "yuho", "lsp" }, filetypes = { "yuho" }, root_markers = { "act.toml", "source.txt" } })
vim.lsp.enable("yuho")
```

An MCP client such as Claude Code:

```json
{ "mcpServers": { "yuho": { "command": "uv", "args": ["run", "--project", "/path/to/yuho/prototype", "--locked", "--extra", "mcp", "yuho", "mcp", "--library", "/path/to/yuho/library"] } } }
```

An agent calls `assess_facts` to see every offence a set of facts bears on, or `decide_section` to go through one: it asks the user the `next_question` it returns, and calls again with the answer until `settled` is true. An assistant with no MCP client can read [`llms.txt`](https://gabrielongzm.com/yuho/llms.txt) instead.

To encode another Act, see [adding an Act](./prototype/docs/language.md#adding-an-act).

## Reading English directly

Yuho also has an older compiler that reads statutory English without a `.yh` file, and a verifier that checks a model's reading of a passage against its words and labels what it cannot prove. The language's quotation check grew out of that work. See the [verifier](./prototype/docs/verifier.md) and the [architecture](./prototype/docs/architecture.md).

## Documentation

* [Language reference](./prototype/docs/language.md)
* Library notes: [Penal Code](./library/penal_code/README.md), [PDPA](./library/pdpa/README.md)
* [Checking a model's reading of English](./prototype/docs/verifier.md)
* [Workbench and operations](./prototype/docs/operations.md)

## Licence

Yuho's code and original documentation are under the [Apache License 2.0](./LICENSE). Statutory text is not covered by that grant: Singapore legislation is Singapore Government copyright, and the Theft Act 1968 is Crown copyright under the Open Government Licence v3.0. See [NOTICE](./NOTICE).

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
