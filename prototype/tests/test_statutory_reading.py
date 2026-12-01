"""Product-view regressions against locally retained provision bytes."""

import os
import re
from pathlib import Path
from zipfile import ZipFile

import pytest
from yuho.analysis import analyze


@pytest.fixture
def saved_source():
    root = os.environ.get("YUHO_REPLAY_BUNDLES")
    if not root:
        pytest.skip("Set YUHO_REPLAY_BUNDLES to the private Penal Code ZIP directory.")

    def read(section):
        with ZipFile(Path(root) / f"s{section}.zip") as bundle:
            return bundle.read("source.txt")

    return read


@pytest.mark.parametrize(
    "section,subsection",
    [
        ("377BB", 8),
        ("377BC", 4),
        ("377BD", 3),
        ("377BD", 7),
        ("377BE", 4),
        ("377BF", 4),
    ],
)
def test_enhanced_sanctions_require_their_own_conviction(
    saved_source, section, subsection
):
    raw = saved_source(section)
    start = raw.index(f"\n({subsection})".encode())
    conviction = raw.index(b"on conviction", start)
    bundle = analyze(raw)
    mapping = bundle.source_map
    by_id = {n["id"]: n for n in mapping["nodes"]}
    (atom,) = (
        n
        for n in by_id.values()
        if n["kind"] == "atom" and n["anchors"][0]["start"] == conviction
    )
    assert raw[conviction : atom["anchors"][0]["end"]] == b"on conviction"
    (member,) = (
        e
        for e in mapping["edges"]
        if e["kind"] == "member" and e["target"] == atom["id"]
    )
    peers = [
        by_id[e["target"]]
        for e in mapping["edges"]
        if e["kind"] == "member" and e["source"] == member["source"]
    ]
    assert by_id[member["source"]]["kind"] == "all"
    assert any("years of age" in " ".join(n["label"].split()) for n in peers)
    assert member["anchors"] == atom["anchors"]
    rule = next(
        e["source"]
        for e in mapping["edges"]
        if e["kind"] == "when" and e["target"] == member["source"]
    )
    assert any(
        e["source"] == rule
        and e["kind"] == "then"
        and by_id[e["target"]]["kind"] == "sanction_group"
        for e in mapping["edges"]
    )


@pytest.mark.parametrize("section", ["376EB", "376ED", "376H"])
def test_otherwise_edge_opens_the_default_cue_and_penalty(saved_source, section):
    raw = saved_source(section)
    mapping = analyze(raw).source_map
    (edge,) = (e for e in mapping["edges"] if e["kind"] == "otherwise")
    excerpts = [raw[a["start"] : a["end"]].decode() for a in edge["anchors"]]
    assert excerpts[0].casefold() == "in any other case"
    assert any("be punished" in text for text in excerpts[1:])


@pytest.mark.parametrize("ending", [b".", b""])
def test_unfamiliar_exception_caption_is_withheld_in_the_product(saved_source, ending):
    raw = saved_source("499")
    match = re.search(r"(?m)^([^\r\n]+)\r?\n[^\S\r\n]*First Exception\.", raw.decode())
    assert match
    caption = match[1].encode()
    extra = b"Every clerk must file notice" + ending
    raw = raw.replace(caption, extra, 1)
    bundle = analyze(raw)
    assert bundle.validated.artifact.status in {"unsupported", "partial"}
    start = raw.index(extra)
    assert any(
        a["start"] <= start and start + len(extra) <= a["end"]
        for n in bundle.source_map["nodes"]
        if n["kind"] == "issue"
        for a in n["anchors"]
    )
    assert bundle.illustrations
    assert all(
        a["end"] <= start or start + len(extra) <= a["start"]
        for n in bundle.illustrations.source_map["nodes"]
        for a in n["anchors"]
    )


def test_scope_note_opens_the_qualifier_inside_the_shared_guard(saved_source):
    raw = saved_source("174")
    mapping = analyze(raw).source_map
    (route,) = (
        edge for edge in mapping["edges"] if edge["kind"] == "unresolved_alternative"
    )
    assert any(
        edge["kind"] == "shared_test" and edge["target"] == route["source"]
        for edge in mapping["edges"]
    )
    (note,) = (
        e
        for e in mapping["edges"]
        if e["source"] == route["target"] and e["kind"] == "scope_note"
    )
    first, branch = note["anchors"]
    assert raw[first["start"] : first["end"]] == b"intentionally"
    assert raw[branch["start"] : branch["end"]].startswith(b"or departs")
