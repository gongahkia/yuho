"""An Act as a folder: `act.toml`, and one folder per section with `statute.yh` and `source.txt`."""

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .parse import SyntaxProblem, parse
from .tree import Statute

ACT_FILE = "act.toml"
SOURCE_NAME = "source.txt"  # the section's own words, kept beside statute.yh
_parsed: dict[Path, tuple[int, tuple[Statute, ...], list[SyntaxProblem]]] = {}


def read(path: Path) -> tuple[tuple[Statute, ...], list[SyntaxProblem]]:
    stamp = path.stat().st_mtime_ns
    if path not in _parsed or _parsed[path][0] != stamp:
        _parsed[path] = (stamp, *parse(path.read_text(encoding="utf-8")))
    return _parsed[path][1], _parsed[path][2]


@dataclass(slots=True)
class Act:
    root: Path | None
    title: str = ""
    info: dict[str, object] = field(default_factory=dict)
    provisions: dict[str, Statute] = field(default_factory=dict)
    files: dict[str, Path] = field(default_factory=dict)  # section -> its .yh file
    clashes: dict[str, list[Path]] = field(
        default_factory=dict
    )  # a section encoded in more than one file, and every file that has it

    @property
    def strict(self) -> bool:
        """The Act asks for every string to be its own wording: `strict = true`."""
        return self.info.get("strict") is True

    def words(self, section: str) -> bytes | None:
        """The saved words of the section a number belongs to: 26C(2) is in section 26C's."""
        base = _base(section)
        for number, path in self.files.items():
            beside = path.with_name(SOURCE_NAME)
            if _base(number) == base and beside.exists():
                return beside.read_bytes()
        return None

    def source(self, section: str) -> Path | None:
        path = self.files.get(section)
        beside = path.with_name(SOURCE_NAME) if path else None
        return beside if beside and beside.exists() else None


def _base(section: str) -> str:
    found = re.match(r"\d+[A-Z]*", section)
    return found.group() if found else section


def _order(section: str) -> tuple[int, str]:
    digits = re.match(r"\d+", section)
    return (int(digits.group()) if digits else 0, section)


def root_of(path: Path) -> Path | None:
    """The Act folder a file belongs to: the nearest folder above it that has act.toml."""
    for folder in list(path.resolve().parents)[:3]:
        if (folder / ACT_FILE).exists():
            return folder
    return None


def load(root: Path) -> Act:
    info = (
        tomllib.loads((root / ACT_FILE).read_text(encoding="utf-8"))
        if (root / ACT_FILE).exists()
        else {}
    )
    act = Act(root, str(info.get("title", root.name)), info)
    found: dict[str, tuple[Statute, Path]] = {}
    for path in sorted(root.glob("*/*.yh")):
        for statute in read(path)[0]:
            if statute.section in found and found[statute.section][1] != path:
                first = found[statute.section][1]
                act.clashes.setdefault(statute.section, [first]).append(path)
            found.setdefault(statute.section, (statute, path))
    for section in sorted(found, key=_order):  # 34 before 100, 304 before 304A
        act.provisions[section], act.files[section] = found[section]
    return act


def acts(library: Path) -> dict[str, Act]:
    """Every Act under a library folder, by folder name. The folder may itself be one Act."""
    if (library / ACT_FILE).exists():
        return {library.name: load(library)}
    return {
        path.parent.name: load(path.parent)
        for path in sorted(library.glob(f"*/{ACT_FILE}"))
    }
