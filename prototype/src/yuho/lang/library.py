"""An Act as a folder: `act.toml`, and one folder per section with `statute.yh` and `source.txt`."""

import re
import tomllib
from dataclasses import dataclass, field
from datetime import date
from difflib import get_close_matches
from pathlib import Path

from .parse import SyntaxProblem, parse
from .tree import LANGUAGE, Statute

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


class ActError(ValueError):
    """What is wrong with an act.toml, said so its author can put it right."""


# the settings of an Act; any other name is kept as the Act's own information
_SETTINGS = {
    "title": "the Act's name",
    "strict": "whether every string must be the Act's own wording",
    "language": "the version of the language its files are written in",
    "source": "where the text was read",
    "url": "the address of that text",
    "version": "which version of the Act it is",
    "saved_on": "the day the text was saved",
    "jurisdiction": "where the Act is law",
    "licence": "the licence the text is reused under",
}


def settings(path: Path) -> dict[str, object]:
    """An act.toml, read and checked. A mistake in it is an error, never a silent default."""
    try:
        info = tomllib.loads(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError:
        raise ActError(f"{path}: this file is not UTF-8 text.") from None
    except tomllib.TOMLDecodeError as error:
        raise ActError(
            f"{path}: this is not valid TOML: {error}. Each line is name = value: words go "
            'in "quotation marks", and true or false are written bare, as in strict = true.'
        ) from None
    for name, value in info.items():
        if name == "saved_on" and isinstance(value, date):
            info[name] = value.isoformat()  # saved_on = 2026-12-25 is a date in TOML
        elif name == "strict":
            if not isinstance(value, bool):
                raise ActError(
                    f"{path}: strict must be true or false, written bare, but it is "
                    f"{value!r}. Write strict = true."
                )
        elif name in _SETTINGS:
            if not isinstance(value, str):
                raise ActError(
                    f"{path}: {name} is {_SETTINGS[name]}, so it must be words in "
                    f'quotation marks, but it is {value!r}. Write {name} = "…".'
                )
        elif near := get_close_matches(name, _SETTINGS, n=1, cutoff=0.7):
            raise ActError(
                f"{path}: “{name}” is not a setting of an Act. Did you mean “{near[0]}”, "
                f"{_SETTINGS[near[0]]}?"
            )
    saved = info.get("saved_on")
    if saved is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(saved)):
        raise ActError(
            f'{path}: saved_on is a date written year-month-day, such as "2026-12-25", '
            f"but it is {saved!r}."
        )
    wanted = info.get("language")
    if wanted is not None and wanted != LANGUAGE:
        raise ActError(
            f"{path}: this Act is written in version {wanted} of the language, and this "
            f"compiler reads version {LANGUAGE}. Use a version of Yuho that reads "
            f'{wanted}, or bring the files up to date and write language = "{LANGUAGE}".'
        )
    return info


def load(root: Path) -> Act:
    info = settings(root / ACT_FILE) if (root / ACT_FILE).exists() else {}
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
