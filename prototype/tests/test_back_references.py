import pytest
from yuho.analysis import analyze, render_analysis
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.source import ingest_source

_FIRST = "The clerk must retain the receipt."
_POWER = "The inspector may inspect the roll."
_LAST = "The registrar must file a return."
_SUSPENSION = "The preceding duties are suspended on public holidays."


def _passage(parts, numbered):
    return "\r\n".join(
        f"({i})\u00a0{text}" if numbered else text for i, text in enumerate(parts, 1)
    ).encode()


def _quotes(raw, item):
    return [raw[a["start"] : a["end"]].decode() for a in item["anchors"]]


def _targets(view):
    nodes = {n["id"]: n for n in view["nodes"]}
    return [
        (nodes[e["source"]]["label"], nodes[e["target"]]["label"], e)
        for e in view["edges"]
        if e["kind"] == "limits_earlier"
    ]


@pytest.mark.parametrize("numbered", [True, False])
@pytest.mark.parametrize("power_index", [0, 1, 2])
@pytest.mark.parametrize(
    ("reference", "operation", "terms", "duty"),
    [
        ("The preceding duties", "are suspended", "on public holidays.", True),
        ("The foregoing obligations", "are postponed", "until notice is given.", True),
        ("Those requirements", "do not apply", "to an apprentice.", True),
        ("The powers mentioned above", "are suspended", "during an inquiry.", False),
        ("That power", "ceases", "when the dispute ends.", False),
    ],
)
def test_earlier_rules_selected_by_role_and_direction(
    numbered, power_index, reference, operation, terms, duty
):
    parts = [_FIRST, _LAST]
    parts.insert(power_index, _POWER)
    phrase = f"{reference} {operation}"
    parts.extend([f"{phrase} {terms}", "The keeper must deliver a copy."])
    raw = _passage(parts, numbered)
    view = analyze(raw).source_map
    links = _targets(view)
    assert len(links) == (2 if duty else 1)
    for owner, affected, edge in links:
        assert operation in owner
        assert "keeper" not in affected
        assert ("REQUIRE:" if duty else "PERMIT:") in affected
        assert _quotes(raw, edge) == [phrase]
    assert any(_quotes(raw, e) == [terms] for e in view["edges"])


@pytest.mark.parametrize(
    ("target", "parts"),
    [
        ("The previous obligation", [_FIRST, _LAST]),
        ("Both of the preceding duties", [_FIRST]),
        ("Those powers", [_FIRST, _LAST]),
        ("The preceding prohibitions", [_POWER]),
    ],
)
def test_no_guessed_owner_when_number_or_kind_does_not_resolve(target, parts):
    verb = "cease" if target.endswith("s") else "ceases"
    raw = _passage([*parts, f"{target} {verb} during an emergency."], False)
    view = analyze(raw).source_map
    assert not _targets(view)
    assert any(
        n["kind"] == "scope_note" and _quotes(raw, n) == [target] for n in view["nodes"]
    )
    assert any("emergency" in n["label"] for n in view["nodes"])


@pytest.mark.parametrize("numbered", [True, False])
def test_no_liability_without_a_step_does_not_lift_the_underlying_duty(numbered):
    words = "No criminal liability arises under the foregoing provisions without a written demand."
    raw = _passage([_FIRST, words], numbered)
    view = analyze(raw).source_map
    assert any("REQUIRE: The clerk" in n["label"] for n in view["nodes"])
    assert any("No criminal liability arises" in n["label"] for n in view["nodes"])
    assert not _targets(view)
    assert any(
        e["kind"] == "without" and _quotes(raw, e) == ["without a written demand."]
        for e in view["edges"]
    )


@pytest.mark.parametrize("numbered", [True, False])
@pytest.mark.parametrize(
    "restriction",
    [
        _SUSPENSION,
        "Those requirements are waived if the applicant is abroad.",
        "Each of the earlier duties expires upon registration.",
        "The above obligations are subject to prior clearance.",
        "These duties do not apply unless the notice is received.",
        "No liability arises under the preceding provisions without a reminder.",
    ],
)
def test_generic_issue_or_an_omission_does_not_release_an_earlier_duty(
    restriction, numbered
):
    raw = _passage([_FIRST, _POWER, restriction], numbered)
    selection = prepare_selection(ingest_source("selection", raw))

    def replay(arm):
        d = Draft()
        roots = [
            d.node("effect", _FIRST, value="require"),
            d.node("effect", _POWER, value="permit"),
        ]
        if arm == "issue":
            roots.append(
                d.node("issue", restriction, value="unsupported", reason="Unknown.")
            )
        if arm == "real":
            roots.append(d.node("effect", restriction, value="state"))
        if arm == "short":
            cut = restriction.rsplit(" ", 2)[0]
            roots.append(d.node("effect", cut, value="state"))
        return ground_proposal(selection, d.proposal(selection, *roots))

    replay("real")
    for arm in ("issue", "missing", "short"):
        code = "WITHHELD_QUALIFIER_SCOPE" if arm == "issue" else "EVIDENCE_SCOPE"
        with pytest.raises(CompilerError, match=code):
            replay(arm)


def test_an_unsupported_change_of_scope_cannot_hide_behind_a_new_subsection():
    raw = _passage(
        [_FIRST, "The preceding duties may be varied by a customs officer."], True
    )
    view = analyze(raw).source_map
    assert not any("REQUIRE: The clerk" in n["label"] for n in view["nodes"])


def test_a_report_about_the_duty_is_not_itself_a_suspension():
    raw = _passage(
        [_FIRST, "The report states that the above duties are suspended on Sundays."],
        False,
    )
    view = analyze(raw).source_map
    assert not _targets(view)
    assert any("reported_words" == e["kind"] for e in view["edges"])


@pytest.mark.parametrize(
    ("first", "scope"),
    [
        ("The supervisor must safeguard the key.", "duty"),
        ("An apprentice shall calibrate the gauge.", "requirement"),
        ("A visitor must not photograph the exhibit.", "prohibition"),
    ],
)
def test_antecedent_is_identified_by_its_force_and_a_complete_action(first, scope):
    raw = _passage([first, f"The prior {scope} is suspended during a fire."], False)
    view = analyze(raw).source_map
    assert len(_targets(view)) == 1
    assert any(e["kind"] == "action" for e in view["edges"])


@pytest.mark.parametrize(
    "unfinished",
    [
        "The preceding duty is suspended until.",
        "That duty is suspended if the applicant is.",
        "These duties are suspended and the court can revoke bail.",
        "Those duties are suspended unless.",
        "The prior duty is suspended if.",
        "If a witness says, the preceding duty ceases.",
        "No liability arises under those provisions without.",
    ],
)
def test_incomplete_or_competing_clauses_cannot_supply_a_limit(unfinished):
    raw = _passage([_FIRST, unfinished], False)
    view = analyze(raw).source_map
    assert not _targets(view)
    assert view["status"] in ("ambiguous", "unsupported")


@pytest.mark.parametrize(
    "words",
    [
        "On an appeal, the prior duty does not apply.",
        "The duties described above are waived during a recess.",
        "Both duties are lifted if the weather is fair.",
        "The earlier duties may be varied by a joint order.",
        "A waiver of the preceding duty may take effect on service.",
    ],
)
def test_a_less_familiar_override_cannot_be_ignored_in_a_replay(words):
    selection = prepare_selection(
        ingest_source("selection", _passage([_FIRST, _LAST, words], True))
    )
    d = Draft()
    duties = [d.node("effect", s, value="require") for s in (_FIRST, _LAST)]
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(selection, d.proposal(selection, *duties))


@pytest.mark.parametrize("force", ["may", "must", "must not"])
def test_a_report_about_an_action_does_not_create_a_target(force):
    raw = _passage(
        [f"The witness insists the clerk {force} safeguard the register.", _SUSPENSION],
        False,
    )
    assert not _targets(analyze(raw).source_map)


@pytest.mark.parametrize("front", [True, False])
def test_a_stated_condition_on_the_suspension_can_be_shown_or_quoted(front):
    guard = "If the register is lost" if front else "if the register is lost"
    effect = (
        "the preceding duty is suspended"
        if front
        else "The preceding duty is suspended"
    )
    change = f"{guard}, {effect}." if front else f"{effect} {guard}."
    raw = _passage([_FIRST, change], False)
    selection = prepare_selection(ingest_source("selection", raw))

    def read(split, test):
        d = Draft()
        first = d.node("effect", _FIRST, value="require")
        if split:
            item = d.node("effect", effect, value="state")
            second = guarded(d, leaf(d, test), item, (effect,), excerpts=(change,))
        else:
            second = d.node("effect", change, value="state")
        return render_analysis(
            ground_proposal(selection, d.proposal(selection, first, second))
        )

    view = analyze(raw)
    assert view.diagram == read(True, guard).diagram == read(False, guard).diagram
    assert len(_targets(view.source_map)) == 1
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        read(True, guard.split(" is")[0])


def test_a_separate_permission_can_be_kept_when_the_duty_and_its_limit_are_withheld():
    raw = _passage([_FIRST, _POWER, _SUSPENSION], True)
    selection = prepare_selection(ingest_source("selection", raw))
    d = Draft()
    duty = d.node("issue", _FIRST, value="unsupported", reason="Duty unresolved.")
    power = d.node("effect", _POWER, value="permit")
    limit = d.node(
        "issue", _SUSPENSION, value="unsupported", reason="Suspension unresolved."
    )
    result = ground_proposal(selection, d.proposal(selection, duty, power, limit))
    assert result.artifact.status == "partial"
