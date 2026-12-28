"""Language server for `.yh` files: diagnostics, hover, completion, outline and go-to-section."""

import re
from pathlib import Path
from urllib.parse import unquote, urlparse

from lsprotocol import types
from pygls.lsp.server import LanguageServer

from .compile import Checked, check_text, find_source
from .export import KEYWORDS
from .library import Act, load, root_of
from .tree import OUTCOMES, Element, Group, Member, Span, limbs, named

server = LanguageServer("yuho", "0.2.0")
_SEVERITY = {
    "error": types.DiagnosticSeverity.Error,
    "warning": types.DiagnosticSeverity.Warning,
    "info": types.DiagnosticSeverity.Information,
}
_REFERS = re.compile(
    r"\b(?:refers|includes|or|and|cites|from|,)\s+(?:not\s+)?(?:breach\s+|part\s+)?(\d+[A-Z]*(?:\([0-9A-Za-z]+\))*)"
)
_checked: dict[str, Checked] = {}


def _range(span: Span | None, first_word: bool = False) -> types.Range:
    if span is None:
        return types.Range(types.Position(0, 0), types.Position(0, 1))
    start = types.Position(span.line - 1, span.col - 1)
    if first_word:  # a finding about the whole statute should not underline all of it
        return types.Range(start, types.Position(span.line - 1, span.col + 6))
    return types.Range(start, types.Position(span.end_line - 1, span.end_col - 1))


def _act(uri: str) -> Act | None:
    root = root_of(Path(unquote(urlparse(uri).path)))
    return load(root) if root else None


def _check(uri: str, text: str) -> Checked:
    path = Path(unquote(urlparse(uri).path))
    source, act = find_source(path), _act(uri)
    others = (
        {
            n: s
            for n, s in act.provisions.items()
            if act.files[n].resolve() != path.resolve()
        }
        if act
        else None
    )
    checked = check_text(
        text,
        str(path),
        source.read_bytes() if source else None,
        others,
        act is not None and act.strict,
        act.words if act else None,
    )
    _checked[uri] = checked
    return checked


def _publish(ls: LanguageServer, uri: str) -> None:
    checked = _check(uri, ls.workspace.get_text_document(uri).source)
    diagnostics = [
        types.Diagnostic(
            _range(f.span, f.code == "NOT_ENCODED"),
            f.message,
            _SEVERITY[f.severity],
            f.code,
            source="yuho",
        )
        for f in checked.findings
    ]
    ls.text_document_publish_diagnostics(
        types.PublishDiagnosticsParams(uri, diagnostics)
    )


@server.feature(types.TEXT_DOCUMENT_DID_OPEN)
def did_open(ls: LanguageServer, params: types.DidOpenTextDocumentParams) -> None:
    _publish(ls, params.text_document.uri)


@server.feature(types.TEXT_DOCUMENT_DID_CHANGE)
def did_change(ls: LanguageServer, params: types.DidChangeTextDocumentParams) -> None:
    _publish(ls, params.text_document.uri)


@server.feature(types.TEXT_DOCUMENT_DID_SAVE)
def did_save(ls: LanguageServer, params: types.DidSaveTextDocumentParams) -> None:
    _publish(ls, params.text_document.uri)


def _line(ls: LanguageServer, uri: str, position: types.Position) -> str:
    lines = ls.workspace.get_text_document(uri).source.splitlines()
    return lines[position.line] if position.line < len(lines) else ""


def _word(line: str, column: int) -> str:
    start = end = min(column, len(line))
    while start and (line[start - 1].isalnum() or line[start - 1] == "_"):
        start -= 1
    while end < len(line) and (line[end].isalnum() or line[end] == "_"):
        end += 1
    return line[start:end]


def _inside(span: Span | None, position: types.Position) -> bool:
    if span is None:
        return False
    at = (position.line + 1, position.character + 1)
    return (span.line, span.col) <= at <= (span.end_line, span.end_col)


def _referred(line: str, column: int) -> str | None:
    """The section a `refers` on this line names, when the cursor is on it."""
    for match in _REFERS.finditer(line):
        if match.start() <= column <= match.end():
            return match.group(1)
    return None


def _markdown(*parts: str) -> types.Hover:
    return types.Hover(
        types.MarkupContent(types.MarkupKind.Markdown, "\n\n".join(parts))
    )


@server.feature(types.TEXT_DOCUMENT_HOVER)
def hover(ls: LanguageServer, params: types.HoverParams) -> types.Hover | None:
    uri = params.text_document.uri
    checked = _checked.get(uri) or _check(
        uri, ls.workspace.get_text_document(uri).source
    )
    line = _line(ls, uri, params.position)
    word = _word(line, params.position.character)
    if (section := _referred(line, params.position.character)) is not None:
        target = checked.provisions.get(section)
        if target is None:
            return _markdown(
                f"Section {section} is not encoded here, so this is asked as a plain fact."
            )
        return _markdown(
            f"**Section {section}: {target.title}**",
            f"It names: {', '.join(named(target))}",
        )
    for grounding in checked.groundings:
        best = None
        for (
            quote
        ) in grounding.quotes.values():  # the smallest quoted item under the cursor
            if _inside(quote.span, params.position) or quote.name == word:
                size = (quote.span.end_line - quote.span.line) if quote.span else 0
                if best is None or size < best[0]:
                    best = (size, quote)
        if best and best[1].section:  # words quoted from another section
            quote = best[1]
            body = [
                f"**{quote.role.replace('_', ' ')}** `{quote.name}`",
                f"Section {quote.section} says: **{quote.text}**",
            ]
            return _markdown(*body, *([f"_Note:_ {quote.note}"] if quote.note else []))
        if best:
            quote, text = best[1], grounding.source.text
            start = len(text.encode()[: quote.anchors[0].start].decode())
            before = text[max(0, start - 60) : start].replace("\n", " ")
            body = [
                f"**{quote.role.replace('_', ' ')}** `{quote.name}`",
                f"Section {grounding.statute.section} says: …{before}**{quote.text}**…",
            ]
            return _markdown(*body, *([f"_Note:_ {quote.note}"] if quote.note else []))
    return _markdown(f"**{word}**: {KEYWORDS[word]}") if word in KEYWORDS else None


@server.feature(types.TEXT_DOCUMENT_DEFINITION)
def definition(
    ls: LanguageServer, params: types.DefinitionParams
) -> types.Location | None:
    """Jump from `refers 300` to the file that encodes section 300."""
    uri = params.text_document.uri
    section = _referred(_line(ls, uri, params.position), params.position.character)
    act = _act(uri) if section else None
    if act is None or section not in act.files:
        return None
    return types.Location(
        act.files[section].resolve().as_uri(),
        _range(act.provisions[section].span, True),
    )


@server.feature(
    types.TEXT_DOCUMENT_COMPLETION,
    types.CompletionOptions(trigger_characters=[" ", ",", "."]),
)
def completion(
    ls: LanguageServer, params: types.CompletionParams
) -> types.CompletionList:
    uri = params.text_document.uri
    checked = _checked.get(uri) or _check(
        uri, ls.workspace.get_text_document(uri).source
    )
    line = _line(ls, uri, params.position)[: params.position.character]
    words = line.split()
    first = words[0] if words else ""
    items: list[types.CompletionItem] = []
    dotted = re.search(r"(\d+[A-Z]*(?:\([0-9A-Za-z]+\))*)\.\w*$", line)
    if dotted and dotted.group(1) in checked.provisions:  # names of another section
        other = checked.provisions[dotted.group(1)]
        filling = re.search(r"\bas\s+[^;]*$", line)  # `given A as 107.` wants a role
        items = [
            types.CompletionItem(name, kind=types.CompletionItemKind.Variable)
            for name in ([r.name for r in other.roles] if filling else named(other))
        ]
    elif re.search(r"\b(?:of|as)\s+\w*$", line):  # a role: whose facts, or who fills it
        for statute in checked.statutes:
            items += [
                types.CompletionItem(
                    role.name,
                    kind=types.CompletionItemKind.Variable,
                    detail=role.text.value,
                )
                for role in statute.roles
            ]
    elif first in {"given", "without", "assume"}:  # offer the names this file defines
        for statute in checked.statutes:
            items += [
                types.CompletionItem(name, kind=types.CompletionItemKind.Variable)
                for name in named(statute)
            ]
    elif first == "expect":  # an outcome, or a part of this file to expect so or not so
        items = [
            types.CompletionItem(o, kind=types.CompletionItemKind.EnumMember)
            for o in OUTCOMES
        ]
        for statute in checked.statutes:
            items += [
                types.CompletionItem(name, kind=types.CompletionItemKind.Variable)
                for name in (*named(statute), *limbs(statute))
            ]
    elif re.search(
        r"\b(?:refers|includes|or|and|cites|from)\s+(?:not\s+)?(?:breach\s+|part\s+)?$",
        line,
    ):
        items = [
            types.CompletionItem(
                number, kind=types.CompletionItemKind.Reference, detail=other.title
            )
            for number, other in checked.provisions.items()
        ]
    else:
        items = [
            types.CompletionItem(
                w, kind=types.CompletionItemKind.Keyword, documentation=t
            )
            for w, t in KEYWORDS.items()
        ]
    return types.CompletionList(is_incomplete=False, items=items)


@server.feature(types.TEXT_DOCUMENT_DOCUMENT_SYMBOL)
def symbols(
    ls: LanguageServer, params: types.DocumentSymbolParams
) -> list[types.DocumentSymbol]:
    uri = params.text_document.uri
    checked = _checked.get(uri) or _check(
        uri, ls.workspace.get_text_document(uri).source
    )

    def outline(member: Member) -> types.DocumentSymbol:
        span = _range(member.span)
        if isinstance(member, Group):
            children = [outline(inner) for inner in member.members]
            return types.DocumentSymbol(
                member.combinator, types.SymbolKind.Array, span, span, children=children
            )
        assert isinstance(member, Element)
        return types.DocumentSymbol(
            member.name, types.SymbolKind.Field, span, span, detail=member.kind
        )

    def leaf(
        name: str, kind: types.SymbolKind, span: Span, detail: str
    ) -> types.DocumentSymbol:
        return types.DocumentSymbol(
            name, kind, _range(span), _range(span), detail=detail
        )

    found = []
    for statute in checked.statutes:
        span = _range(statute.span)
        children = [outline(member) for member in statute.elements]
        children += [
            leaf(e.name, types.SymbolKind.Event, e.span, e.force)
            for e in statute.effects
        ]
        children += [
            leaf(e.label, types.SymbolKind.Interface, e.span, "exception")
            for e in statute.exceptions
        ]
        children += [
            leaf(
                f"illustration {i.label or number}",
                types.SymbolKind.Method,
                i.span,
                f"expects {i.expect.text}" if i.expect else "quoted, not run",
            )
            for number, i in enumerate(statute.illustrations, 1)
        ]
        children += [
            leaf(t.name, types.SymbolKind.Method, t.span, "test") for t in statute.tests
        ]
        found.append(
            types.DocumentSymbol(
                f"{statute.section} {statute.title}",
                types.SymbolKind.Class,
                span,
                span,
                detail=statute.kind.replace("_", " "),
                children=children,
            )
        )
    return found


def main() -> None:
    server.start_io()
