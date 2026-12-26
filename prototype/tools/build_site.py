"""Build the static site: the language's documentation and a playground that runs in the browser.

    uv run python tools/build_site.py OUTPUT

The compiler runs in the page on Pyodide (Python on WebAssembly). This script fetches one
pinned Pyodide release, checks every file against a known SHA-256, and copies it beside the
page, so the site loads nothing from another origin. Downloads are kept in out/site-cache.
"""

import argparse
import hashlib
import io
import json
import re
import shutil
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from yuho.lang.playground import library_data

ROOT = Path(__file__).resolve().parents[1]
PYODIDE = "314.0.8"
CORE = f"https://github.com/pyodide/pyodide/releases/download/{PYODIDE}/pyodide-core-{PYODIDE}.tar.bz2"
CORE_SHA256 = "ff3e5f9d9bc8e98ff30b99515535fc24d375994f47a978c61975d653e162ca37"
WHEELS = f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE}/full/"
NEEDS = ("pydantic",)  # what the compiler imports beyond the standard library
RUNTIME = (
    "pyodide.mjs",
    "pyodide.asm.mjs",
    "pyodide.asm.wasm",
    "python_stdlib.zip",
    "pyodide-lock.json",
)


def fetch(url: str, sha256: str, cache: Path) -> bytes:
    """A file from the cache, or downloaded once; refused unless it has the expected hash."""
    kept = cache / url.rsplit("/", 1)[1]
    if not kept.exists():
        if not url.startswith("https://"):
            raise SystemExit(f"Refusing to fetch {url}")
        sys.stderr.write(f"fetching {url}\n")
        with urllib.request.urlopen(url, timeout=120) as response:  # noqa: S310
            kept.write_bytes(response.read())
    data = kept.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        kept.unlink()
        raise SystemExit(f"{url} does not have the expected SHA-256; nothing was used.")
    return data


def pyodide(target: Path, cache: Path) -> None:
    """The Pyodide runtime, and the wheels the compiler needs, beside its lock file."""
    target.mkdir(parents=True)
    core = fetch(CORE, CORE_SHA256, cache)
    with tarfile.open(fileobj=io.BytesIO(core), mode="r:bz2") as archive:
        for name in RUNTIME:
            member = archive.extractfile(f"pyodide/{name}")
            if member is None:
                raise SystemExit(f"The Pyodide release has no {name}.")
            (target / name).write_bytes(member.read())
    packages = json.loads((target / "pyodide-lock.json").read_text())["packages"]
    wanted, queue = {}, list(NEEDS)
    while queue:  # each package and what it depends on
        name = queue.pop().lower().replace("_", "-")
        if name not in wanted:
            wanted[name] = packages[name]
            queue += packages[name]["depends"]
    for package in wanted.values():
        wheel = fetch(WHEELS + package["file_name"], package["sha256"], cache)
        (target / package["file_name"]).write_bytes(wheel)


def compiler(target: Path) -> None:
    """The yuho package's Python source as one archive the page unpacks."""
    source = ROOT / "src"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted((source / "yuho").rglob("*")):
            if path.suffix in {".py", ".txt"} and "__pycache__" not in path.parts:
                archive.write(path, path.relative_to(source).as_posix())


GROUPS = (  # the guide's sections, in the order a reader needs them
    (
        "Learn",
        (
            "Yuho",
            "A provision",
            "Conditions",
            "References between provisions",
            "Effects",
            "Penalty",
            "Definitions and exceptions",
            "Illustrations",
            "General exceptions",
            "Tests",
            "How a provision is decided",
            "Findings",
        ),
    ),
    (
        "Use",
        (
            "Commands",
            "Editor",
            "For AI agents",
            "Layout on disk",
            "Adding an Act",
            "This site",
        ),
    ),
    ("Reference", ("Specification", "Grammar", "Beside L4")),
)
EXAMPLES = {  # a real section that shows what a page describes
    "A provision": ("pdpa", "s24_protection_of_personal_data"),
    "Conditions": ("penal_code", "s378_theft"),
    "References between provisions": ("penal_code", "s390_robbery"),
    "Effects": ("pdpa", "s26d_duty_to_notify_occurrence_of_notifiable"),
    "Penalty": ("penal_code", "s304a_causing_death_by_rash_or_negligent_act"),
    "Definitions and exceptions": (
        "penal_code",
        "s403_dishonest_misappropriation_of_property",
    ),
    "Illustrations": ("penal_code", "s383_extortion"),
    "General exceptions": ("penal_code", "s84_act_of_person_of_unsound_mind"),
    "Tests": ("pdpa", "s13_consent_required"),
    "How a provision is decided": ("penal_code", "s300_murder"),
}


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower().replace("`", "")).strip("-")


def _page(title: str, markdown: str) -> dict[str, Any]:
    anchors = [_slug(h) for h in re.findall(r"^#{1,4}\s+(.*)$", markdown, re.M)]
    return {
        "id": _slug(title),
        "title": title,
        "markdown": markdown,
        "anchors": anchors,
    }


def docs(library: dict[str, Any]) -> dict[str, Any]:
    """The documentation as pages: the guide split at its headings, then the reference."""
    guide = (ROOT / "docs" / "language.md").read_text(encoding="utf-8")
    parts = re.split(r"^## (.+)$", guide, flags=re.M)[1:]
    found = {"Yuho": _page("Overview", (ROOT / "site" / "overview.md").read_text())}
    for title, body in zip(parts[::2], parts[1::2], strict=True):
        body = re.sub(r"^###", "##", body, flags=re.M).strip()
        found[title] = _page(title, f"# {title}\n\n{body}\n")
    spec = (ROOT / "docs" / "specification.md").read_text(encoding="utf-8")
    found["Specification"] = _page("Specification", spec)
    grammar = (ROOT / "docs" / "yuho.ebnf").read_text(encoding="utf-8")
    found["Grammar"] = _page(
        "Grammar",
        "# Grammar\n\nThe syntax of a `.yh` file in full. The parser is tested against this "
        "file: see the [specification](specification.md).\n\n```\n" + grammar + "```\n",
    )
    titles = {
        file["id"]: file["title"] for act in library["acts"] for file in act["files"]
    }
    for title, (act, file) in EXAMPLES.items():
        if title not in found or file not in titles:
            raise SystemExit(f"The example for “{title}” is missing.")
        found[title]["example"] = {"act": act, "file": file, "label": titles[file]}
    groups: dict[str, list[dict[str, Any]]] = {}
    for name, wanted in GROUPS:
        for title in wanted:
            if title not in found:
                raise SystemExit(f"The guide has no section “{title}”.")
            groups.setdefault(name, []).append(found.pop(title))
    if found:  # a new section of the guide must be given a place
        raise SystemExit(
            f"These guide sections have no place on the site: {', '.join(found)}"
        )
    return {
        "groups": [{"title": name, "pages": pages} for name, pages in groups.items()],
        "starter": {
            "yh": (ROOT / "site" / "starter.yh").read_text(encoding="utf-8"),
            "source": (ROOT / "site" / "starter.txt").read_text(encoding="utf-8"),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=str(__doc__).split("\n")[0])
    parser.add_argument(
        "output", type=Path, help="folder to write the site to (must not exist)"
    )
    parser.add_argument("--library", type=Path, default=ROOT.parent / "library")
    args = parser.parse_args()
    cache = ROOT / "out" / "site-cache"
    cache.mkdir(parents=True, exist_ok=True)
    args.output.mkdir(parents=True)
    for name in ("index.html", "site.css", "site.js", "worker.mjs"):
        shutil.copyfile(ROOT / "site" / name, args.output / name)
    (args.output / ".nojekyll").write_text(
        ""
    )  # GitHub Pages: serve the files as they are
    library = library_data(args.library)
    data = args.output / "data"
    data.mkdir()
    for name, document in (("library.json", library), ("docs.json", docs(library))):
        (data / name).write_text(
            json.dumps(document, ensure_ascii=False), encoding="utf-8"
        )
    pyodide(args.output / "pyodide", cache)
    compiler(args.output / "yuho.zip")
    size = sum(path.stat().st_size for path in args.output.rglob("*") if path.is_file())
    sys.stdout.write(f"{args.output}: {size / 1e6:.1f} MB\n")


if __name__ == "__main__":
    main()
