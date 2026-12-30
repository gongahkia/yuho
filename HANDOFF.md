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
| `TODO.md` | The older handoff, for the compiler that reads statutory English. Superseded for the language, but its rules on private material still hold |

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
uv run --locked --extra openai --extra lsp --extra mcp --with mypy --python 3.12 mypy src/yuho
```

```bash
env -u OPENAI_API_KEY -u YUHO_ENABLE_LIVE uv run --locked --extra openai --extra lsp --extra mcp --python 3.12 python -m pytest -q tests -p no:cacheprovider
```

```bash
.venv/bin/yuho check ../library/penal_code
```

- The full suite takes ten to sixteen minutes: run it in the background, and do not edit source, library or docs while it runs.
- Last full run, at `6af5d8f5`: 4,383 passed, 22 skipped.
- Site: `uv run --locked --python 3.12 python tools/build_site.py OUT` (OUT must not exist), then `node tools/site_smoke.mjs OUT`.
- A new heading in `language.md` must also be added to `GROUPS` and `EXAMPLES` in `tools/build_site.py`.

## Rules

- Commit, push and deploy only when the owner asks. A push to `main` runs CI and redeploys the site.
- `library/` holds statute text: Singapore Government copyright under the SSO terms, and Crown copyright under the Open Government Licence for the UK sections (`NOTICE`). A push republishes it; say so when asked to push.
- Singapore Statutes Online refuses automated requests. Do not work around that. Raw captures stay under the git-ignored `prototype/out/intake/`.
- No live model-provider calls without the owner's approval. The OpenAI adapter has never run live. Drafting so far used the local `claude` CLI and Claude Code subagents.
- Keep the site's content security policy strict: nothing inline, nothing from another origin.
- A change to the language goes through all of: parser, tree, evaluator, `tests/reference.py`, grammar, specification (with a law where one can be stated), formatter, English, JSON, ladder, language server, site, guide, drafting prompt.

## Open work, most important first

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
