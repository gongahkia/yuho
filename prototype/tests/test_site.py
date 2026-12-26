"""The site is built from the guide, the specification and the library: hold them together."""

import importlib.util
import re
from pathlib import Path

from yuho.lang.parse import RESERVED
from yuho.lang.playground import library_data
from yuho.lang.tree import OUTCOMES

ROOT = Path(__file__).resolve().parents[1]


def _builder():
    spec = importlib.util.spec_from_file_location(
        "build_site", ROOT / "tools" / "build_site.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_section_of_the_guide_has_a_page_and_every_example_exists() -> None:
    library = library_data(ROOT.parent / "library")
    docs = _builder().docs(library)  # refuses a guide section with no place on the site
    pages = [page for group in docs["groups"] for page in group["pages"]]
    assert [group["title"] for group in docs["groups"]] == ["Learn", "Use", "Reference"]
    assert len({page["id"] for page in pages}) == len(pages) > 15
    files = {
        (act["id"], file["id"]) for act in library["acts"] for file in act["files"]
    }
    examples = [page["example"] for page in pages if "example" in page]
    assert len(examples) >= 8
    assert all((e["act"], e["file"]) in files for e in examples)
    anchors = {anchor for page in pages for anchor in page["anchors"]}
    for page in pages:  # a link inside the guide lands on a heading that exists
        for target in re.findall(r"\]\(#([a-z0-9-]+)\)", page["markdown"]):
            assert target in anchors, (page["id"], target)


def test_the_page_colours_every_word_of_the_language() -> None:
    script = (ROOT / "site" / "site.js").read_text(encoding="utf-8")
    block = script[script.index("const KINDS = {") : script.index("const WORD_KIND")]
    coloured = set(re.findall(r"[a-z_]+", " ".join(re.findall(r'"([^"]*)"', block))))
    assert RESERVED | set(OUTCOMES) <= coloured


def test_the_page_loads_nothing_from_another_origin() -> None:
    page = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    policy = re.search(r'Content-Security-Policy" content="([^"]+)"', page)
    assert policy is not None and "default-src 'self'" in policy.group(1)
    assert "unsafe-inline" not in policy.group(1) and "http" not in policy.group(1)
    assert not re.search(r'<(script|link)[^>]+(src|href)="https?:', page)
    assert "style=" not in page and "onclick" not in page
    for name in ("site.js", "worker.mjs"):
        text = (ROOT / "site" / name).read_text(encoding="utf-8")
        assert not re.search(r"(import|fetch|importScripts)\([\"']https?:", text)
