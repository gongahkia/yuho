# Handoff prompt

Paste everything below the line into a new Claude Code session opened at the root of this repository. Written 29 December 2026 at commit `6af5d8f5`.

---

You are continuing work on Yuho in this repository. Read this, then verify it against the repository before acting: it is a snapshot.

## What Yuho is

A domain-specific language (`.yh`) providing a programmatic representation of Singapore Criminal Law: a section of a statute is written as conditions and what follows, with a compiler that checks a file against the language's own rules, runs the tests and illustrations written inside it, and decides a fact pattern as so, not so or unknown. Outputs: plain English, a ladder diagram, a trace, JSON, a language server and an MCP server.

Direction, set by the owner:

- Language design comes first. The Penal Code, the PDPA and the UK Theft Act sections are proof that the language is sufficient. Do not fit the language to one Act; a new construct must be general.
- L4 is a reference point, not a template. Criminal law may need a different model.
- The compiler runs the language's own logic. Matching the Act's words is an optional second layer.
- It is first for law students, to help them better understand statutes by drafting them as code. Lawyers and legal-tech builders come after. The teaching use comes first, then rules served to AI agents over MCP. Introductions use the owner's 2024 sentence above, in a plain voice, and do not lead with how much of the Penal Code is encoded.
- The owner is a law student and will vet legal accuracy. No section has been reviewed by a lawyer.

## Where things are

| Path | What |
|---|---|
| `prototype/src/yuho/lang/` | The language: `parse`, `tree`, `compile`, `evaluate`, `ground`, `english`, `export`, `ladder`, `fmt`, `lsp`, `mcp`, `draft`, `playground` |
| `prototype/docs/language.md` | The guide. The site's doc pages are built from it |
| `prototype/docs/specification.md` | Semantics, twelve laws, and section 7, what the language does not cover |
| `prototype/docs/yuho.ebnf` | The grammar, tested against the parser |
| `prototype/tests/reference.py` | A second, independent evaluator the real one is compared with on random Acts |
| `prototype/tests/test_semantics.py` | The laws, held on random Acts. About ten minutes |
| `prototype/site/`, `prototype/tools/build_site.py` | The static site: docs, playground, practice, examples. Python runs in the browser through Pyodide |
| `library/penal_code` | The whole Code: 523 sections, 617 provisions, 2,250 tests, 269 of 283 illustrations run |
| `library/pdpa` | 18 sections, 60 provisions, 157 tests |
| `library/uk_theft_act` | 10 sections, 52 tests. A generality test |
| `docs/README.md` | The index of every document: the language, rights notices, earlier editions |
| `prototype/src/yuho/` outside `lang/` | What the language uses: `source` and `diagnostics` (an Act's text), `graph` (a diagram's nodes), and `sso`, `layout`, `citations`, `archive` for `yuho import-sso` |

Each library folder has a README with its status and known faults. Read `library/penal_code/README.md` before touching the Code.

## The language in one screen

- A provision: `statute N "Title" { definitions{} roles{} conditions{} or elements{} effects{} factors{} penalty{} illustration… exception… test… }`, and `general_exception`.
- Elements use criminal-law words: `actus_reus`, `mens_rea`, `circumstance`, grouped by `all_of` and `any_of`.
- References: `refers N`, `refers not N`, `refers breach N`, `refers N.name`, `refers part N.name`, joined by `or` or by `and`. `cites N` links and decides nothing. `"words" from N` quotes another section.
- `includes` in place of `refers`: the reference can show the condition and never rules it out. For words wider than the section named, such as "act" in sections 34 and 109.
- Other people: `roles { principal := "words"; }`, `refers 378 of principal`, `refers offence of principal`. In a test: `given B as principal;`, `given B: 378.x;`, `expect B: 378 excepted;`.
- Penalties: `refers N;` for another section's punishment, `refers offence of ROLE;` for the punishment of the offence made out against that person.
- Tests live in the source: `given`, `without`, `assume`, `expect`.

## Commands

Run from `prototype/`.

```bash
uvx ruff@0.15.14 format src tests tools && uvx ruff@0.15.14 check src tests tools
```

```bash
uv run --locked --extra lsp --extra mcp --with mypy --python 3.12 mypy src/yuho
```

```bash
uv run --locked --extra lsp --extra mcp --python 3.12 python -m pytest -q tests -p no:cacheprovider
```

```bash
.venv/bin/yuho check ../library/penal_code
```

- The full suite takes about six minutes (`make verify` from the repository root runs it as CI does): run it in the background, and do not edit source, library or docs while it runs.
- Last full run, 30 December 2026, after the older compiler was removed: 1,753 passed, none skipped.
- Site: `uv run --locked --python 3.12 python tools/build_site.py OUT` (OUT must not exist), then `node tools/site_smoke.mjs OUT`.
- A new heading in `language.md` must also be added to `GROUPS` and `EXAMPLES` in `tools/build_site.py`.

## Rules

- Commit, push and deploy only when the owner asks. A push to `main` runs CI and redeploys the site.
- `library/` holds statute text: Singapore Government copyright under the SSO terms, and Crown copyright under the Open Government Licence for the UK sections (`NOTICE`). A push republishes it; say so when asked to push.
- Singapore Statutes Online refuses automated requests. Do not work around that. Raw captures stay under the git-ignored `prototype/out/intake/`.
- No live model-provider calls without the owner's approval. Drafting so far used the local `claude` CLI and Claude Code subagents.
- Private material (saved captures, review kits, evaluation sets, credentials) stays under the git-ignored `prototype/out/`.
- Keep the site's content security policy strict: nothing inline, nothing from another origin.
- A change to the language goes through all of: parser, tree, evaluator, `tests/reference.py`, grammar, specification (with a law where one can be stated), formatter, English, JSON, ladder, language server, site, guide, drafting prompt.

## Open work, most important first

   **The older compiler is gone (30 December 2026, the owner's decision).** The compiler that read statutory English, with its workbench, review notation, model-reading checks, about 100 test files and eight documents, was removed. Its last revision is `40083803` (https://github.com/gongahkia/yuho/tree/400838036add3d50c6dd38c0c8ae6018f4816a2c). `yuho ladder` no longer writes a workbench file. Still to consider: `source.py` is the only reason the site loads pydantic.

0. **What three outside reviews found (30 December 2026).** A language designer, a legal rules-as-code researcher and a first-time author each reviewed the language. Their wrong answers and silent passes are fixed and held by `prototype/tests/test_lang_review.py`. Four model questions were put to the owner and are open until they answer; do not decide them alone:
   - **Declaring an offence.** It is inferred (specification 4.6), so a definition written with `actus_reus` counts as one: abetting section 319 "hurt" is "abetting an offence". The proposal is a head keyword, `offence 378 "Theft" { … }`, and a scripted rewrite of the library.
   - **Stated against derived.** A condition with a reference can also be stated, and the statement wins. A test that does so against its reference is now an error (`TEST_CONTRADICTS`); `trace` and `ask` still accept it.
   - **Defences.** "Raised" depends on which fact was stated, a provision cannot give way to another ("except in the case provided for by section 334"), and justification, excuse and exemption are one construct.
   - **Burden and presumptions.** Unknown and unproved are the same value.
   **The owner's decision (30 December 2026): these four are parked and the language is scoped without them.** Specification section 7 lists each as not covered, and `prototype/docs/limits.md`, cited from the README, explains them for a reader who wants the reasons. Of the four the owner wants only the first, later: a separate `offence` keyword that need not carry a section number. Do not build any of them unasked.
   The smaller findings from the reviews are fixed: a `///` note is kept by the formatter wherever the language allows one (now also on a punishment and an illustration) and is an error anywhere else; each syntax mistake is reported once, without the errors that only follow from it, and nothing else is checked until the file reads; a mistake in `act.toml` is an `ACT_FILE` error in plain words; the language has a version (`LANGUAGE` in `tree.py`, `yuho --version`, `language` in the JSON and in `act.toml`); and the language server's hover, go-to-definition and completion read the syntax tree and tokens. Plain `//` comments are still not kept by the formatter, by design.
   One encoding to put right when the library is next touched: section 323 only quotes its exception ("except in the case provided for by section 323A or 334"), so it is reported made out on facts that make out section 334. Section 324 shows the form that works: a condition in the exception with `refers 334`.
   The owner chose a site design (candidates in git-ignored `prototype/out/site-variants/`; the chosen one is `8-combined.html`). It is applied to `prototype/site/` locally: a first page (section 378 beside its encoding, a case to try, the animated mascot) and the guide, playground, practice and examples pages restyled to match. The playground's Formatted tab is gone, its ladder is one line laid out as joined rungs, and its Mermaid tab draws the diagram with Mermaid 11.12.2 (MIT), which the build now bundles from a hash-pinned release. Not committed or deployed, so the live site still has the old look. At the owner's request the Singapore legislation acknowledgement (SSO Terms of Use, clause 13) is now on no page of the site: it was removed from the first page and then from the shared footer, along with the longer disclaimer. `NOTICE` and `prototype/docs/legislation-notice.md` still carry it. The first page keeps a one-sentence disclaimer; the other pages keep only the Theft Act's Open Government Licence line.
1. **The 482 unread drafts.** 41 sections were read and audited; reading them found 11 that passed their checks and were still wrong. The other 482 have only passed the check and their own tests. Known faults are listed in the library README: uneven style, `refers 410` where `cites` fits in sections 411, 413 and 414, a stale illustration in section 118, and new constructs used in only a few sections.
2. **Real use is not demonstrated.** The Practice page works on the live site (2,270 exercises, all from the Penal Code, because an exercise needs a story and the other Acts' tests have none); no user has tried it. Teaching first, the MCP server second.
3. **Language limits**, all in section 7 of the specification. The ones with a known shape:
   - A presumption on one condition inside a group. The only real new concept; deferred until a section needs it.
   - A reference to another Act. Needs an Act qualifier on `cites` and `from`.
   - Several people in one role, counting, a share of another punishment, a state of mind about one circumstance, time and order, the burden of proof.
4. **Not verified.**
   - The language server's completion after `includes`.
   - The site on a phone-sized screen.
   - In the playground a `from` quotation is compared with nothing, because the other section's text is not loaded there.
   - No draft has been made with the drafting prompt since `cites`, `from`, roles and `includes` were added to it.
5. **Small.** The ladder's penalty box puts quotation marks round a description that is not the Act's words.

## Start by

Running `git status -sb` and `git log --oneline -5`, reading the README and the three documents above, and asking the owner which of the open items to take.
