import pytest
from yuho.analysis import analyze
from yuho.ast import Effect, Reference
from yuho.source import SourceMetadata


@pytest.mark.parametrize(
    ("citation", "section", "resolution"),
    [
        ("sections 8 to 10", "7", "outside_selection"),
        ("sections 8 to 10", "9", "unresolved"),
        ("sections 8(1) to 10(2)", "7", "outside_selection"),
        ("sections 8, 9 and 10", "9", "unresolved"),
        ("sections 8, 9 and 10", "7", "outside_selection"),
        ("sections 8 or 10", None, "unresolved"),
        ("sections 8 to 10 of the Evidence Act 1893", "9", "outside_selection"),
    ],
)
def test_grouped_citations_name_the_exact_group_without_inventing_destinations(
    citation, section, resolution
):
    source = f"The officer must comply with {citation}.".encode()
    metadata = SourceMetadata(provision=section, statute="Register Act")
    result = analyze(source, metadata=metadata)
    artifact = result.validated.artifact
    (effect, reference) = artifact.nodes
    assert isinstance(effect, Effect)
    assert isinstance(reference, Reference) and reference.resolution == resolution
    assert reference.target is None
    assert artifact.sources[0].recover_text(reference.anchors[0]) == citation
    (link,) = effect.references
    assert link.to == reference.id and link.anchors == reference.anchors
