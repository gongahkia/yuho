# Semantic extraction foundation

`yuho extract` reads a UTF-8 selection and produces a validated semantic AST. Both `--extractor rules` and `--extractor replay` run offline. Ambiguity and unsupported text can be successful results. Invalid evidence, an invalid AST, or a provider error are failures and publish no artifact.

```sh
cd prototype
uv sync --locked --python 3.12
printf '%s\n' 'If a licence expires, the holder must return it.' |
  uv run --locked yuho extract - --extractor rules --output rule.json
uv run --locked yuho extract tests/fixtures/extraction/partial.txt \
  --extractor replay --response tests/fixtures/extraction/partial.proposal.json \
  --output partial.json
uv run --locked yuho inspect partial.json
uv run --locked yuho render rule.json --output rule.mmd
```

`.txt`, `.yh` and stdin use the same raw English pipeline. `--output` must name a new file. `extract` writes a semantic AST, using the version needed for its node kinds. The usual `validate`, `inspect`, and `render` commands work on it. Exit status 0 includes abstention. Exit status 1 indicates invalid extraction input or an invalid proposal. Exit status 2 indicates usage or file errors.

## Proposal boundary

`yuho.extract.Extractor.propose(selection)` returns an `ExtractionProposal`. `extract(source, extractor)` prepares the selection, invokes the extractor once, grounds the proposal and returns a `ValidatedArtifact`. `prepare_selection` exposes `s0` for the exact selection and up to 127 additional nonblank line slices when there are multiple lines. Lines preserve indentation and newline bytes. No rules infer a legal relationship just from those boundaries. There is no implicit surrounding document or resolved external content.

The serialized `yuho.extraction-proposal/v1` has a source SHA-256, root IDs, a flat node table and a flat link table. A node has `id`, `kind`, `evidence`, `value`, `reason`, `term`, and `meaning`. A link has `owner`, `to`, `role`, and `evidence`. Each evidence item has a `segment` and an exact `excerpt`. The schema requires all fields. Inapplicable scalar fields are `null` and inapplicable evidence arrays are empty. See the [partial replay example](../tests/fixtures/extraction/partial.proposal.json) and the exported `ExtractionProposal.model_json_schema()`.

The OpenAI wire format, `yuho.extraction-proposal/v2`, adds a top-level `evidence` table. Node and link evidence and definition term and meaning use zero-based indices into that table. List each exact segment and excerpt pair once and reuse its index when the same evidence serves multiple fields. The loader checks index bounds and expands the entries before grounding.

Rules emit `yuho.extraction-proposal/v3` for grouped sanctions. This uses the flat v1 format with the `sanction_group` node, its selection mode in `value`, and `sanction` links to its members. V4 adds the `temporal` node, its relation in `value`, and the `temporal_event` link to the time reference. Replay accepts v1 through v4.

Only statements and issues can be roots. Every other node has one containing parent. A `qualified` statement contains its target via `qualifies` and contains the exception via `modifier`. The exception's `exception_to` cross-link points to that same target and contributes no containing parent. A local `refers_to` cross-link can point to a test or statement. The canonical validator checks these constraints across the node and link tables.

Grounding finds exactly one match per excerpt in its chosen segment, verifies the recovered original bytes, and creates zero-based UTF-8 byte anchors. Choose a narrower segment or a longer excerpt when the phrase repeats. A changed source digest, unknown segment, invented quote, ambiguous occurrence, invalid link role or duplicate singleton link fails locally. Role mapping generates the existing typed AST fields, then T1 validates containment, reference targets, source digest, anchoring and the interpretation state. The proposal never becomes a second legal AST.

An additional extraction check looks for a short list of explicit qualification cues. For example, `unless` requires matching exception relationship evidence or a withheld region. A blanket node span cannot account for it. `provided that` can be supported by several roles and the check does not assign one. Grounding distinguishes inline `as if` and `or otherwise` expressions from standalone cues when a single atom, effect or definition meaning anchor covers the phrase and its following word. Grounding v3 also recognizes the noun in `on any subject to any public servant` with the same clause evidence. An `otherwise` inside an `unless` condition is covered only when the condition and the `unless` cue are cited on the same exception. An uncited expression still fails. When a partial result withholds a qualifier, it must cover its punctuation-delimited sentence, even across a newline. A sentence beginning with an explicit backward cue such as `This requirement` also requires withholding the preceding sentence when a qualifier in it is unresolved. These are conservative lexical checks. They can flag quoted words or tricky punctuation, and they cannot detect every missing or misattached condition.

Grounding v72 checks ownership in two bounded clause forms. The effect of a standalone rule about the basis of a decision or claim must retain its complete coordinated wording. For a supported list of alternative actions with a shared object and an explicit closing qualification, each asserted branch must cite that object and qualification from the same clause. The shared words can stay together in a whole quoted guard, appear on each alternative, or be stated once in a common conjunction. Parent label evidence and a matching phrase elsewhere in the selection do not substitute for branch evidence. A misattached or omitted part reports `EVIDENCE_SCOPE`. An issue can withhold the complete affected clause. The grammar leaves distinct action objects and unresolved attachment outside these checks.

Grounding v73 also checks supported lettered permission lists with a written `or`. A dedented closing condition qualifies every action, while a condition clearly written inside one paragraph stays on that paragraph. Every effect must cite the governing permission and its own action. A merged effect must retain the written choice, and its condition must apply to all represented actions. Rules v297 can emit one permission for a complete disjunctive list with a shared dedented guard. Flattening removes the indentation evidence for this form, and the rules path can withhold alternatives with separate guards.

Grounding v74 and rules v298 distinguish alternative tests for one effect from alternative actions. In a supported lettered `if either` clause, an opening common condition applies to both alternatives. A `while` condition written within one test applies to that test. Grounding checks both paths against the source occurrences. A bounded trailing `if` with mixed `and` and `or` and no grouping evidence is withheld, with the ambiguous test wording cited.

Grounding v75 and rules v299 recognize two duties with one opening trigger and an intervening, comma-delimited exception before the repeated modal. Each duty cites its own action. The second may inherit the actor's noun phrase, and the exception qualifies only the second duty. In a supported power followed by alternatives, grounding checks that the permission cites the approval, instrument, each option, the choice and any written common limits. A dedented closing phrase or a separate line after tab-delimited paragraph rows can establish a common limit. If the paste loses the layout that establishes scope, the bounded rule leaves the attachment open.

Grounding v76 also accepts the second duty's sentence-ending period in the effect and its incoming qualification evidence.

Grounding v77 and rules v300 can retain the first of two modal statements when punctuation establishes a separate, unresolved qualification for the second. A written condition on the first statement stays attached. The issue covers the second statement and its qualification, or the visible qualification alone if the consequent is missing. A closing qualifier that could reach both statements keeps both withheld. The check rejects a proposal that asserts the affected duty or narrows its warning to just the uncertain words while omitting the affected statement.

Grounding v78 and rules v301 also recognize a separate modal sentence that starts its own action and then ends with an incomplete qualification. The first sentence can retain its closing punctuation in evidence. A trailing approval on coordinated alternatives can remain unresolved, with both alternatives shown as quotes. The reading view also shows the stated consequence and disputed tests for a single bounded mixed-connective condition.

Rules v302 classifies an incomplete qualification as unsupported and leaves attachment ambiguity marked as ambiguous. When the whole pair is withheld, the reading view quotes the written connective alongside the two statements.

Rules v304 can recover independently supported statements in consecutive numbered subsections. It retains a written leading `subject to` as a qualification on its own statement and distinguishes a supported local target, an omitted target and a target that was supplied but withheld. When a whole clause or override must be withheld, its warning can show the exact cited words. An unresolved backward override withholds its affected duty, and an unresolved restriction on the whole section withholds the whole section. When a withheld clause cites a local duty and the written relationship could alter that duty, Yuho withholds the cited duty too. An explicit recall of a cited subject or a scoped definition of a term absent from the cited rule can leave that rule intact. Grounding v80 checks those partials and verifies qualification ownership. Numbered `uN` segments address the exact words of a subsection, including its label, when repeated wording needs disambiguation.

Rules v305 attaches express nonapplication and necessary conditions to each identified subsection. A separate permission to waive, suspend or postpone a rule stays a permission. Each eligible duty is qualified by a local reference to the entire permission, including its own condition. A bounded written pair such as “either duty” resolves only when the preceding two subsections supply distinct supported duties. Grounding v81 checks the destination, polarity, written instrument and condition. An older interpretation that already carries the necessary condition in each affected rule's mandatory guard remains valid.

Rules v306 reuses the bounded action recognizers inside complete numbered subsections. Two identical tests in separate subsections open their own occurrences. A restriction that designates a whole subsection reaches every supported action in its complete lettered list. Grounding v82 checks whether the text designates the whole group, a single duty or an unresolved description. A subsection citation with several possible destinations stays unresolved unless the wording establishes that relationship across the group.

Rules v307 keeps citations inside expressly reproduced wording as part of the action's exact source text. Grounding v83 rejects an operative reference whose evidence is wholly within such an inscription.

Rules v308 can retain source-supported siblings of an unresolved condition in a physically marked conjunctive list. Each retained action keeps its shared and local conditions. The unresolved paragraph opens its own source range. Grounding v84 checks the list's action, modal, condition and ownership against the same source boundaries. A potentially shared trailing proviso, unclear group choice or cross-duty action leaves the affected list withheld. Complete numbered excerpts can also preserve a separate rule where a mixed condition, a nonlimiting introduction or a downstream remedy has an independently bounded scope.

Rules v309 recognizes a bounded record action with a fronted event trigger, including “When the registrar returns the exhibit” and “Upon signing the receipt”. Physically separate paragraphs can yield a partial when each describes an independently scoped record action or a permission to release a copy whose criterion remains unresolved. Grounding v85 checks the trigger, legal force and evidence boundaries before any retained rule appears.

The same version can isolate a visibly clipped final document action in a physical conjunctive list. The preceding branches keep their common trigger, and the final issue opens the original incomplete text. A clipped qualification or a branch that could change the earlier duties leaves the affected scope withheld.

Rules v310 recognizes the written duty, prohibition, or permission separately
from its action and time reference. For example, “Where an order is made, notice
must be served before the hearing” attaches the making of the order to the rule
as a trigger, and the hearing to the service duty as a time limit. The source
does not name a server. The parser can also read an initial or interrupted time
phrase and certain final phrases whose attachment is clear. It preserves terms
such as “working days” and the written boundary, leaving calendar computation
and uncertain attachment open. Grounding v86 checks the force, role and exact
evidence of recognized frames. Distinct sentence or subsection segments keep
repeated wording anchored to its own occurrence.

Rules v311 also accepts a spelled-out duration, a written “is legally bound
to” duty, and bounded action complements before a trailing deadline. For example, in
“The clerk must send the stamped notice to the court within forty-eight hours
after service”, the recipient stays inside the action. A trailing phrase next
to “the notice filed with the court” may instead describe which notice is
meant. Grounding v87 uses the same attachment checks before accepting the
typed timing.

Rules v312 and grounding v88 distinguish bounded statements of possible
physical causation from discretionary power. A sensor that “may distort the
record” describes a possible state of affairs. An officer who “may delay the
transfer” can express a permission. Either can sit beside an independent
duty, retaining its own wording and modality.

Rules v313 and grounding v89 apply a stricter check to ordinary active
“may” sentences. An independently bounded clause can carry a warning when
its bearer or predicate leaves possibility and discretion unresolved.
Specialized constructions still use their written scope, discretion or
procedural cues.

Rules v314 looks for separate operative actions before assigning their
conditions and deadlines. In a bounded procedural handoff, the wording that
designates the decision-maker supplies the bearer of the second action. The
second action points back to the written proceeding and keeps its own timing.
For example, a filing window stays on the appellant's permission. It does not
become a deadline for the tribunal. Grounding v90 checks the separate effects
and their relationship. The existing AST and source-map formats carry the
result.

Punctuation can bound another expressly stated action with its own leading
condition. If that condition has an unresolved mix of conjunction and
disjunction, the bounded warning can sit beside an independently supported
first action. A potentially shared lead-in or trailing limit stays unresolved.
Quoted modals and material that merely restricts the identity of a bearer do
not open another rule simply because they contain a modal.

Rules v315 also recognizes bounded recipient handoffs. A transfer can identify
the bearer of a following duty when the supplementary wording ties it to that
transfer. For example, the clause after “deliver the packet to the clerk” can
impose a separate action on the clerk before opening that packet. An integrated
relative needs explicit linking wording such as “thereupon”. An independent
sentence that may express perception or factual possibility can also remain
unresolved beside its own separately stated duty. Grounding v91 checks both
the retained action and the limits of the uncertain wording.

Rules v316 recover certain single operative clauses whose legal force and
boundary are established even when their wording includes a written
instrument, a descriptive relative, an authorized causative action or a
declaration of evidentiary effect. For example, “may, by written notice,
require the holder to furnish documents that may be prescribed” gives the
written issuer one power. The instrument and the limitation on documents
remain on that effect. A written exception can govern a single passive
prohibition. Grounding v92 checks the full consequence and its governing
relationship, including the evidence shown when a reader opens a link.

Rules v317 also read bounded written conditions in the opening, within
the modal clause or after an express applicability phrase. When an action
requires both an opening condition and a separately written request, the
diagram shows both. A leading exception qualifies the main rule. Explicit
declarations can also name a procedure, state the application of a
provision or withdraw an existing rule. Grounding v93 checks that each
written condition remains attached to the complete operative effect.

Rules v318 recover some single operative concessions and timed appeals.
Grounding v94 checks that `even if` stays with the wording it qualifies, that
an interrupted time phrase within a presumption stays on the presumed fact,
and that both alternatives in a supported opening condition reach its
consequence. A timed written appeal keeps its destination, form and receipt
event. A replay can still leave material wording inside an effect label when
the relationship is clear from the full quotation. The
[paired scope evaluation](statutory-scope.md) records the supported forms and
the gaps that remain.

Rules v319 recognizes a bounded shared qualification over express alternatives
in a leading or trailing condition. This includes `and either` and a written
justification that introduces lettered grounds. A continuing state can be the
shared test, and a lettered route can require two separately stated facts.
The graph shows the shared qualification and the `ANY` group under one
`ALL` test. Grounding v95 checks the qualification on each path to the same
consequence and confines a branch-specific qualification to its own path.
For example, a date within the wording of the first ground stays on that
ground. A condition link may cite the complete local clause or cite its
component tests separately. Grounding checks the written conditional cue when
verifying those paths against the source. If the list or the scope
of an unmarked time phrase is unresolved, the affected clause can be
withheld.

For a bounded modal rule governed by a decision-maker’s assessment, `match_judgment` keeps the holder, the written standard and its complete proposition in one quoted condition. For example, “the board may reopen the hearing if the panel believes that the notice has expired or the copy is missing” shows who may act and whose belief governs that power. The alternatives remain in the quoted proposition. Grounding checks the condition and consequence at their source positions. Removing the panel from one route, or putting separate beliefs on two routes, changes this representation. A separately delimited interruption on the operative action keeps its own condition. Unsettled boundaries can yield a source-linked warning.

Grounding also checks local ownership when other wording in the passage falls outside a complete sentence template. In “a person who, without consent, marks or removes a record”, both routes require the absence of consent. In “a person who marks or, without consent, removes a record”, only removal carries that qualification. The checker follows the actual condition tree to each consequence. It accepts a complete quotation of the conduct or a supported decomposition, and checks the evidence on the owning links. A separate statement, exception or time limit cannot borrow the qualification from that occurrence.

For a supported assessment or defence, grounding identifies the governing consequence, who assesses or proves the proposition, any written proof standard, the connective between premises, and any separately delimited prerequisite. A proposal that quotes every premise can still fail if it makes either of two required premises sufficient. An issue can cover a relationship the compiler cannot establish. These checks operate on bounded source constructions. A successful replay establishes only the relationships the verifier recognized.

Rules v349 and grounding v127 can place a standalone defence under the complete proof required of the person charged. A prosecution limit stays on the defence. A charge identifying the person stays with that person's proof, including any express requirement to satisfy the court. For example, proving that a keeper did not see and could not reasonably have seen a notice requires both facts. The diagram keeps the shared object inside one quoted test. A replay can also quote the complete defence in one statement.

Rules v350 and grounding v128 keep a conditional application or appeal with its complete trigger. For example, if refusal or failure to return a book allows a clerk to apply for a summons, either trigger can support the application. The permission belongs to the clerk. The reading view links the requested relief to that permission without asserting that the judge must issue the summons. It can also show a written filing method or the terms of an appeal. An additional action that could belong to the applicant stays in the complete quotation. A question or report about permission can remain a statement with its speaker. Grounding checks the complete condition and permission on both the nodes and their links.

Grounding v129 checks for omitted wording between excerpts of a test or consequence. For instance, a proposal might skip “other than sealed records” even though the parent conditional quotes the entire sentence. In simple claims the diagnostic identifies the affected role and skipped UTF-8 byte range. Other operative leaves and verified sentencing lists have separate checks for the ownership of interrupted wording. An omission at the beginning or end of a single quotation needs its own boundary check.

Rules v351 and grounding v130 use a common reading of complete propositions for supported lists. If one document condition governs both a presumption and admissibility, each consequence keeps that condition, its legal force and its own limits. A purpose attached to admissibility must survive on the consequence and its link. An exception identifying a particular paragraph can point to just that alternative. A reported duty remains within its enclosing report.

The reading view uses these roles only when the validated roots and their evidence match the same source derivation. For a list with a disputed final qualification, the view can retain the complete list and flag the words whose reach is uncertain. A local question does not choose a reading. Ordinary conditions, state, permission and obligation nodes remain in the existing semantic AST. The reader can inspect both the native graph and the more detailed reading view.

Rules v352 and grounding v131 trace the same qualified actor through an offence declaration and its conviction penalty. For example, if a default makes an association and each officer in default guilty, both the guilt and liability branches must retain the officer restriction on their nodes and links. A qualification under a nested “each of the following” stays on its own class. A condition on the offence can be carried by the preceding declaration when a separate liability names the same actor and cites conviction. The reading view links that liability to the declaration through the written conviction trigger.

A single duty following a list of subjects can govern each identified class. A separate obligation to comply with an earlier subsection can identify both that subsection and an express variation. The reading view also distinguishes an exception to a disqualification, the events that end it and a later offence of acting while disqualified.

Rules v353 and grounding v132 can separate two kinds of evidentiary permission. A party allowed to show a fact about an order must retain both written qualifications on that order. The diagram presents the available showings without deciding that any of them is true. Where disclosure requires permission and the decision maker has a separate discretion to grant or withhold it, the restriction stays on disclosure and any express control stays on the discretion.

Rules v354 and grounding v133 distinguish an inspection duty, a permission to request a copy and the duty to send the requested copy. A dispatch deadline, any alternative period and its starting event belong to dispatch. Where an offence cites that period, a click on the link shows the time reference and the destination is the unique time limit in the named subsection. If the text gives a power to close the same register without settling inspection during a closure, the question links to both statements.

Rules v355 and grounding v134 keep parallel liabilities under the written conduct that triggers both. For example, an unlawful payment may create both an offence and a debt to creditors. Only the criminal penalty is linked through conviction. A limit on the amount owed and a right of recovery belong to the creditor branch. A further right to seek contribution retains its triggering event and the qualifications on the other person.

Rules v356 and grounding v135 bind a time limit before the comma in a procedural trigger to the initiating event. A timely application can give the registrar power to extend a period. Attaching the applicant’s deadline to the registrar's decision changes the rule even when the two quotations together still cover every word. For supported consecutive sentences Yuho checks the trigger and the response in each statement and can preserve a separate rule about the effect of a pending application.

Rules v357 and grounding v136 distinguish the fact a court may presume from a neighbouring fact about which it must make no presumption. A single permissive effect cannot cover both. A separate use of a presumption retains any purpose limit. For a statement already proved, a hypothetical test of what could have been proved can limit both purposes for which evidence is permitted. The hypothetical stays with the scope of proof instead of becoming a second factual trigger.

Rules v358 and grounding v137 keep necessary conditions on jurisdiction separate from an independent clerical duty. A report can mention a possible power without conferring it. A later sentence can attach a sanction to a preceding offence where the written conviction reference and the stated bearer agree. Both the qualified conduct and any ban on combining sanctions stay visible.

Rules v359 and grounding v138 preserve a prohibition and the exception attached to it, including a limited power to compel disclosure if the exception applies. A local definition can show alternative meanings with the provisions they govern. A sentencing bar can be subject to the court’s stated assessment. That condition alone does not prescribe a sentence.

Rules v360 and grounding v139 separate permission to make an order from the obligation to serve it. A time limit and an exception for a contrary direction stay with service. The diagram asks how far that direction can reach when the text does not settle the question. A recovery power can also identify an additional method and preserve the limits on each object of recovery.

Rules v361 and grounding v140 distinguish a document's stated characteristics from the
facts a court must presume about it. A final description after coordinated
authorities can have uncertain reach. A negative evidentiary rule keeps
its alternative exceptions without implying a positive entitlement.

Rules v362 and grounding v141 also accept an undivided offence condition when the
whole coordinated subject, relative wording, declaration and links agree.
The source still leaves the earlier roles in doubt. Both the ordinary input
and that proposal retain the final role and its qualification in a local
ambiguity, with no inferred separate routes to guilt. A parent quotation
cannot make up for an actor missing from the condition or its link.

Rules v363 and grounding v142 read each modal after a common actor and an explicit
conjunctive list. The purpose or condition governs every item. A shared
actor does not make a discretionary step mandatory. When a separate
conviction liability precedes the list, the later decision test belongs
only to those additional measures.

Rules v364 and grounding v143 locate the main predicate after a complete lettered list.
A decision test between a modal and its action remains with that power.
Where the list supplies conduct for an offence, the verdict and liability
on conviction follow the listed alternatives. An adverb on the earlier
acts need not determine the mental element for participation. A definition
limited by a numbered subsection links to its controlling provision when
the passage supplies one unique target.

Rules v365 and grounding v144 distinguish a filing deadline, a later dispatch deadline and
a receipt condition in a sequence of procedural steps. An inserted
application, purpose or assessment stays on the indicated decision.
An expressly lawful response under an earlier subsection retains that
dependency. A report about a named decision maker can omit “that” without
giving the reported act legal force.

Grounding v145 checks omissions in repeated wording and at sentence boundaries.
A full quotation on one branch cannot fill a hole inside a second copy of
the lead. Where a single simple assertion owns a sentence, a fronted limit
cannot disappear before the effect. A leading test must reach its closing
comma and a trailing test must reach the end of the sentence. The diagnostic
identifies the missing words and their byte range. Multi-branch sentences,
separately verified sanctions and illustrations retain their own scope checks.

Rules v366 and grounding v146 use the same consecutive subsection labels,
including inserted letters, for physical, mixed and inline text. Full stops
can establish a new subsection after a line wrap. A line break inside a
citation cannot. A partial series of line starts cannot swallow an additional
inline label. A soft wrap within a numbered action, a prohibition or a
participation clause preserves its evidence, including a question about
the reach of a mental requirement. Blank lines and layout that establishes
scope still need separate treatment.

Rules v367 and grounding v147 separate what counts as evidence from what
it can establish, the basis for a required or prohibited inference, and the
extent left for a decision maker to assess. A common scope can reach each
independently stated proof rule in a conjunctive list. A relative description
stays with its subject. An evidentiary statement inside a report or in the
description of an abolished rule supplies no independent rule of proof.

A presumption about an attribute keeps the attribute apart from the objects
it concerns. A final condition expressly referring to the former or latter
object follows that reference. With two parallel objects and no clear target,
the diagram asks whether the condition on the last also reaches the first.

Rules v368 and grounding v148 identify an express application, exclusion,
saving or change of legal status. A restriction on the application of another
subsection can point to the statement it limits. A final exception can qualify
a presumption or a permission, while an express concession preserves the
statement. The restricted rule and the unaffected rule retain their own words.
An applicant applying to a court does not establish the scope of a provision.
An incomplete condition cannot support this reading.

Rules v369 and grounding v149 use the existing modal analysis for orders with distinct guards.
A direct conviction condition can govern an order. A later order can
be additional when it repeats the deciding authority and identifies
a prior conviction of the same person for that offence. Keep the prior
conviction window, exceptions and decisions about relief local to their
orders. A reference to the same person alone leaves inheritance of the
conviction condition open. An assessment can include a counterfactual
consequence without creating an otherwise branch. Keep embedded
questions and qualifications of an ordered action intact.

Rules v370 keep a closing qualification separate from the last member
of a lettered list where its attachment is open. The reading view shows
the options and a question on the disputed words. A phrase naming a
particular item can place the qualification there. Express distribution
across the list must agree with its length. Preserve the full wording
when punctuation inside the qualification leaves the boundary unclear.
This changes the displayed roles of an already verified proposition.

Grounding v150 checks the end of a lone consequence and the words
between a single condition and its consequence, in either order.
The two quotations must account for the wording even when their
parent cites the entire sentence. A link citing a shortened prefix
of the corresponding assertion must keep its material limit.
A connective can still support its own link. A separate withheld
sentence does not excuse an omission within an asserted rule.

Rules v371 and grounding v151 distinguish a requirement to prove a fact,
a permitted means of proof and the assignment of the burden. A passive
requirement can leave the proponent unnamed. A stated purpose stays with
the evidence, and alternative circumstances of making a statement open
their own words. A report about proof or a possibility of proving a
conjecture supplies no independent permission. When a relative clause
could limit either or both of two excluded categories, the question
opens the disputed clause.

Rules v372 and grounding v152 can keep a bounded description beside
independently supported rules. The diagram shows the description with
its legal effect unresolved. Each occurrence opens its own source range.
A replay may leave out that context or state it in full. The force and
evidence checks on neighbouring claims still apply. A possible restriction
or a cited subsection needs its own reading. An offence and its matching
conviction sentence can remain linked when another sentence precedes or
follows the pair. The link requires adjacency and the same bearer.

Rules v373 and grounding v153 trace references such as “the preceding
duties” to earlier statements of the specified kind. A suspension can
reach two duties on opposite sides of an independent permission. A
condition on the suspension stays on that change. The subject and
operative words support each link. If the class or number of targets
cannot be resolved, the diagram asks which earlier rules are affected.
A restriction on liability can leave the underlying duty in place.
Withholding a limit alone cannot justify presenting an affected duty
without it.

Rules v374 and grounding v154 distinguish the relevance or admissibility
of a qualified subject from a power to act. A common participle can
govern two phrases introduced by the same preposition. The diagram keeps
the written connective and each phrase's own qualifications. A closing
subject matter restriction with uncertain reach opens its own question.
Express wording such as “in either case” links it to both. When the
governing participle is unclear, the subject stays together.

Rules v375 and grounding v155 check the force of a fully quoted effect
even when a neighbouring sentence has no complete reading. Each effect
needs its own words for the duty, permission, prohibition or declaration.
A conflict can rule out a proposal. Agreement alone cannot establish its
scope. The words an officer is required to record stay under the duty to
record them. A report that the officer has that duty can instead show
the speaker and the reported words. A declaration of immunity or
liability retains its status when negated. An exception to that
declaration has its own link.

Rules v376 and grounding v156 preserve line breaks inside a citation,
timing event or reported statement. A citation that qualifies a condition stays
with that condition. A power described in a report stays inside the
report. The citation still needs a complete provision identifier.

Rules v377 and grounding v158 identify the subject after a leading
setting. In “Before a tribunal, no copy may be admitted as evidence
of payment”, the tribunal supplies the setting. The prohibition
concerns admission of the copy for that evidential use. A time limit
such as “before the hearing” can still qualify an action. A quantity
such as “no more than three” requires its own reading.

Rules v378 and grounding v159 retain a joint statement when the two
actions have different legal force. The diagram exposes each actor,
force and action under the written “and” or “or”. “Need not” imposes
no duty to take that action. A time limit on the second action may
also govern the first.
That uncertainty points to the connector and the time limit. A phrase
like “a form filed before noon” stays together when the time could
describe the filing.

Rules v379 and grounding v160 separate an offender's qualifications
from the following list of acts. Repetition of “who” or of the same
opening phrase can mark distinct circumstances. The diagram asks
which acts they govern and points to a later limit whose reach is
unclear. A noun in a list such as “a log, report or file” need not
introduce a reported statement. The complete qualifications must still
be present wherever the offence or its conviction penalty cites the
offender.

Rules v380 and grounding v161 recognise direct instructions such as
“the registrar is to sign the form”. A condition on that instruction
stays with the act. “Is not required to” lifts a duty, while “is not
permitted to” prohibits the act. Purpose statements and predictions
can contain the same introductory words. The check looks for an
actor and an action before giving those words legal force. A replay
cannot supply a duty or permission for a recognised statement of fact
even when the neighbouring sentence remains unresolved.

Grounding v162 checks related claims in a single sentence even if a
different sentence is unresolved. The same check covers the complete
terms and their links. A request and the resulting dispatch duty can
resolve an apparent conflict about a deadline only when the verified
sentence and all its governing claims match. A successful local check
leaves the rest of the passage subject to the other scope checks.

Rules v381 and grounding v163 distinguish a declaration joined to a
conviction penalty from a penalty stated on its own. An actor description
cannot end with the conjunction joining those consequences. When the
offender expressly breaches a cited subsection, a link can point to
its single duty or prohibition. The duty to respond to a request may
be that target even when the subsection opens with permission to ask.

Grounding v164 also checks the middle of an incoming conditional link.
When the link quotes a test or outcome on either side of a gap within
one continuous excerpt, it must preserve the intervening words. An
inserted test can account for the gap between its own actor and action.
Evidence for a connective alone can still point to a complete test.

Rules v382 and grounding v165 separate a duty to secure a result from
a duty to take steps towards it. A restriction on the person bound stays
with that person. A period and its starting event can qualify a single
required state. When several actions compete for a period, the result
keeps its complete wording and the diagram can ask which actions the
period governs. A named duty can also be the target of a breach link.

### Evidence for the enclosing assertion

Grounding v157 checks the end of the last condition or consequence in
a sentence, even when several rules share it. A complete parent quotation
cannot supply a missing limit on that node or a shortened copy on its
link. For example, an alternative remedy at the end of the sentence
must survive even if the remedies share an actor named much earlier.

An effect can quote exact words without establishing that the source asserts them as a legal rule. For supported forms, grounding checks the enclosing assertion and legal force. A notice that must state that an officer may enter supports a requirement about the notice. The permission inside it can remain in the quoted requirement. A clipped proposal that promotes the permission fails with `EVIDENCE_ASSERTION`.

The same source check lets an ordinary selection retain some complete quoted rules, including attributed statements and offence conditions. A supported leading condition may be quoted on its owning link while the authority and its limits stay on the consequence. The compiler separately checks any proposed split of that condition.

For bounded modal clauses with an exception, grounding checks the base effect's force and verifies that the exception points to that effect. The condition and its link must preserve the complete written test. An exception to a prohibition supplies relief from that prohibition. An express `only if` remains a necessary condition. The effect can be presented with an exception for failure of that condition.

For a consent or warrant exception, the condition link may cite the opening `with` or `under` from that occurrence. The condition node must still expose the whole authority, including its source, purpose and any written limits. A citation on the link cannot supply a missing decision-maker or other substantive words on the node.

For a bounded prohibition written as “must not act without consent”, the consent is the exception condition. The `without` link attaches it to the prohibition. A stated choice of authorizers or instruments can stay in one exact quotation. The diagram keeps the restriction and its relief on the same action.

Grounding also recognizes bounded passive drafting such as “no proceeding is to be commenced” or “a notice is to be served”. The first is a prohibition and the second is a requirement. Extraction and replay use the same force check for the action governed by an exception. Completed acts and stated admissibility keep their descriptive or declarative force. A passive clause supplies an actor only where the source names one.

Rules v329 and grounding v106 check the operative predicate and its force before resolving an explicit exception or necessary condition. A complete proof requirement or a bounded compound test may stay in one exact quotation attached to the effect. Checking the whole quotation preserves its proof operator and wording. It takes separate evidence to assert its internal branches. If the compiler cannot verify the governing qualification, it marks the affected clause as ambiguous. A neighboring rule can remain visible when the full selection is accounted for and the clauses are independently supported.

Rules v330 and grounding v107 also recognize a compound test arm by its written subject, finite transitive predicate and overt object. An incomplete arm or a mixture of connectives can still leave the qualification unresolved. The diagram quotes the complete test and leaves its internal logical structure unexpanded.

Rules v331 and grounding v108 recognize qualified authority from a written grant or a bounded procedural act with its legal object. This shares the force check between the fronted trigger and trailing qualification paths. The bearer, action, express grant and complete condition stay in the evidence. A clause that clearly describes an unintentional event under a fronted condition can remain a statement. The presence of a condition alone supplies no evidence that an unfamiliar action is authorized.

Rules v332 and grounding v109 treat a comma inside a bounded nominal series as part of the condition or action. A fronted series with a shared finite predicate remains one complete quoted condition on its operative rule. This also preserves a nominal object series in the action. Separate subordinated clauses and mixed connectives still require their own scope evidence.

Rules v333 and grounding v110 use the same finite transitive test grammar for fronted clauses and for arms of a trailing compound condition. The presence of a written subject and an overt object can establish the clause shape even when the predicate has no dedicated rule. Exact condition evidence and legal-force checks still apply.

Rules v334 and grounding v111 recognize a bounded condition that turns on an identified report or assessment, or on the requirements or applicability of a cited provision. The condition must keep the whole attribution or dependency on the effect it governs. The operative force belongs to the outer effect. Quoted text stays in the condition, including any apparent modals or connective words inside it. Cited requirements remain in a condition with a reference to their source. A written subject-to relation remains a modifier, and a citation that merely identifies the authority for an act remains a mention. Yuho leaves absent provisions unresolved.

Rules v335 and grounding v112 share the reporting vocabulary between those condition checks and quotation handling. A bounded article, regulation, rule or paragraph can remain an unresolved reference where the source expresses a dependency. A reported condition and a separate, fully bounded neighboring duty can be recovered in the same diagram, with distinct force and source evidence on each rule.

Rules v336 and grounding v113 let the edge cite the whole reported or cited test without repeating its introducer. The source-side check verifies the omitted connector and its relationship before accepting the complete test on that edge.

Rules v337 and grounding v114 preserve bounded citation contexts. A fronted “for the purposes of” phrase limits the effect using the cited provision. A clear “under” phrase remains on the action or triggering event it qualifies. The diagram can label those links from their complete written evidence. A replay can also preserve the qualification by quoting it on its verified owner. Recognizing the citation alone does not establish the legal force of its host clause. A condition that explicitly requires compliance still guards the rule and a written subject-to relation stays a modifier. A citation inside an ordinary object retains its written context without being promoted to a qualifier.

Rules v338 and grounding v115 verify the bearer, force and written action of bounded grants to make or amend legal instruments and statements of liability on conviction to a single fine. A written office description or more than one bearer can belong to the same grant. A modal within the subject matter of the instrument stays inside the complete action wording. Where that wording could contain a separate predicate or structured qualification, the established scope passes continue to handle it. Grounding checks the verified parts at their source occurrence and a replay can quote the complete proposition.

Rules v339 and grounding v116 use the same evidence check for a bounded instruction to reproduce exact words and for a single fine whose amount is written in words. An inscription can include a placement after the literal. The placement and literal stay on the action, and a modal inside those words cannot determine the action's legal force. Written monetary amounts stay in the evidence as written.

Rules v340 and grounding v117 read complete, bounded sentencing clauses in parts. The convicted bearer or restricted class and the written conviction cue form the condition. The punishment or liability predicate supplies the force. Each fine or term of imprisonment retains its own limits. A proved conjunction, alternative or express option of both can use the existing sanction group. Grounding checks the conviction and the complete sanctions on their nodes and owning links. A faithful quotation of the whole sentence is also valid. Per-clause evidence addresses beginning with `z` distinguish repeated sanction wording across independently readable sentences.

Rules v341 and grounding v119 handle a joined offence declaration and conviction sanction as separate propositions when the clause supplies both. The conduct remains with the offence declaration. Conviction governs sentencing, including when the liability wording quotes both propositions. When a replay gives an exact conviction condition and both complete propositions, grounding can attach the shared bearer from the source sentence. A per-day fine for non-compliance retains its rate and duration wording on the fine alternative. A sanction group with a written liability predicate identifies liability in its diagram label.

Rules v342 and grounding v120 separate a base liability from a further daily fine. The further fine inherits the proved bearer and common conviction condition and keeps its own continuing-offence condition and complete charging period. The base retains its own penalty ceilings and combinations. A missing local condition or clipped daily wording fails grounding even when the retained excerpts are exact. The accrual phrase is preserved as written, including an express post-conviction start when present.

Grounding accepts split quotations of the liability predicate and complete sanction when the condition and its owning link still establish the relevant scope. A recognized daily fine with an express continuing-offence condition also has a local grounding check when the surrounding sentence cannot be fully interpreted. This local check establishes the ownership of that condition. The rest of the sentence still needs separate grounding.

Rules v343 and grounding v121 use the same scope check for two expressly additive penalty limbs under a shared conviction and liability predicate. The first limb retains any internal fine and imprisonment alternatives. The second owns its continuing condition and the complete daily period, including a stated start or an endpoint inside that limb. Wording such as “for each day of continued obstruction” can define the charging period on the fine without adding a separate condition node. If the list does not establish a cumulative relationship, grounding requires the relationship to stay quoted as written or the list to be withheld.

Rules v344 and grounding v122 retain an explicit first and later offence or conviction as separate sentencing triggers. Each branch carries the written bearer and force. A further fine inside one branch inherits that branch's offence history and preserves its own continuing condition and charging period. Fine and imprisonment alternatives are quoted in full within the affected penalty. Grounding verifies the sanction and branch from the owning condition link and the exact sanction occurrence. An unqualified conviction penalty beside a repeat penalty can leave accumulation unresolved. Yuho can preserve the full wording or show the uncertainty there.

Rules v345 and grounding v123 retain separate general and repeat penalty branches when the convicted class, each sanction and their own triggers are supported. If the source leaves how the penalties combine unresolved, the partial diagram links both sanctions to the same ambiguity note. The note opens the intervening connector or list delimiter, separate from the retained evidence. Grounding checks the note and both branches together and can recover the common statutory language when the proposal identifies each owned branch. A repeat fine expressly called additional keeps that wording without an ambiguity note.

Rules v346 and grounding v124 recognize a shared event or shared conduct and an offence declaration governing a numbered roster of responsible actors. Each branch must cite its own actor and local qualifications. Grounding can accept a single complete quotation or separate conditions when the source explicitly joins parallel local qualifiers with `and`. A compound actor clause can stay intact when its wording does not establish attachment within the clause. An expressly conjunctive list without distributive wording remains unresolved. A shared penalty can follow the offence declaration or appear in the next sentence if that sentence expressly requires conviction for the same offence.

The diagram can show one shared offence event while each actor retains a separately grounded path. A conviction link connects an offence effect only to that actor's penalty. Existing sentencing checks still apply to repeat and further penalties. If the wording establishes the actor and offence paths but leaves the shared penalty unresolved, those paths can remain visible with a source-linked warning.

Rules v347 and grounding v125 apply the same checks to bounded inline subjects. Separate paths need a written disjunction or distributive wording such as `each`. A local relative clause must have an identifiable owner. Punctuation or a matching `either … or` can establish the boundary. In a pair, a singular first subject and the shared distributive predicate can also establish that the second subject sits outside the first relative clause. Ambiguous attachment remains visible, and an express joint or necessary condition cannot become a pair of independent paths.

An inline roster can share a fronted condition, a following condition or an expressly introduced act. Penalties still require conviction of the offence on the relevant actor path. A complete quoted conjunction can retain an additional named penalty when the text states it expressly without supplying its definition.

Rules v348 and grounding v126 also recognize disjunctive actors with separate conduct clauses. In “A keeper who conceals a log, or a clerk who destroys a seal”, each path needs its own conduct. The offence links open the written `or`. A short subject with a shared determiner such as “Any senior or junior inspector” can stay together under one stated contravention, including a reasonable excuse limit.

When a final qualification could extend over earlier roles, the reading view quotes the affected wording under the ambiguity note. For example, in “a custodian or a clerk who holds a pass”, the clerk needs the pass and the custodian's position remains open. A description after a pair can have its own attachment question. Dotted links open the exact phrases without asserting separate paths. The same view shows the actors and complete `only if` wording when joint conduct is necessary.

In a bounded evidentiary statement, the effect can keep the complete quoted proceeding, evidentiary status or permission, and purpose. For example, wording that makes a receipt admissible to establish delivery in a specified prosecution remains qualified by those words. An effect that drops the proceeding or proof purpose is rejected. A production or filing event can still govern admissibility through its own condition.

### Evidence for an explicit branch

Ordinary extraction and replay both pass through `ground_proposal`. A proposed `all` or `any` needs evidence for its consequence, connective, members and shared or local qualifications. Each member link must open words that identify that member. When a student reads “the clerk must act if the board finds that A or B”, removing the board's finding from the path to B would change the rule.

Grounding can establish these relationships from a local condition and its owner, from a scope checker that verified that particular group, or from a complete independent derivation by an existing source grammar. The last route compares the whole validated interpretation, including legal force, ordered roles, cross-references and exact byte positions. A proposal author can rename nodes. A shared citation, a familiar phrase or a node ID cannot certify a branch.

If the split lacks evidence but the owner and the complete condition are clear, grounding can replace the split with one exact quotation. The compiler checks the replacement again and keeps citations that can be tied to the same words. If the attachment itself is unclear, it can withhold the affected rule and keep separately supported sentences. An inseparable replay can fail with `GROUP_SCOPE_UNVERIFIED`. A positively contradictory connective can fail with `EVIDENCE_SCOPE`. An experiment retains the submitted proposal alongside the grounded AST and diagrams, so a reviewer can see which relationships survived.

## Deterministic coverage

The basic clause recognizer accepts up to 2,048 characters of clause text. Longer selections can be processed in complete numbered subsections. It covers simple `If …, …` clauses, uniform `and` or `or` lists of repeated copular clauses, explicit copular `not`, `must`, `must not` and `may`, a simple `unless` attachment, quoted term definitions, and leading `subject to section N` qualifications. Clause content stays as anchored text.

Rules v2 also recognizes numbered subsections and certain lettered paragraph lists with a shared `unless` or `subject to` heading. It cites the same heading separately on each governed paragraph. An explicit applicability reference to a recognized subsection links to that subsection's statement when it has a single target. In a numbered provision, the extractor can withhold an unsupported definition as an issue while retaining the supported rules and their exact source spans. It abstains on uncertain list structure, unsupported scope cues, or repeated evidence it cannot disambiguate.

Rules v3 links uses of explicitly scoped defined terms and retains conjunctive definition lists as meaning evidence. An embedded first-or-last date or event selection must be cited in the definition's meaning. Explicit exclusions from a computation are requirements on how to perform that computation. Their evidence retains the negative wording.

Rules v4 keeps a staged `when …, then, if …,` guard together and gives its consequence separate evidence. Shared qualification links cite the heading. Citation links cite the referenced words. For a split `subject to` citation, grounding requires the same modifier's evidence to cover the cue and the adjacent citation. Grounding also resolves up to 128 deterministic comma- and semicolon-delimited `cN` slices within physical lines to distinguish repeated quotes. The slices preserve exact UTF-8 bytes and carry no independent scope meaning.

Rules v5 can withhold an unresolved paragraph list as one complete numbered subsection when its opening subject cites other subsections and the list has a complete closing sentence. Other supported subsections remain available as a partial interpretation. Direct dependencies on the withheld subsection trigger an abstention. The normal grounding and overlap checks apply to the partial result.

Rules v6 links explicit numbered citations on the conditions and effects that cite them. Each citation gets its own evidence. A local target requires one recognized statement for the cited subsection. A cited subsection absent from the excerpt or an explicit citation to a different known section is outside the selection.

Rules v7 applies a dedented closing prescription to each affirmative requirement in a citation-led lettered list. Each effect cites the exact words of its own requirement and the shared prescription. A prescription at the last item's indentation or on the same line leaves the shared scope unresolved.

Rules v8 separates a required action and an explicit prior event in an `If … is required … after it has …` guard. Grounding v11 accepts `if` immediately before the first test of a conjunctive guard when the condition link cites its member evidence in order and a comma separates the last test from the consequence.

Rules v9 recognizes alternatives after a shared condition when a dedented sentence supplies the rebuttable presumption. A continuing condition stays within its own alternative. A later express subsection exclusion attaches to the already scoped rule, with a local link to its stated target.

Rules v10 distinguishes the power to make regulations from an inline definition and limits the definition's local uses to the stated subsection. An embedded passive permission within the process description stays on the regulation-making effect. The separately cited direction to presume applies subject to its stated rebuttal.

Rules v11 carries a qualified deadline requirement to each alternative and keeps application-specific tests within their own extension route. Paragraph citations can resolve to the named deadline, including lettered shorthand in a citation list. Grounding v12 checks an inline comma and `if` between adjacent cited tests of a conjunctive alternative.

Rules v12 recognizes scoped statutory replacements in a single numbered excerpt and keeps each nested Roman alternative within its lettered rule. A shared exception and the stated period apply to every replacement. An exception between `is` and `to be read` stays on its own replacement. Grounding v13 checks the written `then` and following list boundary for the shared guard. It also derives `mN` segments for exact `is` tokens before comma-delimited exceptions, preserving byte evidence when ordinary line slices repeat the token.

Rules v24–v28 recognize additional complete subsection and paragraph patterns, including paired legal effects, timed exceptions, nested court findings, and cumulative duties. They use punctuation, labels and indentation to check scope. A shared trailing `if` is grounded against the full, ordered alternative list attached to its conditional. Repeated citations use the matched occurrence and an existing source segment. Percentage thresholds and ownership formulas in these rules retain their exact wording and evidence.

Rules v29 can recover consecutive numbered subsections separated by sentence endings and selected lettered lists with an explicit lead and sibling delimiters in a single-line paste. Grounding v20 derives exact `nN` slices from these markers to distinguish repeated evidence. Rules for dedented or nested clauses still require the line boundaries that establish their scope.

Rules v30 recognize a standalone punishment clause whose trigger names a single-word offence and whose whole consequence fits the existing sanction grammar. The offence reference stays outside the selection. The punishment retains its own wording and evidence, so enrichment can assign duration limits to imprisonment and represent an expressly permitted combination of fine and imprisonment.

Rules v31 recognize consecutive numbered definitions of the form “A quoted term is …”. When a sequence ends with explicitly numbered explanation rows, each row has its own source anchor and remains a statement of the archived wording.

Rules v32 recognize a dishonesty classification with a shared lead and two lettered routes. The intent wording stays on its own route, with exact mentions of wrongful gain and loss where present. The second route requires both the stated standard and the named actor's knowledge. A change of actor leaves the rule unresolved.

Rules v33 recognize a taking-by-movement clause with intent and movement as separate cumulative tests. Numbered explanations remain separately anchored statements. The rule length check uses a shorter prefix when a complete terminal illustration block can be identified. Grounding v21 restricts its qualifier check to that prefix only when every material anchor ends before the illustration block. The source digest, offsets and retained bytes still describe the full selection.

### Shared modal over lettered actions

The coordinated-action rule accepts a complete provision or a single selected subsection with an affirmative actor and modal, consecutive lettered actions and an explicit final conjunction. Each effect cites the original actor and modal plus the action in its own paragraph. A transitive action with an explicit determiner and object can be quoted without assigning the verb a dictionary meaning. Prepositional fragments and adverbial openings need further evidence. A condition in the opening governs every action. An opening authority such as “subject to the written direction of the Board” qualifies each branch. A condition introducing one paragraph governs only that paragraph. When the opening supplies a reporting verb such as “must specify”, each effect retains that verb. A duty described within the content of a notice stays inside the quoted content.

A comma and a closing line dedented from the lettered actions can establish a shared condition. Flattening that closing line into the last paragraph can leave two plausible owners. The compiler then withholds the list and names the attachment question. A disjunction of required actions, a negated shared modal, nested lists and unrecognized action forms are outside this rule. See the grammar in [coordinated.py](../src/yuho/coordinated.py) and the [ownership tests](../tests/test_coordinated_actions.py).

## OpenAI adapter and offline tests

The optional `openai` extra supplies the official SDK. `OpenAIExtractor` receives a caller-provided SDK client and model. The `extract` command exposes rules and replay. The adapter uses Responses Structured Outputs with the compact proposal schema and the packaged [versioned prompt](../src/yuho/extraction-prompt-v5.txt). Prompt v5 cites both the opening exception clause and the proviso heading on every exception link they govern and connects explicit local overrides to affected limits. The adapter passes selections as data, provides no tools, requests `store=false`, caps the source payload at 16 KiB and output at 4,096 tokens, and sets a 15-second SDK timeout. SDK retries default to zero and can be explicitly raised to one for transient errors. Refusals, incomplete responses, malformed outputs and grounding errors do not trigger a repair request.

Prompt v2 spells out roots, containment and exception scope after the [third T2C response](../tests/fixtures/extraction/t2c-third.proposal.json) used an exception as its only root. Replaying the original bytes still rejects the exception root and its unowned target. A diagnostic wrapper can preserve the proposed exception target for inspection. Changing that target requires a separate interpretation.

```sh
uv sync --locked --python 3.12 --extra openai
env -u OPENAI_API_KEY -u YUHO_ENABLE_LIVE uv run --offline --locked --extra openai pytest -q
```

The provider tests use the actual SDK with an in-process mock transport and a dummy test credential. Install the optional extra before the offline run. Without it, only the optional provider tests are skipped. The [Mermaid test setup](architecture.md#tests-and-extension-point) also works for extracted artifacts.

Before enabling a live trial, confirm schema and model compatibility, approved source transfer and retention, model and retry choices, and a small explicit budget. Synthetic fixtures exercise pass boundaries and regression behavior. They do not estimate accuracy on unfamiliar legislation. Grounded evidence can still support a structurally valid but incorrect interpretation. Source context selection and comparison against reviewed interpretations remain separate work.
