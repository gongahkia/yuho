import json
from pathlib import Path

import pytest
from yuho.repair import ScriptedProposer, propose_and_verify
from yuho.source import ingest_source

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "verifier"


def _run(name, *readings, rounds=3):
    source = ingest_source("selection", (EXAMPLE / f"{name}.txt").read_bytes())
    proposer = ScriptedProposer(
        [(EXAMPLE / f"{name}.{r}.json").read_bytes() for r in readings]
    )
    return propose_and_verify(source, proposer, rounds=rounds)


def test_refused_reading_is_repaired_from_its_reason():
    first, second = _run("stall", "rebuttal-dropped", "faithful")
    assert first.tier == "stopped"
    assert "until the contrary is shown" in first.reason
    assert first.reason.endswith('Node "rule".')  # the refusal names what to fix
    assert (second.tier, second.groups) == ("verified", 1)
    assert (first.longest, second.longest) == (0, 14)  # reported, not judged
    assert second.verified.artifact.status == "interpreted"


def test_refuted_connective_is_sent_back_without_a_diagram():
    first, second = _run("stall", "all-instead-of-any", "faithful")
    assert (first.tier, first.groups) == ("stopped", 0)
    assert "connectives" in first.reason
    assert second.tier == "verified"


def test_unproven_grouping_is_kept_and_not_sent_back():
    (only,) = _run("depot", "faithful", "faithful")
    assert (only.tier, only.groups) == ("model reading", 4)
    assert only.verified.artifact.status == "ambiguous"
    assert only.reading.artifact.status == "interpreted"


SHUT = "Except where the stall is closed or the market is shut, a vendor must display the permit."


def _shut(group="any", limbs=("the stall is closed", "the market is shut")):
    """A reading the verified tier has no rule for. Only the wording-only checks judge it."""
    source = ingest_source("selection", SHUT.encode())
    cue = [{"segment": "s0", "excerpt": "Except where"}]
    grouped = len(limbs) > 1
    quote = lambda text: [{"segment": "s0", "excerpt": text}]  # noqa: E731
    node = lambda i, kind, text, value=None: {  # noqa: E731
        "id": i,
        "kind": kind,
        "evidence": quote(text),
        "value": value,
        "reason": None,
        "term": [],
        "meaning": [],
    }
    link = lambda owner, to, role, evidence: {  # noqa: E731
        "owner": owner,
        "to": to,
        "role": role,
        "evidence": evidence,
    }
    proposal = {
        "schema_version": "yuho.extraction-proposal/v1",
        "source_sha256": source.sha256,
        "roots": ["rule"],
        "nodes": [
            node("rule", "qualified", SHUT),
            node("ex", "exception", "Except where"),
            *([node("g", group, "closed or the market")] if grouped else []),
            *(node(f"m{n}", "atom", text) for n, text in enumerate(limbs)),
            node("duty", "effect", "a vendor must display the permit", "require"),
        ],
        "links": [
            link("rule", "duty", "qualifies", quote("a vendor must display")),
            link("rule", "ex", "modifier", cue),
            link("ex", "g" if grouped else "m0", "exception_when", cue),
            link("ex", "duty", "exception_to", cue),
            *(
                link("g", f"m{n}", "member", quote(t))
                for n, t in enumerate(limbs)
                if grouped
            ),
        ],
    }
    (only,) = propose_and_verify(
        source, ScriptedProposer([json.dumps(proposal).encode()]), rounds=1
    )
    return only


def test_reading_the_verified_tier_refuses_is_kept_unverified():
    only = _shut()
    assert (only.tier, only.groups) == ("model reading", 1)
    assert only.reason.startswith("Not proven by the wording.")
    assert (
        only.verified.artifact.status == "unsupported"
    )  # nothing is shown as verified
    assert only.reading.artifact.status == "interpreted"


def test_unverified_reading_is_still_refused_by_the_wording():
    wrong = _shut("all")
    assert wrong.tier == "stopped" and wrong.reason.startswith("GROUP_REFUTED")
    assert wrong.reason.endswith('Node "g".')
    dropped = _shut(limbs=("the stall is closed",))
    assert dropped.tier == "stopped" and "the market is shut" in dropped.reason


def test_rounds_bound_the_requests():
    attempts = _run("power", *["may-read-as-must"] * 3, rounds=2)
    assert [a.tier for a in attempts] == ["stopped", "stopped"]
    with pytest.raises(ValueError):
        _run("power", "faithful", rounds=0)


def test_malformed_proposal_is_a_refusal_not_a_crash():
    source = ingest_source("selection", (EXAMPLE / "power.txt").read_bytes())
    good = (EXAMPLE / "power.faithful.json").read_bytes()
    first, second = propose_and_verify(source, ScriptedProposer([b"{", good]))
    assert first.tier == "stopped" and first.reason.startswith("JSON_INVALID")
    assert second.tier == "verified"
