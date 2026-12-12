from yuho.analysis import analyze


def test_creditor_liability_is_a_sibling_of_the_offence_not_the_sentence():
    actor = "Every trustee or administrator of a fund who knowingly makes a prohibited payment"
    raw = (
        f"21.—(1) {actor} —\n"
        "(a) shall, without prejudice to any other liability, be guilty of an offence and shall "
        "be liable on conviction to a fine not exceeding $40 or to imprisonment for one week; and\n"
        "(b) shall also be liable to the creditors of the fund for the amount of the debts "
        "to the extent by which the payments exceed income and such amount may be recovered by the creditors.\n"
        "(2) If the whole amount is recovered from one trustee, he or she may recover contribution "
        "against any other trustee liable who has directed or consented to the payment."
    ).encode()
    view = analyze(raw)
    assert view.validated.artifact.status == "interpreted"
    labels = {n["id"]: n["label"] for n in view.source_map["nodes"]}
    links = view.source_map["edges"]
    (sentence,) = [e for e in links if e["kind"] == "on_conviction"]
    assert "guilty" in labels[sentence["source"]]
    assert "also" not in labels[sentence["target"]]
    (civil,) = [key for key, label in labels.items() if "also be liable" in label]
    assert not any(e["target"] == civil for e in links)
    assert {e["source"] for e in links if labels[e["target"]] == actor} == {
        sentence["source"],
        civil,
    }
    assert any(
        "to the extent" in labels[e["target"]] for e in links if e["source"] == civil
    )
    assert "consented" in view.diagram


def test_exception_is_local_even_with_another_prohibition_using_the_same_words():
    raw = (
        "(1) No distribution is payable to members except out of income.\n"
        "(1A) Subject to subsection (1B), any profits devoted to capital are not payable to members.\n"
        "(1B) Subsection (1A) does not apply to retained proceeds.\n"
        "(1C) Any capital gains on land are not payable to members.\n"
        "(2) No liability imposed by this section extends or passes, on the death of the member, "
        "to the member’s executors nor is the estate of such person liable under this section.\n"
        "(3) In this section, “distribution” includes a bonus."
    ).encode()
    view = analyze(raw)
    assert view.validated.artifact.status == "interpreted"
    labels = {n["id"]: n["label"] for n in view.source_map["nodes"]}
    (link,) = [e for e in view.source_map["edges"] if e["kind"] == "refers_to"]
    assert "(1B)" in labels[link["source"]]
    assert "(1A)" in labels[link["target"]]
    assert "PROHIBIT" in labels[link["target"]]
    assert "estate" in view.diagram and "includes" in view.diagram


def test_a_report_of_unavailable_amounts_is_not_a_payment_prohibition():
    text = (
        b"The annual report states that all proceeds are not payable to shareholders."
    )
    assert "PROHIBIT:" not in analyze(text).diagram
