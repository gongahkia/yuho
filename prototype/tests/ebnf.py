"""Read an EBNF grammar, draw sentences from it, and say whether tokens are a sentence."""

import random
import re
from functools import lru_cache
from pathlib import Path

from yuho.lang.parse import RESERVED, Token, tokens
from yuho.lang.tree import OUTCOMES

Node = tuple  # ("seq"|"alt", [nodes]) | ("opt"|"rep", node) | ("lit"|"ref", text)
_LEX = re.compile(r'\(\*.*?\*\)|\s+|("[^"]*")|([A-Za-z_]+)|([=|\[\]{}();])', re.S)
NAMES = ("alpha", "beta", "gamma", "delta", "theft_limb", "keeper", "knows", "takes")
SECTIONS = ("300", "304A", "26C(3)(a)", "9", "48J(4A)(b)")


def load(path: Path) -> dict[str, Node]:
    """The grammar's rules, by name."""
    found = [
        m.group(m.lastindex) for m in _LEX.finditer(path.read_text()) if m.lastindex
    ]
    rules: dict[str, Node] = {}
    at = 0

    def alternatives() -> Node:
        nonlocal at
        choices = [sequence()]
        while found[at] == "|":
            at += 1
            choices.append(sequence())
        return choices[0] if len(choices) == 1 else ("alt", choices)

    def sequence() -> Node:
        nonlocal at
        parts: list[Node] = []
        while found[at] not in {"|", ";", "]", "}", ")"}:
            word = found[at]
            at += 1
            if word in {"[", "{", "("}:
                inner = alternatives()
                at += 1  # its closing mark
                parts.append(
                    {"[": ("opt", inner), "{": ("rep", inner)}.get(word, inner)
                )
            elif word.startswith('"'):
                parts.append(("lit", word[1:-1]))
            else:
                parts.append(("ref", word))
        return parts[0] if len(parts) == 1 else ("seq", parts)

    while at < len(found):
        name = found[at]
        assert found[at + 1] == "=", f"expected = after {name}"
        at += 2
        rules[name] = alternatives()
        assert found[at] == ";", f"rule {name} is not closed"
        at += 1
    return rules


def _is(kind: str, token: Token) -> bool:
    """Whether a token is of one of the grammar's kinds of token."""
    word = token.kind == "word"
    if kind == "STRING":
        return token.kind == "string"
    if kind == "SECTION":
        return token.kind == "section"
    if kind == "NUMBER":
        return token.kind == "section" and token.value.isdigit()
    if kind == "MONEY":
        return token.kind == "money"
    if kind == "WORD":
        return word
    if kind == "NAME":
        return word and token.value not in RESERVED
    assert kind == "PART", kind
    return word and token.value not in RESERVED and token.value not in OUTCOMES


def sentence(rules: dict[str, Node], text: str, start: str = "file") -> bool:
    """Whether the text, read as tokens, is a sentence of the grammar."""
    read, problems = tokens(text)
    if problems:
        return False
    stream = [t for t in read if t.kind not in {"doc", "end"}]

    @lru_cache(maxsize=None)
    def ends(node: Node, at: int) -> frozenset[int]:
        kind, body = node
        if kind == "lit":
            hit = at < len(stream) and stream[at].value == body
            return (
                frozenset({at + 1})
                if hit and stream[at].kind in {"word", "punct"}
                else frozenset()
            )
        if kind == "ref" and body in rules:
            return ends(freeze(rules[body]), at)
        if kind == "ref":
            return (
                frozenset({at + 1})
                if at < len(stream) and _is(body, stream[at])
                else frozenset()
            )
        if kind == "alt":
            return frozenset(end for choice in body for end in ends(choice, at))
        if kind == "opt":
            return ends(body, at) | {at}
        if kind == "rep":
            seen, edge = {at}, {at}
            while edge:
                edge = {end for start in edge for end in ends(body, start)} - seen
                seen |= edge
            return frozenset(seen)
        reached = {at}
        for part in body:
            reached = {end for start in reached for end in ends(part, start)}
        return frozenset(reached)

    return len(stream) in ends(freeze(rules[start]), 0)


def freeze(node: Node) -> Node:
    """The same node with tuples for lists, so it can be remembered."""
    kind, body = node
    if kind in {"seq", "alt"}:
        return (kind, tuple(freeze(part) for part in body))
    return (kind, freeze(body)) if kind in {"opt", "rep"} else node


def draw(
    rules: dict[str, Node], rng: random.Random, start: str = "file", room: int = 9
) -> str:
    """A sentence of the grammar, as text, laid out one statement to a line."""
    words: list[str] = []

    def token(kind: str) -> str:
        if kind == "STRING":
            return f'"{rng.choice(NAMES)} words {rng.randrange(99)}"'
        if kind == "SECTION":
            return rng.choice(SECTIONS)
        if kind == "NUMBER":
            return str(rng.randrange(1, 40))
        if kind == "MONEY":
            return f"${rng.randrange(1, 900) * 1000:,}"
        return rng.choice(NAMES)

    def walk(node: Node, room: int) -> None:
        kind, body = node
        if kind == "lit":
            words.append(body)
        elif kind == "ref" and body in rules:
            walk(rules[body], room - 1)
        elif kind == "ref":
            words.append(token(body))
        elif kind == "alt":
            walk(min(body, key=_size) if room <= 0 else rng.choice(body), room)
        elif kind == "opt":
            if room > 0 and rng.random() < 0.5:
                walk(body, room)
        elif kind == "rep":
            for _ in range(rng.randrange(3) if room > 0 else 0):
                walk(body, room)
        else:
            for part in body:
                walk(part, room)

    def _size(node: Node) -> int:  # the fewest tokens a node can come to, roughly
        kind, body = node
        if kind in {"opt", "rep"}:
            return 0
        if kind in {"seq", "alt"}:
            sizes = [_size(part) for part in body]
            return sum(sizes) if kind == "seq" else min(sizes)
        return 1 if kind == "lit" or body not in rules else 3

    walk(rules[start], room)
    return lay_out(words)


def lay_out(words: list[str]) -> str:
    """Tokens as text: a new line after {, } and ; and nowhere else."""
    return "".join(word + ("\n" if word in {"{", "}", ";"} else " ") for word in words)
