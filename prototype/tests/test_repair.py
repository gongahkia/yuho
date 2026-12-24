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
