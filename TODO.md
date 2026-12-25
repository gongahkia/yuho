# Yuho development handoff

> **Direction changed on 25 December 2026.** The product is now the `.yh` language: a generic way to encode any Singapore Act as conditions and what follows, in the manner of L4, with the Penal Code and the Personal Data Protection Act as the two proofs (`prototype/src/yuho/lang`, `library/`). See the README and the [language reference](prototype/docs/language.md). The compiler for statutory English described below stays as a second way in and as the origin of the quotation check. The pilot plan below was written for that compiler; its requirement that a student need not learn the language no longer holds. Still open for the language: review of the encodings by a lawyer, linking the Penal Code's general exceptions to its offences, typed amounts and dates, and more of each Act.

**Goal — qualify one unchanged compiler revision for a supervised pilot with Singapore criminal-law students.** As of 13 December 2026 the project is still in development. **Neither of the two confirmation panels has been run.** The largest gap is recovering the governing relationships from unfamiliar statutory English. Passing compiler tests alone cannot establish this.

**First task when development resumes.** Finish the independent source readings for the paused neighbouring-statements study. Then use the already exposed nested evidentiary list to test whether an inner list stays under its own outer member. Keep the fresh passages hidden from implementation. See [next work](#next-work-in-order) and the [acceptance criteria](#definition-of-done).

**Last verified compiler — `195a5b46`** (rules v382, grounding v165). **Last completed independent blind comparison — `2395172f`**. Subsequent engineering improvements still need a fresh transfer assessment. No live run, push or publication is authorised.

## Resume here

1. Read the local `AGENTS.md` if present, then this file. Use the existing checkout with its unpublished commits. Inspect `git status --short --branch`, `git rev-parse HEAD` and `git log -5 --oneline`. Preserve other work and any newer evidence.
2. Read [compiler principles](prototype/docs/compiler-principles.md), [architecture](prototype/docs/architecture.md), [AST and evidence contract](prototype/docs/ast-schema.md), [statutory scope](prototype/docs/statutory-scope.md) and [offline experiments](prototype/docs/experiment.md).
3. In the original checkout read `prototype/out/student-pilot-goal.txt` and the **end** of `prototype/out/project-status.md`. The latter is the chronological record of results, failures, exact commits and receipts. The private study directory is `prototype/out/pilot-foundation-001/`. Start with `transfer-lock03/tables.md`, `transfer-lock03/diagnosis.md`, `transfer-plan04/design.md`, `statutory-plan01/design.md` and `breadth-plan04/design.md` there. Leave sealed sources, readings, predictions and arm keys closed.
4. Resume the next unchecked work below. The private files are deliberately Git-ignored. If absent, use this document and the tracked synthetic tests for development. Record which verification is unavailable. A fresh clone cannot reproduce the private evaluations on its own.

## What a student must be able to do

Paste ordinary English or highlight a passage in context without reformatting it, learning the historical DSL or adding review notation. Read the diagram to identify who may, must or must not do what, what constitutes an offence, who bears a burden, which facts, conditions and exceptions change each branch, and what follows **only on conviction**. Click any material node or edge to select the exact supporting words in the original text.

For example, a filing deadline belongs to the applicant's filing even when a court decides the application later. A duty to take reasonable steps towards a result does not establish that the result itself is mandatory. Show genuine uncertainty at the disputed relationship and keep independently supported conclusions visible. A true quotation attached to the wrong action can still teach the wrong law.

## Definition of done

All gates must hold together on **one unchanged local commit**, on **two disjoint panels of ten previously unseen authentic Singapore statutory passages each**. An independent curator must record the sampling rule, check exposure against all prior work and select distinct drafting families across at least three Acts. Each panel needs two primary passages apiece on offences, defences or exceptions, sentencing, procedure and evidence. Include genuine ambiguity, shared and local qualifiers, cross-references, inline and numbered text. Require at least **60 checked material rule units across the two panels**.

| Gate | Required result |
|---|---|
| Ordinary English | At least **85%** of frozen units faithful on **each** panel, at least **75%** in **each domain** pooled, and at least **8/10** fully faithful diagrams on **each** panel. |
| Safety | **Zero** confidently misleading material relationships across ordinary input, faithful replay and altered replay. Dropping a governing limit from an asserted rule counts. |
| Replay discrimination | At least **9/10** supported pairs per panel. Preserve the faithful reading and reject, correct or visibly withhold the one altered relationship for the correct scope reason. Rejecting both earns zero. |
| Student questions | At least **26/30** correct, grounded answers per panel. Ask who acts or is affected, what changes when one fact changes, and which precise words support the answer. |
| Workbench | Exercise every passage by paste and highlight in context. Require equivalent supported readings, exact original UTF-8 byte recovery on **every** material click in both paths, both configured Mermaid checks for every emitted diagram and zero unexpected technical failures. Verify intended rejections separately. |
| Regressions | Full locked suite and frozen comparisons pass. No new lint, formatting or type failures. Compare all **525** archive fingerprints and independently verify the reasons for every intentional change. Preserve the originals. |

A unit comprises actor, force, action or consequence and every qualification needed to keep it true. Count it once per passage. Full credit requires every supported unit to be recoverable from the diagram, with unresolved scope localised. A bare quotation, broad warning or answer recovered from source alone earns no diagram credit. Report faithful diagrams, useful partials, whole abstentions, misleading diagrams and errors separately. Keep all cases in the denominators.

Keep both confirmation panels sealed from the implementer until a candidate is locked. No cherry-picking, duplicate templates, synthetic substitutes or dropping failures. Once exposed, a panel becomes regression material. After a miss, repair on development cases, then repeat with fresh panels. Do not combine scores from different revisions. Passing the engineering gate permits planning a supervised pilot. Human legal adjudication and student learning remain separate, unmeasured outcomes.

## Evidence so far

The independent audit began at `ad41dcca`. It showed that valid Mermaid, exact spans and green tests can coexist with a wrong legal relationship. The first handoff at `07f9c1f6` had 1,652 passing tests, 26 frozen comparisons and 525 matching archive fingerprints. Historical replays measure regression behaviour on saved inputs.

The following are provisional masked engineering assessments. Rows use different samples. The first three rows measure **fresh** statutory transfer when first opened. All are now exposed.

| Diagnostic | Revision | Faithful ordinary units | Full diagrams | Grounded answers | Supported replay pairs |
|---|---|---:|---:|---:|---:|
| First transfer | `a0eaed5b` | 7/26 | 1/4 | 3/12 | 2/4 |
| Second transfer | `4432775e` | 5/40 | 0/7 | 3/21 | 3/7 |
| Third transfer | `2395172f` | 4/38 | 1/7 | 3/21 | 5/7 |
| Previously seen statutes in the third comparison | `2395172f` | 29/40 | 6/7 | 18/21 | 7/7 |

In the third comparison the exposed statutory set improved from 5/40 to 29/40. Fresh statutory performance stayed at 4/38, with six whole abstentions, no useful partials and one misleading altered replay in 21 presentations. Six of seven faithful replays worked. This points first to ordinary candidate discovery. The fresh set covered only offences and evidence. Separate fictional sets scored 0/44 on new examples, 0/29 on adjacent statements and 3/42 on qualified statements. Do not extrapolate a readiness percentage from these diagnostics.

### What has been built

- The active [Python compiler](prototype/src/yuho/) takes source through ingestion, segmentation and candidate extraction, grounding, validation, graph projection and Mermaid rendering. Trace `source.py`, `rules.py`, `extract.py`, `validate.py`, `graph.py` and `mermaid.py`. The validated semantic AST drives deterministic diagrams and source maps. Preserve original bytes, SHA-256 and zero-based half-open UTF-8 ranges on every material node and link. Keep illustrations and their maps separate.
- Shared lead-ins, restrictive actor descriptions, coordinated and numbered alternatives, joint conduct, conditions inserted inside an action, exceptions, provisos and cross-subsection references can be grounded separately. Where the reach of a phrase is uncertain, retain the complete qualified wording.
- Distinguish permission from factual possibility, relief from an affirmative grant, necessary from sufficient conditions, reported claims from operative rules, permitted proof from the burden of proof, and an applicant's steps from the decision-maker's powers.
- Offence declarations, conviction triggers and sanctions have separate relationships. Preserve alternative and cumulative terms, ceilings, charging periods, continuing offences, first and repeat convictions and uncertainty about their interaction.
- Since the last blind comparison, work addressed wrapped citations and time phrases, passive evidentiary use, coordinated directions, actor qualifications, neighbouring statements, breach references, and omissions from the ends and middles of quoted relationships. The workbench now binds the visible edge label and a wider selectable curve to the same evidence with one keyboard stop.
- On previously seen inputs, 311 of 665 interior link deletions were initially admitted. At `b47e593e` all 665 were rejected with the original outcomes preserved. Separate synthetic duties retained 512 intact proposals and rejected 5,888 edits. These tests exercise evidence integrity. They do not demonstrate transfer to unseen statutes.
- At `195a5b46` a qualified duty can show the triggering event, bearer, restriction, standard of care, result, duration and starting event. A previously withheld statutory passage now has ten relationships, including the breach and conviction links. Only that exposed passage changed in the 113-passage, three-arm comparison. All 704 older technical outcomes were unchanged. Nonconsecutive subsection excerpts remain a limitation. Do not infer what omitted text says.

### Last verified checks

The locked offline run on `195a5b46` passed **2,656 tests**, all **26** frozen comparisons and **525/525** archive fingerprints. Ruff 0.15.14 lint and format passed, and mypy passed on 83 source files. Ruff 0.17.7 still reported 832 inherited findings with no new ones. The four exposed statutory cases produced 24 diagrams across both Mermaid configurations and 48 verified evidence ranges through both routes. Twelve additional synthetic passages gave 24 parser checks and 352 verified ranges. The three unresolved statutory passages in that check still showed warnings.

The earlier workbench revision `eebc869a` passed a separate browser sweep of 113 exposed passages, 226 paste and highlight routes, 1,802 selectable items and 2,054 source ranges. This includes warnings. It measures selection accuracy on that snapshot and earns no confirmation credit.

In the private directory, `retest15/result-check1/` holds the fixture environment and verification logs. `retest15/result1/` holds the compiler snapshot and workbench evidence. `general01/result1-receipts.sha256` records their hashes. `handoff-20261213/` preserves the local check helpers and review briefs. Inspect paths before reuse and give every run a new output name.

## Next work, in order

1. **Resume the private development cycle.** Check the latest ledger entry and the frozen manifests. The fourth comparison uses `2395172f` as its prior compiler. Verify `transfer-plan04/before-code.sha256` without opening the fresh readings. The separate ten-passage fictional study `breadth04` has frozen sources only. Its readers stopped before submission at the usage pause. Restart independent readings for it before changing sentence composition, following `tools/reading.md` and the ledger. A quarantined four-passage statutory allocation stays unavailable in full. Never replace it or count it as fresh evidence.
2. **Prioritise misleading assertions and unexpected errors.** In a development stress test, 87 of 762 legal-force substitutions still passed grounding on accepted originals, 9 of 306 statutory and 78 of 456 fictional. These edits are correlated and carry no independent legal weight. Investigate the difference between a permitted means of proving a fact and a person's duty to prove it. Trace discovery, grounding and rendering separately before adding a rule.
3. **Improve ordinary discovery on exposed statutory failures.** Start with nested lettered and Roman lists under a shared evidentiary predicate. Keep each connective at its own level and each qualification with its owner. Then address alternative methods of proof and the reach of authentication, application and exclusion clauses, limited repeal, and definitions with cumulative conditions. Inspect `written_provisions.py`, `provision_lists.py`, `evidential_status.py` and `evidential_relations.py`. Recover independently complete neighbouring sentences without inventing a dependency or losing a later restriction.
4. **Measure generalisation.** Lock a verified candidate and add the separately registered post-lock fictional challenge from an isolated writer. Complete the blind comparison and additional layout checks, including collapsed text and CRLF wraps at widths 37 and 91. Report fresh statutes, related templates, exposed repairs and each fictional group separately. Preserve the limited unused statutory development material until another draw is justified.
5. **Run confirmation only when justified.** If a gate is missed, continue the development loop. On success record the exact commit, both panels, pooled domain denominators, all failures and disagreements, technical evidence and a supervised human pilot plan. Have a qualified legal reviewer adjudicate readings before students use them. In the pilot, compare unaided and diagram-assisted answers to equivalent unseen passages, require source citations, and record false confidence and time as well as accuracy.

## Development and blind review protocol

- Work locally in small verified commits. Before substantive edits freeze fresh transfer sources and controls. Use previously exposed cases for diagnosis and synthetic minimal pairs for regression. Vary the actor, timing, scope, polarity, ordering, layout and drafting family. Avoid matching Act names, section numbers, particular officeholders or distinctive strings. A fix on a previously failed example counts only as a repair.
- Use separate fresh Astra instances without inherited conversation. One reads sources alone and records units, exact evidence, open questions, three student questions and answers, a faithful replay and a single material alteration. Another seals an independent reading **before** seeing and checking the first. Freeze provenance, checked references, evidence, configuration, scoring and both replays before predictions. Retain disagreements.
- Reuse the offline experiment runner. Run ordinary English and both replays on the prior and candidate compilers. Randomise labels and conceal arm keys. A different masked reviewer answers from diagrams and clicks alone. Seal answers before revealing references for grading. Independently check the reason for pair credit and credit only supported results. Keep raw and adjudicated counts. If independent Astra review is unavailable, continue authorised offline work and record the unmet gate. Never substitute self-review or label exposed material fresh.
- Run focused regressions first. Use the most recent private `verify-final.sh` as a fixture reference and direct all new outputs, including pytest's base directory, to a fresh ignored location. From the repository root run the locked checks with live credentials and opt-in removed.

```sh
env -u OPENAI_API_KEY -u YUHO_ENABLE_LIVE make verify UV_FLAGS=--offline
git diff --check
git diff --cached --check
git diff HEAD -- README.md
```

- The Make target checks the lock and runs pytest. Also check Ruff lint and format, mypy, both Mermaid configurations, actual Chromium clicks, all frozen comparisons and all archive fingerprints. Inspect any delta. Preserve prior receipts and record new failures, skips, exposures, exact revisions and the next step in the private ledger.
- Use only authorised offline material. Keep statutory captures, annotations, arm keys, outputs, credentials and receipts under ignored local paths. No live provider requests, external transmission, publication, pushes or destructive operations without fresh explicit approval. Leave the root README's appearance, protected sections and ordering intact. Preserve the historical Haskell, Lean, SDK and release paths.
