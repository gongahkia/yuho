"""Language server for `.yh` files: diagnostics, hover, completion, outline and go-to-section.

It reads the file as the compiler does: the syntax tree says what the cursor is on, and the
lexer's tokens say what is being typed. Words in a quotation or a comment are never code.
"""

from pathlib import Path
from urllib.parse import unquote, urlparse

from lsprotocol import types
from pygls.lsp.server import LanguageServer

from .compile import Checked, check_text, find_source
from .export import KEYWORDS
from .ground import Finding
from .library import Act, ActError, load, root_of
from .parse import RESERVED, Token, tokens
from .tree import (
    ANY_OFFENCE,
    OUTCOMES,
    Element,
    Group,
    Illustration,
    Member,
    Span,
    Statute,
    Test,
    elements_of,
    limbs,
    named,
    punishments_of,
)

server = LanguageServer("yuho", "0.2.0")
_SEVERITY = {
    "error": types.DiagnosticSeverity.Error,
    "warning": types.DiagnosticSeverity.Warning,
    "info": types.DiagnosticSeverity.Information,
}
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
    source, wrong = find_source(path), None
    try:
        act = _act(uri)
    except ActError as error:  # shown in the file, since that is where the author is
        act, wrong = None, str(error)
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
    if wrong:
        checked.findings.insert(0, Finding("error", "ACT_FILE", wrong))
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


def _inside(span: Span | None, position: types.Position) -> bool:
    if span is None:
        return False
    at = (position.line + 1, position.character + 1)
    return (span.line, span.col) <= at <= (span.end_line, span.end_col)


def _under(text: str, position: types.Position) -> tuple[Token | None, Token | None]:
    """The token the cursor is on and the one before it. In a comment there is none."""
    at, before = (position.line + 1, position.character + 1), None
    for token in tokens(text)[0]:
        if token.kind == "end" or (token.span.line, token.span.col) > at:
            break
        if _inside(token.span, position):
            return token, before
        before = token
    return None, before


def _mentions(statute: Statute) -> list[tuple[Span, str]]:
    """Every place a provision names another section, read from its syntax tree."""
    found: list[tuple[Span, str]] = []
    trees = (*statute.elements, *(m for e in statute.exceptions for m in e.trees))
    for element in elements_of(trees):
        found += [(r.span, r.section) for r in element.refers]
        found += [(c.span, c.section) for c in element.cites]
    for factor in statute.factors:
        found += [(c.span, c.section) for c in factor.cites]
    for penalty in statute.penalties:
        found += [
            (p.span, p.section) for p in punishments_of(penalty.members) if p.section
        ]
    runs: tuple[Test | Illustration, ...] = (*statute.tests, *statute.illustrations)
    for run in runs:
        facts = [*run.given, *run.without]
        facts += [*getattr(run, "assume", ()), *getattr(run, "assume_not", ())]
        found += [(f.span, f.section) for f in facts if f.section]
        found += [(b.span, b.section) for b in run.binds if b.section]
        if run.expect is not None and run.expect.section:
            found.append((run.expect.span, run.expect.section))
    return [(span, section) for span, section in found if section != ANY_OFFENCE]


def _referred(checked: Checked, text: str, position: types.Position) -> str | None:
    """The section named where the cursor is, or None."""
    token, before = _under(text, position)
    if token is None or token.kind == "string":
        return None
    if token.kind == "section" and before is not None and before.value == "from":
        return token.value  # "words" from 255
    for statute in checked.statutes:
        for span, section in _mentions(statute):
            if _inside(span, position):
                return section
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
    text = ls.workspace.get_text_document(uri).source
    token, _ = _under(text, params.position)
    if token is None:
        return None
    word = token.value if token.kind == "word" else ""
    if (section := _referred(checked, text, params.position)) is not None:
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
        if not _inside(grounding.statute.span, params.position):
            continue  # a name means what its own provision says it means
        best = None
        for (
            quote
        ) in grounding.quotes.values():  # the smallest quoted item under the cursor
            named_here = word not in RESERVED and quote.name == word
            if _inside(quote.span, params.position) or named_here:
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
    text = ls.workspace.get_text_document(uri).source
    checked = _checked.get(uri) or _check(uri, text)
    section = _referred(checked, text, params.position)
    try:
        act = _act(uri) if section else None
    except ActError:
        return None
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
    text = ls.workspace.get_text_document(uri).source
    lines = text.split("\n")[: params.position.line + 1]
    lines[-1] = lines[-1][: params.position.character]
    return types.CompletionList(
        is_incomplete=False, items=_offered(checked, text, "\n".join(lines))
    )


def _offered(checked: Checked, text: str, typed: str) -> list[types.CompletionItem]:
    """What may come next, from the tokens typed so far. Nothing in a quotation or a comment."""
    read = [t for t in tokens(typed)[0] if t.kind != "end"]
    after = typed[read[-1].span.end :] if read else typed
    whole = next(
        (t for t in tokens(text)[0] if t.span.start < len(typed) < t.span.end), None
    )
    if "//" in after or "/*" in after or (whole and whole.kind in {"string", "doc"}):
        return []
    if read and read[-1].kind == "doc" and "\n" not in after:
        return []  # still on the note's line
    read = [t for t in read if t.kind != "doc"]
    if (
        read
        and read[-1].kind in {"word", "section"}
        and read[-1].span.end == len(typed)
    ):
        read.pop()  # the word being typed
    start = max(
        (i + 1 for i, t in enumerate(read) if t.kind == "punct" and t.value in "{};"),
        default=0,
    )
    statement = [t.value for t in read[start:]]
    first, last = (statement[0] if statement else ""), (read[-1] if read else None)
    variable, items = types.CompletionItemKind.Variable, []
    naming = list(statement)
    while naming and naming[-1] in {"breach", "part"}:
        naming.pop()
    if naming and naming[-1] == "not":
        naming.pop()
    dotted = len(read) > 1 and read[-1].value == "." and read[-2].kind == "section"
    if dotted and read[-2].value in checked.provisions:  # names of another section
        other = checked.provisions[read[-2].value]
        filling = "as" in statement  # `given A as 107.` wants a role
        items = [
            types.CompletionItem(name, kind=variable)
            for name in ([r.name for r in other.roles] if filling else named(other))
        ]
    elif last is not None and last.kind == "word" and last.value in {"of", "as"}:
        for statute in checked.statutes:  # a role: whose facts, or who fills it
            items += [
                types.CompletionItem(role.name, kind=variable, detail=role.text.value)
                for role in statute.roles
            ]
    elif first in {"given", "without", "assume"}:  # offer the names this file defines
        for statute in checked.statutes:
            items += [types.CompletionItem(n, kind=variable) for n in named(statute)]
    elif first == "expect":  # an outcome, or a part of this file to expect so or not so
        items = [
            types.CompletionItem(o, kind=types.CompletionItemKind.EnumMember)
            for o in OUTCOMES
        ]
        for statute in checked.statutes:
            items += [
                types.CompletionItem(name, kind=variable)
                for name in (*named(statute), *limbs(statute))
            ]
    elif naming and naming[-1] in {"refers", "includes", "or", "and", "cites", "from"}:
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
    return items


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
