import re
from collections import Counter
from collections.abc import Callable, Iterator
from itertools import pairwise
from typing import Literal

from .action_scope import ActionScope, action_scope, action_scopes, independent_actions
from .actor_roster import (
    PENALTY_UNRESOLVED,
    ROSTER_UNRESOLVED,
    offence_roster,
    roster_opening,
)
from .assessment_ownership import has_assessment_wording, standalone_defence
from .claim_scope import WrittenClaim, source_claims
from .citations import (
    GROUPED_SECTION_CITATION,
    OTHER_PROVISION,
    SECTION_CITATION,
    SUBSECTION_CITATION,
    SUBSECTION_ID,
    citation_mentions,
    path_citations,
)
from .conduct_ownership import has_conduct_qualification
from .diagnostics import CompilerError
from .earlier_rules import has_earlier_reference
from .enrich import is_complete_penalty_effect
from .extract import (
    DEFINITION_SEQUENCE_ALTERNATIVE,
    Evidence,
    ExtractionProposal,
    Selection,
    _resolve_candidate,
    action_scope_segments,
    citation_segments,
    clause_segments,
    ground_proposal,
    inline_scope_segments,
    interrupted_verb_segments,
    modal_sentence_segments,
    numbered_scope_segments,
    record_paragraph_segments,
    sentencing_segments,
    single_rule_segments,
    temporal_sentence_segments,
)
from .group_recovery import recover_group_scope
from .illustrations import (
    find_illustrations,
    interleaved_illustration_spans,
    prefix_before_illustrations,
)
from .layout import (
    MAX_RULE_CHARACTERS,
    MAX_SCOPE_BLOCKS,
    NUMBERED_EXCEPTION,
    ORDINAL_EXCEPTION,
    TRAILING_NUMERIC_FRAGMENT,
    complete_subsections,
    illustration_boundary,
    inline_paragraphs,
    inline_subsections,
    schedule_entries,
    subsection_markers,
)
from .layout import NUMBERED_SUBSECTION as _SUBSECTION
from .layout import SECTION_HEADING as _SECTION
from .modal import (
    EMBEDDED_QUESTION,
    MODAL_VERB,
    QUESTION_VERB,
    SIMPLE_SUBJECT,
    bounded_claims,
    complete_clause_fragment,
    complete_simple_test,
    declared_state,
    effect_mode,
    shared_receipt,
)
from .numbered_scope import (
    NumberedPart,
    SubsectionRestriction,
    numbered_parts,
    subsection_restrictions,
)
from .provision_parts import Description
from .record_scope import RecordClaim, record_body, record_claim, record_paragraphs
from .rule_draft import RULE_LOG, Test
from .rule_draft import Draft as _Draft
from .rule_draft import except_when as _except_when
from .rule_draft import guarded as _guarded
from .rule_draft import leaf as _leaf
from .rule_draft import test_group as _test_group
from .rule_passage import Passage
from .scope_wording import has_scope_wording
from .sentencing_scope import (
    PENALTY_INTERACTION_UNRESOLVED,
    sentencing_clauses,
    unresolved_offence_tiers,
)
from .single_rule import selection_rule
from .source import Anchor
from .written_provisions import written_provisions
from .structured_rules import (
    append_local_actions,
    propose_contextual_consent,
    propose_dispersal_context,
    propose_sentencing_context,
    propose_specified_offences,
    propose_structured,
)
from .temporal_scope import TemporalFrame, sentence_regions, temporal_frame

RULES_VERSION = "yuho.rules-baseline/v382"

# This baseline treats accepted clause text as opaque. It only extracts the
# relationships in these templates and abstains on unfamiliar scope markers.
_SCOPE = re.compile(
    r"\b(and|or|nor|not|but|if|unless|except|otherwise|provided|subject|only|who|which|"
    r"that|where|when|until|after|before|without|despite|however|must|may|shall|either|neither)\b",
    re.I,
)
_PLAIN_WORDING = r"\w[\w \t\u00a0\u202f'’\-]*"
_PLAIN = re.compile(_PLAIN_WORDING)
_WRAPPED_PLAIN = re.compile(rf"{_PLAIN_WORDING}(?:\r?\n[ \t]*{_PLAIN_WORDING})*")
_EFFECT = re.compile(
    r"(.+?)\s+((?:must|shall)\s+not|must|shall|may)\s+(.+)", re.I | re.S
)
_DEFINITION = re.compile(
    r'("[^"\r\n]+"|“[^”\r\n]+”)\s+(means|includes|excludes)\s+(.+)', re.I
)
_DEFINITION_INTRO = r"The\s+(?:words?|expression|term)\s+"
_DEFINITION_TERM = r'(?P<term>"[^"\r\n]+"|“[^”\r\n]+”)'
_INTRODUCED_DEFINITION = re.compile(
    rf"(?P<intro>{_DEFINITION_INTRO})?{_DEFINITION_TERM}"
    r"(?:,\s*(?P<relation>in\s+relation\s+to\s+[^,;:\r\n]+),)?\s+"
    r"(?P<mode>means|includes|excludes|denotes?|has\s+the\s+same\s+meaning\s+as\s+in)\s+"
    r"(?P<meaning>[^;:\r\n“”\"]+)",
    re.IGNORECASE,
)
_DEFINITION_LIST = re.compile(
    rf"{_DEFINITION_INTRO}{_DEFINITION_TERM}\s+includes,\s*"
    r"(?P<base>in\s+addition\s+to\s+[^:;—–\r\n]+?)\s*[—–:]",
    re.IGNORECASE,
)
_CONTEXT_EXCEPTION = re.compile(
    r"(?P<meaning>.+?),\s*(?P<cue>unless\s+the\s+contrary\s+appears\s+from\s+the\s+context)",
    re.IGNORECASE,
)
_DEFINITION_EXCLUSION = re.compile(
    r"(?P<meaning>.+?),\s*(?P<cue>other\s+than|but\s+does\s+not\s+include)\s+"
    r"(?P<test>(?:a|an|any|the)\s+[^,;]+)",
    re.IGNORECASE,
)
_EMBEDDED_DEFINITION_WORDING = re.compile(
    r",\s*if\s+taken\s+as\s+a\s+whole,|\bmade\s+before\s+a\s+public\s+servant\b",
    re.IGNORECASE,
)
_DEFINITION_SCOPE_CUE = re.compile(
    r"\b(?:if|only\s+if|unless|when|where|until|after|before|except|provided\s+that|"
    r"subject\s+to|despite|notwithstanding|otherwise|however|other\s+than|"
    r"not\s+only|must|may|shall)\b",
    re.IGNORECASE,
)
_DEFINITION_ACT = re.compile(r"(?:the\s+)?(?P<act>[A-Z][\w ’'&,-]+\sAct\s+\d{4})")
_SUBJECT_TO = re.compile(r"(subject\s+to\s+(section\s+[0-9]+[A-Z]?)),\s*(.+)", re.I)
_IF = re.compile(r"(if\s+([^,]+)),\s*(.+)", re.I | re.S)
_TRAILING_IF = re.compile(r"(?P<effect>.+?)\s+(?P<guard>if\s+(?P<test>[^,;]+))", re.I)
_LIMITED_EFFECT = re.compile(
    r"(?P<effect>.+?)(?:,\s*|\s+)(?P<modifier>"
    r"(?P<cue>unless|only\s+if|conditional\s+(?:on|upon))\s+(?P<test>.+))",
    re.I,
)
_CONSENT_TEST = re.compile(
    r"(?:(?:the|an?|any|prior|written)\s+){0,3}"
    r"(?:consent|approval|leave|authori[sz]ation)(?:\s+(?:of|from)\s+\S.*)?",
    re.I,
)
_CONNECTOR = re.compile(r"\s+(and|or)\s+", re.I)
_COPULA = re.compile(r"(.+?)\s+(is|are)\s+(.+)", re.I | re.S)
_NEGATED = re.compile(r"(.+?\s+(?:is|are))\s+(not\s+(.+))", re.I | re.S)
_AMBIGUOUS = re.compile(
    r"\b(?:and|or)\b[^.]*\b(?:who|which|that)\b|\bmay\s+not\b", re.I
)
_DETACHED_ITEM = re.compile(r"\([a-z]\)\s+(?:that|if|unless|subject\s+to)\b", re.I)
_QUALIFYING_PHRASE = re.compile(
    r"\b(?:in\s+case|in\s+the\s+event|on\s+condition|as\s+long\s+as|"
    r"other\s+than|conditional\s+(?:on|upon)|on\s+the\s+condition)\b",
    re.I,
)
_PARAGRAPH = re.compile(r"^([ \t]*)\(([a-z])\)[^\S\r\n]+", re.MULTILINE)
_OTHER_INLINE_MARKER = re.compile(r"(?<!\S)\((?:\d+[A-Z]?|[ivx]{2,})\)[^\S\r\n]+")
_AND_TAIL = re.compile(r";[^\S\r\n]+and$", re.IGNORECASE)
_PROVISION_SECTION = re.compile(r"(\d+[A-Z]*)(?=\(|$)", re.IGNORECASE)
_RELATIVE_SCOPE = re.compile(
    r"\b(?:this\s+section|(?:preceding|previous|following)\s+subsection)\b",
    re.IGNORECASE,
)
_CITED_LIST_SUBJECT = re.compile(
    r"(?:the|an?)\s+[\w'’–-]+(?:\s+[\w'’–-]+)*?\s+mentioned\s+in\s+",
    re.IGNORECASE,
)
_REQUIRED_ITEM = re.compile(r"must(?!\s+not\b)\s+([^.!?;]+)", re.IGNORECASE)
_SHARED_PRESCRIPTION = re.compile(
    r"(.+?),(?:[^\S\r\n]*\r?\n)+([ \t]*)(as\s+may\s+be\s+prescribed\.)",
    re.IGNORECASE | re.DOTALL,
)
_PRESUMPTION_LEAD = re.compile(r"(?:where|when)\s+([^,\r\n]+)", re.IGNORECASE)
_CLOSING_PRESUMPTION = re.compile(
    r"(.+?),(?:[^\S\r\n]*\r?\n)+([ \t]*)(it\s+is\s+presumed\s+that\s+[^,\r\n]+),"
    r"\s*(unless\s+([^,.;\r\n]+))\.",
    re.IGNORECASE | re.DOTALL,
)
_ACTION_BAR = re.compile(r"no\s+action\s+shall\s+be\s+brought\s+against", re.IGNORECASE)
_DEDENTED_TAIL = re.compile(r"([^\r\n]+,)(?:[^\S\r\n]*\r?\n)+([ \t]*)([^\r\n]+)")
_WRITING_EXCEPTION = re.compile(
    r"unless\s+([^,.;]+),\s+or\s+([^,.;]+),\s+(is\s+in\s+writing)\s+and\s+"
    r"(signed)\s+by\s+([^,.;]+?)\s+or\s+([^,.;]+)",
    re.IGNORECASE,
)
_CONTINUING_CONDITION = re.compile(
    r"([^,]+),\s+((?:the|his|her|their)\s+[^,]+?\s+remaining\s+[^,]+)", re.IGNORECASE
)
_SUBSECTION_EXCLUSION = re.compile(
    rf"(subsection\s+({SUBSECTION_ID}))\s+(does\s+not\s+apply\s+to)\s+([^.;\r\n]+)\.",
    re.IGNORECASE,
)
_ACT_UNDER = re.compile(r"\bunder\s+(?:the\s+)?([A-Z][^.;\r\n]*?\bAct\s+\d{4})$")
_REGULATIONS_DEFINITION = re.compile(
    r"(?P<permission>[^,.;]+?\s+may\s+make\s+regulations\s+(?:providing\s+for|prescribing)\s+"
    r"(?P<description>[^.;]+)),\s+and\s+(?:an?|the)\s+"
    r'(?P<term>"[^"\r\n]+"|“[^”\r\n]+”)\s+in\s+'
    rf"(?P<citation>subsection\s+(?P<label>{SUBSECTION_ID}))\s+"
    r"(?P<cue>means)\s+(?P<meaning>[^.;]+\.)",
    re.IGNORECASE,
)
_PASSIVE_PROCESS_MODAL = re.compile(
    r"\bby\s+which\s+[^,.;]+?\s+(?P<modal>may)\s+be\s+\w+ed\b", re.IGNORECASE
)
_SUCH_REGULATIONS = re.compile(r"\b(such\s+regulations)\.$", re.IGNORECASE)
_REBUTTABLE_DIRECTION = re.compile(
    r"(?:where|when)\s+([^,\r\n]+),\s+([^,\r\n]+?\s+is\s+to\s+presume),\s+"
    r"(unless\s+([^,\r\n]+)),\s+(that\s+[^.;\r\n]+\.)",
    re.IGNORECASE,
)
_DEADLINE_LEAD = re.compile(
    r"(subject\s+to\s+(this\s+section)\s+and\s+(section\s+(\d+[A-Z]*))),\s+"
    r"([^,;]+?\s+must\s+[^;]+?\bwithin)\s+[—–:]",
    re.IGNORECASE,
)
_DEADLINE_BRANCH = re.compile(
    r"(\d+\s+(?:days?|weeks?|months?|years?))\s+in\s+the\s+case\s+of\s+([^.;]+)",
    re.IGNORECASE,
)
_EXTENSION_LEAD = re.compile(
    r"([^.;]+?\s+may\s+extend\s+[^.;]+?)\s+[—–:]", re.IGNORECASE
)
_APPLICATION_GROUND = re.compile(
    r"(upon\s+an\s+application\b[^,]+),\s+if\s+([^,.;]+)", re.IGNORECASE
)
_CLASS_GROUND = re.compile(r"in\s+respect\s+of\s+[^,.;]+", re.IGNORECASE)
_COMPOUNDING_CAP_LEAD = re.compile(
    r"([^,.;]+?\s+may\s+compound\s+[^,.;]+?)\s+"
    r"((?:which|that)\s+is\s+prescribed\s+as\s+a\s+compoundable\s+offence)\s+"
    r"(by\s+collecting\s+from\s+"
    r"((?:a|the)\s+person\s+reasonably\s+suspected\s+of\s+having\s+committed\s+the\s+offence)"
    r"\s+a\s+sum\s+not\s+exceeding\s+the\s+lower\s+of\s+the\s+following:)",
    re.IGNORECASE,
)
_FIXED_COMPOUNDING_CAP = re.compile(
    r"(?P<power>(?:the|an?)\s+[^,.;\r\n]+?\s+may\s+compound\s+any\s+(?:such\s+)?"
    r"offence\s+under\s+(?:this\s+Act|Part\s+\d+[A-Z]*))\s+"
    r"(?P<eligible>(?:which|that)\s+is\s+prescribed\s+as\s+a\s+compoundable\s+offence"
    r"|as\s+may\s+be\s+prescribed\s+as\s+being\s+an\s+offence\s+which\s+may\s+be\s+compounded)\s+"
    r"(?P<collection>by\s+(?:accepting|collecting)\s+from\s+"
    r"(?P<suspect>(?:a|the)\s+person\s+reasonably\s+suspected\s+of\s+"
    r"(?:committing|having\s+committed)\s+(?:that|the)\s+offence)"
    r"\s+a\s+sum\s+not\s+exceeding\s+\$(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{2})?)\.",
    re.IGNORECASE,
)
_FINE_FRACTION = re.compile(
    r"[^,.;]+?\s+of\s+the\s+(?:amount\s+of\s+the\s+)?maximum\s+fine\b[^,.;]*",
    re.IGNORECASE,
)
_COMPOUNDING_PAYMENT = re.compile(
    r"(on\s+payment\s+of\s+(the\s+sum\s+of\s+money)),\s+"
    r"(no\s+further\s+proceedings\s+(?:are\s+to|may)\s+be\s+taken\b[^.;]+)\.",
    re.IGNORECASE,
)
_COMPOSITION_DEEMING = re.compile(
    r"(?P<people>The\s+[^,.;\r\n]+(?:,\s+[^,.;\r\n]+)*\s+are),\s+"
    r"(?P<scope>in\s+relation\s+to\s+their\s+[^.;\r\n]+?\s+of\s+payment\s+of\s+"
    r"composition\s+sums\s+under\s+this\s+section),\s+"
    r"(?P<status>deemed\s+to\s+be\s+public\s+officers\s+for\s+the\s+purposes\s+of\s+"
    r"the\s+(?P<act>[^,.;\r\n]+?\s+Act\s+\d{4})),\s+and\s+"
    r"(?P<application>(?P<citation>section\s+\d+[A-Z]*\s+of\s+that\s+Act)\s+"
    r"applies\s+to\s+these\s+persons\s+even\s+though\s+they\s+[^.;\r\n]+)\.",
    re.IGNORECASE,
)
_TRAILING_SECTION_FRAGMENT = re.compile(r"(?<=\.)\r?\n[ \t]*\[[1-9][0-9]{0,3}[A-Z]?\Z")
_LAPSE_LEAD = re.compile(
    r"([^.;\r\n]+?\s+automatically\s+lapses)\s*[—–:]", re.IGNORECASE
)
_TIMED_LAPSE_GROUND = re.compile(
    r"(if\s+[^,.;]+),\s+(at\s+the\s+end\s+of\s+[^,.;]+)", re.IGNORECASE
)
_REVOCATION_IF = re.compile(
    r"([^.;]+?\s+may(?:\s*,\s*[^,.;]+,)?\s+revoke\s+[^.;]+?)\s+"
    r"(if\s+[^.;]+)\.",
    re.IGNORECASE,
)
_LAPSE_ON_REVOCATION = re.compile(
    r"(where\s+[^,.;]+?\s+revoked\s+[^,.;]+),\s+"
    r"([^.;]+?\s+automatically\s+lapses)\.",
    re.IGNORECASE,
)
_FAILURE_OFFENCE = re.compile(
    r"([^,.;]+?)\s+(commits\s+an\s+offence)\s+if\s+the\s+person,\s*"
    r"(without\s+reasonable\s+excuse),\s*(fails\s+to\s+comply\s+with\s+[^,.;]+)\.",
    re.IGNORECASE,
)
_CONVICTION_LIABILITY = re.compile(
    r"(a\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+[^,.;]+?)\s+"
    r"(shall\s+be\s+liable)\s+(on\s+conviction)\s+(to\s+[^;\r\n]+)\.",
    re.IGNORECASE,
)
_OFFENCE_NAME_WORD = r"[^\W\d_]+(?:-[^\W\d_]+)*"
_OFFENCE_NAME_QUALIFIER = re.compile(
    r"\b(?:a|an|the|any|offences?|against|by|under|with|while|during|"
    r"for|from|to|at|in|on|as|being)\b",
    re.IGNORECASE,
)
_OFFENCE_PUNISHMENT = re.compile(
    rf"(?P<trigger>whoever\s+(?:commits\s+(?:an?\s+)?(?P<name>{_OFFENCE_NAME_WORD}(?:\s+{_OFFENCE_NAME_WORD}){{0,4}})"
    r"|(?P<verb>[^\W\d_]+s)(?:\s+by\s+[^\W\d_]+)?))\s+"
    r"(?:(?P<finding>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+and\s+)?"
    r"(?P<sanctions>shall\s+be\s+punished\s+with\s+.+)",
    re.IGNORECASE | re.DOTALL,
)
_OFFENCE_CONDUCT = re.compile(
    rf"(?:is\s+a\s+member\s+of|(?:{_OFFENCE_NAME_WORD}ly\s+)?{_OFFENCE_NAME_WORD}s)\s+"
    r"(?:(?:a|an|the|any)\s+\w|another\b|(?:grievous\s+)?hurt\b).*$",
    re.IGNORECASE,
)
_CONDUCT_PUNISHMENT = re.compile(
    r"(?P<subject>whoever)(?:,\s*(?P<exception>except\s+in\s+the\s+cases?\s+"
    r"provided\s+for\s+by\s+(?P<ids>sections?\s+\d+[A-Z]*(?:\s+or\s+\d+[A-Z]*)?)),)?\s+"
    r"(?P<conduct>[^,.;\r\n]+?)(?:,\s*(?P<condition>if\s+(?P<test>[^,.;\r\n]+)))?"
    r",?\s+(?P<sanctions>shall\s+be\s+punished\s+with\s+.+)",
    re.IGNORECASE,
)
_CONDUCT_SCOPE_CUE = re.compile(
    r"\b(?:while|during|despite|until|after|before|knowing|intending|commits)\b",
    re.IGNORECASE,
)
_FAULT_PUNISHMENT = re.compile(
    r"(?P<conduct>whoever\s+[^.;:\r\n]+?),\s*"
    r"(?P<fault>(?:knowing|intending|having\s+(?:good\s+)?reason\s+to\s+believe)\s+[^,.;:\r\n]+),\s*"
    r"(?P<sanctions>shall\s+be\s+punished\s+with\s+.+)",
    re.IGNORECASE,
)
_SINGLE_FAULT = re.compile(
    r"(?:knowing\s+(?:that\s+|it\s+to\s+be\s+)|intending\s+(?:to\s+|that\s+)|"
    r"having\s+(?:good\s+)?reason\s+to\s+believe\s+that\s+)\S.+",
    re.IGNORECASE,
)
_FAULT_ALTERNATIVES = re.compile(
    r"(?:(?P<knowledge>knowing)\s+or\s+(?P<belief>having\s+(?:good\s+)?reason\s+to\s+believe)|"
    r"(?P<intent>intending)\s+or\s+(?P<likelihood>knowing\s+it\s+to\s+be\s+likely))"
    r"\s+(?P<proposition>that\s+\S.+)",
    re.IGNORECASE,
)
_FAULT_BOUNDARY = re.compile(
    r"\b(?:knowing|intending|knows|intends|having\s+(?:good\s+)?reason\s+to\s+believe|"
    r"with\s+(?:the\s+)?inten(?:t|tion))\b",
    re.IGNORECASE,
)
_SECTION_ALTERNATIVE_LABEL = re.compile(r"\d+[A-Z]*", re.IGNORECASE)
_COURT_SENTENCING = re.compile(
    r"(?P<trigger>where\s+[^;\r\n]+?\s+is\s+convicted\b[^;\r\n]*?),\s+"
    r"(?P<effect>the\s+court\s+may\s+sentence\s+[^;\r\n]+)\.",
    re.IGNORECASE,
)
_SECTION_NONAPPLICATION = re.compile(
    r"(?P<lead>This\s+section\s+does\s+not\s+apply\s+where)\s+(?P<test>[^;\r\n]+)\.",
    re.IGNORECASE,
)
_JURISDICTION_LEAD = re.compile(
    r"Despite\s+anything\s+to\s+the\s+contrary\s+in\s+[^\r\n;]+[—–:]", re.IGNORECASE
)
_JURISDICTION_ITEM = re.compile(
    r"a\s+[\w ’'-]+?\s+Court\s+has\s+jurisdiction\s+to\s+try\s+the\s+offences?\s+"
    r"in\s+subsection\s+\(1\)(?:,\s*where\s+[^;\r\n]+,)?\s+and\s+has\s+power\s+"
    r"to\s+impose\s+the\s+full\s+punishment\s+provided\s+under\s+that\s+subsection\s+"
    r"in\s+respect\s+of\s+those\s+offences",
    re.IGNORECASE,
)
_SECTION_DEFINITIONS = re.compile(r"In\s+this\s+section\s*[—–:]\s*", re.IGNORECASE)
_DEFINITION_HEAD = re.compile(
    r'^["“][^"”\r\n]+["”](?:,\s*[^,\r\n]+,)?\s+(?:means|includes|excludes|has\s+the\s+meaning)\b',
    re.IGNORECASE,
)
_NUMBERED_EXPLANATION = re.compile(r"Explanation\s+([1-9]\d*)\.[—–]", re.IGNORECASE)
_ALTERNATIVE_CONDUCT_PUNISHMENT = re.compile(
    rf"(?P<trigger>Whoever\s+(?:{_OFFENCE_NAME_WORD}ly\s+)?{_OFFENCE_NAME_WORD}s"
    rf"\s+or\s+{_OFFENCE_NAME_WORD}s\s+[^,;\r\n]+),\s+"
    r"(?P<sanctions>shall\s+be\s+punished\s+with\s+.+)",
    re.IGNORECASE,
)
_INTERRUPTED_PUNISHMENT = re.compile(
    r"(?P<trigger>whoever\s+\w[^,;:.!?()—–]*?)\s*,?\s+"
    r"(?P<modal>shall),\s*(?P<condition>(?:if|where)\s+(?P<test>\w[^,;:.!?()—–]*?))\s*,\s*"
    r"(?P<sanction>be\s+punished\s+with\s+.+)",
    re.IGNORECASE | re.DOTALL,
)
_INTERRUPTED_PUNISHMENT_SCOPE = re.compile(
    r"\b(?:if|where|when|unless|except|despite|notwithstanding|otherwise|however|only|"
    r"whether|until|either|neither|nor|subject\s+to|provided\s+that|shall|must|may)\b",
    re.IGNORECASE,
)
_INTERRUPTED_TRIGGER_JOIN = re.compile(
    r"\b(?:and|or(?!\s+(?:an?|any|the)\s))\b", re.IGNORECASE
)
_PUNISHMENT_EVENT = r"the\s+offence\s+of\s+\w[\w\s'’‐‑-]*?"
_BRANCHED_PUNISHMENT = re.compile(
    r"(?P<trigger>whoever\s+\w[^;:.!?()—–]*?),\s*(?P<modal>shall),\s*"
    rf"(?P<positive>if\s+(?P<event>{_PUNISHMENT_EVENT})\s+is\s+committed"
    r"\s+in\s+consequence\s+of\s+(?P<cause>\w[^,;:.!?()—–]*?))\s*,\s*"
    r"(?P<first>(?P<verb>be\s+punished)\s+with\s+[^;]+);\s*"
    rf"and\s+(?P<negative>if\s+(?P<other_event>{_PUNISHMENT_EVENT})"
    r"\s+is\s+not\s+committed)\s*,\s*(?P<second>with\s+.+)",
    re.IGNORECASE | re.DOTALL,
)
_DISCLOSURE_DUTY = re.compile(
    r"([^,.;]+?\s+is\s+not\s+excused\s+from\s+giving\s+[^,.;]+?)\s+"
    r"(on\s+the\s+ground\s+that\s+the\s+disclosure\s+of\s+[^,.;]+)\.",
    re.IGNORECASE,
)
_INCRIMINATION_CLAIM = re.compile(
    r"where\s+[^,.;]+?\s+claims,\s+before\s+giving\s+[^,.;]+,\s+"
    r"that\s+the\s+disclosure\s+of\s+[^,.;]+?\s+might\s+tend\s+to\s+incriminate\s+[^,.;]+",
    re.IGNORECASE,
)
_ADMISSIBILITY_TAIL = re.compile(
    r"(is\s+not\s+admissible\s+in\s+evidence\s+[^,.;]+?\s+criminal\s+proceedings)\s+"
    r"(other\s+than\s+(proceedings\s+for\s+an\s+offence\s+under\s+[^,.;]+))\.",
    re.IGNORECASE,
)
_DURATION = r"\d+\s+(?:days?|weeks?|months?|years?)"
_PERIOD_DEFAULT = re.compile(
    rf"(in\s+[^,.;]+),\s+([^,.;]+?\bperiod\s+shall\s+be\s+{_DURATION}\s+"
    r"or\s+such\s+shorter\s+period\s+as\s+may\s+be\s+specified\s+in\s+[^,.;]+)\.",
    re.IGNORECASE,
)
_PERIOD_DEEMING = re.compile(
    r"where\s+(any\s+instrument\s+[^,.;]+?)\s+(refers\s+to\s+[^,.;]+?)\s+or\s+"
    rf"(specifies\s+[^,.;]+?\s+exceeds\s+{_DURATION}),\s+"
    rf"([^,.;]+?\bperiod\s+shall\s+be\s+deemed\s+to\s+be\s+a\s+period\s+of\s+{_DURATION})\.",
    re.IGNORECASE,
)
_INSTRUMENT_SCOPE = re.compile(
    r"this\s+section\s+shall\s+apply\s+in\s+relation\s+to\s*[—–:]",
    re.IGNORECASE,
)
_EFFECTIVE_DATE = r"on\s+or\s+after\s+\d{1,2}\s+[A-Za-z]+\s+\d{4}"
_SPECIAL_INSTRUMENT = re.compile(
    r"(any\s+instrument\s+[^,.;]+?)\s+"
    rf"(where\s+the\s+instrument\s+[^,.;]+?\s+takes\s+effect\s+{_EFFECTIVE_DATE})",
    re.IGNORECASE,
)
_OTHER_INSTRUMENT = re.compile(
    rf"any\s+other\s+instrument\s+taking\s+effect\s+{_EFFECTIVE_DATE}\.",
    re.IGNORECASE,
)
_READING_LEAD = re.compile(
    r"(unless\s+((?:the|a)\s+contrary\s+intention\s+appears)),\s+if\s+([^,.;\r\n]+?)"
    r"\s+then\s+(for\s+that\s+[^,.;\r\n—–:]+?)\s*[—–:]",
    re.IGNORECASE,
)
_READING_CLAUSE = re.compile(
    r"((?:a|the)\s+reference\s+[^.;\r\n]+?)\s+(is)"
    r"(?:,\s+(unless\s+([^,;\r\n]+)),\s*|\s+)(to\s+be\s+read\s+as\s+[^.;\r\n]+)",
    re.IGNORECASE,
)
_READING_CASE = re.compile(
    r"(in\s+the\s+case\s+of\s+[^.;\r\n]+?)\s+[—–:]\s+(after\s+[^.;\r\n]+)",
    re.IGNORECASE,
)
_ROMAN_LABELS = ("i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x")
_ROMAN_ITEM = re.compile(r"^([ \t]*)\(([ivx]+)\)[^\S\r\n]+", re.MULTILINE)
_LIST_EXCEPTION = re.compile(
    r"(?:(In[^\S\r\n]+[^,]+),\s*)?(unless[^\S\r\n]+(.+))", re.IGNORECASE
)
_CONTRARY_INTENTION = re.compile(
    r"(?:a|the)\s+contrary\s+intention\s+appears", re.IGNORECASE
)
_LIST_PRECEDENCE = re.compile(
    r"(subject\s+to\s+(section\s+(\d+[A-Z]*)(?:\([\da-z]+\))*))"
    r"(?:,\s*(no[^\S\r\n]+[\w \t\u00a0\u202f-]+))?",
    re.IGNORECASE,
)
_LIST_PROHIBITION = re.compile(
    r"((?:in\s+respect\s+of|to)\s+.+?)\s+(shall\s+be\s+.+)", re.IGNORECASE
)
_LEADING_TEST = re.compile(r"(?:if|when|where)\b", re.IGNORECASE)
_TEST_WORDING = r"(?:[^,()]|\([^()]*\))+?"
_LEADING_TEST_BODY = re.compile(
    rf"((?:if|when|where)\s+{_TEST_WORDING},)\s*(?:then,\s*)?(.+)",
    re.IGNORECASE | re.DOTALL,
)
_STAGED_TEST = re.compile(
    rf"((?:when|where|if)\s+{_TEST_WORDING},\s*then,\s*if\s+{_TEST_WORDING},)\s*(.+)",
    re.IGNORECASE | re.DOTALL,
)
_REQUIRED_AFTER = re.compile(
    r"if\s+([^,\r\n]+?\bis\s+required\b[^,\r\n]+?)\s+(after\s+it\s+has\s+[^,\r\n]+),",
    re.IGNORECASE,
)
_NAMED_TEST = re.compile(
    r"((?:if|when|where)\s+[^()]+?\bis\s+([^()]+?))\s+"
    r"(\(which\s+\w+\s+are\s+called\s+in\s+this\s+"
    r"(section|subsection|paragraph)\s+([^()]+)\))\s+(.+)",
    re.IGNORECASE,
)
_SCOPED_EFFECT = re.compile(
    r"(?P<subject>.+?)\s+"
    r"(?P<verb>(?:must|shall)\s+not|must|shall|may|is\s+(?:deemed|considered)|includes|bars)"
    r"\s+(?P<body>.+)",
    re.IGNORECASE | re.DOTALL,
)
_APPLICABILITY = re.compile(
    r"\bto\s+which\s+(?P<citation>(?:section|subsection)\s+"
    r"(?P<label>\d+[A-Z]*|\(\d+[A-Z]?\)))\s+applies\b",
    re.IGNORECASE,
)
_APPLICABLE_CASE = re.compile(
    r"(.+?)\s+(in\s+a\s+case\s+to\s+which\s+(?:section|subsection)\s+"
    r"(?:\d+[A-Z]*|\(\d+[A-Z]?\))\s+applies)(?:\s+(notwithstanding\s+.+))?",
    re.IGNORECASE,
)
_DEFINITION_START = re.compile(
    r'(?:For\s+the\s+purposes\s+of\s+[^,]+,\s*)?(?:"[^"\r\n]+"|“[^”\r\n]+”)\s+'
    r"(?:means|includes|excludes)\b",
    re.IGNORECASE,
)
_DEFINITION_PURPOSE = re.compile(
    r"(For\s+the\s+purposes\s+of\s+subsection\s+\((\d+[A-Z]?)\),)\s*",
    re.IGNORECASE,
)
_CONDITIONAL_CUE = re.compile(r"\bif\b", re.IGNORECASE)
_INTERNAL_STOP = re.compile(r"[.!?](?=\s+\S)")
_UNSUPPORTED_SCOPE = re.compile(
    r"\b(?:unless|subject\s+to|provided\s+that|except|otherwise|however)\b",
    re.IGNORECASE,
)


def _plain(text: str, *, wrapped: bool = False) -> bool:
    return bool(
        (_WRAPPED_PLAIN if wrapped else _PLAIN).fullmatch(text)
        and not _SCOPE.search(text)
        and not _QUALIFYING_PHRASE.search(text)
    )


def _effect(draft: _Draft, text: str, *, wrapped: bool = False) -> str | None:
    if declared_state(text) and _plain(text, wrapped=wrapped):
        return draft.node("effect", text, value="state")
    parts = _EFFECT.fullmatch(text)
    if parts is None or not _plain(parts[1], wrapped=wrapped):
        return None
    if parts[2].casefold().startswith("shall") and not SIMPLE_SUBJECT.fullmatch(
        parts[1]
    ):
        return None
    if re.match(r"(?:whoever|whosoever)\b", parts[1], re.I):
        return None
    body = parts[3]
    # Mask only the interrogative token for the plain-wording check. The effect
    # keeps the original bytes, including the complete question and its subject.
    plain_body = EMBEDDED_QUESTION.sub(r"\g<verb>whether\g<question>", body)
    plain_body = GROUPED_SECTION_CITATION.sub("citation", plain_body)
    plain_body = SECTION_CITATION.sub(
        "citation", SUBSECTION_CITATION.sub("citation", plain_body)
    )
    if not _plain(plain_body, wrapped=wrapped):
        return None
    mode = effect_mode(parts[1], parts[2], body)
    if mode == "permit" and (claims := bounded_claims(text + ".")):
        # Unmarked sentences lack the extra scope evidence of specialized rules.
        mode = claims[0][1]
    return draft.node("effect", text, value=mode) if mode else None


def _mixed_connectives(text: str) -> bool:
    return len({part.casefold() for part in _CONNECTOR.split(text)[1::2]}) > 1


def _test(
    draft: _Draft, text: str, *, compound: bool = True, wrapped: bool = False
) -> str | None:
    if receipt := shared_receipt(text):
        if not _plain(text, wrapped=wrapped):
            return None
        first = text[: receipt.end("first")]
        recipient, join, second = (
            receipt["recipient"],
            receipt["join"],
            receipt["second"],
        )
        combined = (recipient, second)
        other = draft.node("atom", second, excerpts=combined)
        root, _ = _test_group(
            draft,
            "all",
            [_leaf(draft, first), (other, combined)],
            excerpts=(first, join, second),
        )
        return root
    if re.search(r"\btogether\s+with\b", text, re.I):
        return None
    parts = _CONNECTOR.split(text)
    if (
        compound
        and 3 <= len(parts) <= 7
        and len({part.lower() for part in parts[1::2]}) == 1
    ):
        if all(_COPULA.fullmatch(part) for part in parts[::2]):
            group = draft.node("all" if parts[1].lower() == "and" else "any", text)
            for part in parts[::2]:
                child = _test(draft, part, compound=False, wrapped=wrapped)
                if child is None:
                    return None
                draft.link(group, "member", child, part)
            return group
    negated = _NEGATED.fullmatch(text)
    if (
        negated
        and _plain(negated[1], wrapped=wrapped)
        and _plain(negated[3], wrapped=wrapped)
    ):
        root = draft.node("not", text)
        atom = draft.node("atom", text, excerpts=(negated[1], negated[3]))
        draft.link(root, "operand", atom, negated[2])
        return root
    if _plain(text, wrapped=wrapped) and complete_simple_test(text):
        return draft.node("atom", text)
    return None


def _statement(draft: _Draft, text: str, *, wrapped: bool = False) -> str | None:
    definition = _DEFINITION.fullmatch(text)
    if definition and _plain(definition[1][1:-1]) and _plain(definition[3]):
        return draft.node(
            "definition",
            text,
            value=definition[2].lower(),
            term=definition[1],
            meaning=(definition[3],),
        )

    conditional = _IF.fullmatch(text)
    if conditional and not re.search(r"\n[^\S\r\n]*\r?\n", text):
        condition, effect = (
            _test(draft, conditional[2].strip(), wrapped=True),
            _effect(draft, conditional[3], wrapped=True),
        )
        if condition and effect:
            root = draft.node("conditional", text)
            draft.link(root, "when", condition, conditional[1])
            draft.link(root, "then", effect, conditional[1], conditional[3])
            return root
        return None

    if limitation := _LIMITED_EFFECT.fullmatch(text):
        cue = " ".join(limitation["cue"].casefold().split())
        effect = _effect(draft, limitation["effect"])
        condition = limitation["test"]
        test = _test(draft, condition)
        if (
            test is None
            and cue.startswith("conditional ")
            and _plain(condition)
            and complete_clause_fragment(condition)
            and _CONSENT_TEST.fullmatch(condition)
        ):
            test = draft.node("atom", condition)
        if effect and test:
            if cue != "unless":
                missing = draft.node("not", limitation["cue"])
                draft.link(missing, "operand", test, condition)
                test = missing
            return _except_when(
                draft,
                effect,
                limitation["modifier"],
                (test, (condition,)),
                target_evidence=(limitation["effect"],),
                excerpts=(text,),
            )
        return None

    qualification = _SUBJECT_TO.fullmatch(text)
    if qualification:
        effect = _effect(draft, qualification[3])
        if effect:
            root = draft.node("qualified", text)
            modifier = draft.node("subject_to", qualification[1])
            reference = draft.node(
                "reference", qualification[2], value="outside_selection"
            )
            draft.link(root, "qualifies", effect, qualification[3])
            draft.link(root, "modifier", modifier, qualification[1])
            draft.link(modifier, "subject_to", reference, qualification[1])
            return root
        return None
    if effect := _effect(draft, text, wrapped=wrapped):
        return effect
    if (tail := _TRAILING_IF.fullmatch(text)) and declared_state(tail["effect"]):
        effect, test = _effect(draft, tail["effect"]), _test(draft, tail["test"])
        if effect and test:
            return _guarded(
                draft,
                (test, (tail["guard"],)),
                effect,
                (tail["effect"],),
                excerpts=(text,),
            )
    return None


def _introduced_definitions(draft: _Draft, clause: str) -> list[str]:
    if not clause.endswith(".") or _INTERNAL_STOP.search(clause):
        return []
    if (lead := _DEFINITION_LIST.match(clause)) is not None:
        return _listed_definition(draft, clause, lead)
    definitions = clause[:-1].split(";")
    if len(definitions) > MAX_SCOPE_BLOCKS:
        return []
    roots = []
    for index, wording in enumerate(definitions):
        wording = wording.strip()
        match = _INTRODUCED_DEFINITION.fullmatch(wording)
        if match is None or (index == 0 and not (match["intro"] or match["relation"])):
            return []
        term, mode, meaning = match["term"], match["mode"].lower(), match["meaning"]
        relation = match["relation"]
        exception = _CONTEXT_EXCEPTION.fullmatch(meaning)
        exclusion = None if exception else _DEFINITION_EXCLUSION.fullmatch(meaning)
        if exception:
            meaning = exception["meaning"]
        elif exclusion:
            meaning = exclusion["meaning"]
            if (
                mode not in {"means", "denotes", "denote", "includes"}
                or _DEFINITION_SCOPE_CUE.search(exclusion["test"])
                or _CONNECTOR.search(exclusion["test"])
                or (
                    exclusion["cue"].lower().startswith("other") and not _plain(meaning)
                )
            ):
                return []
        if (
            _DEFINITION_SCOPE_CUE.search(_EMBEDDED_DEFINITION_WORDING.sub("", meaning))
            or (relation and _DEFINITION_SCOPE_CUE.search(relation))
            or not _plain(term[1:-1])
        ):
            return []
        borrowed = mode.startswith("has")
        authority = _DEFINITION_ACT.fullmatch(meaning) if borrowed else None
        if borrowed and authority is None:
            return []
        root = draft.node(
            "definition",
            wording[: match.start("meaning") + len(meaning)],
            value="means" if mode.startswith("denote") or borrowed else mode,
            term=term,
            meaning=(relation, meaning) if relation else (meaning,),
        )
        if authority:
            reference = draft.node(
                "reference", authority["act"], value="outside_selection"
            )
            draft.link(root, "mentions", reference, authority["act"])
        if exception:
            root = _except_when(
                draft, root, exception["cue"], _leaf(draft, exception["cue"])
            )
        elif exclusion:
            root = _except_when(
                draft,
                root,
                exclusion[0][exclusion.start("cue") :],
                _leaf(draft, exclusion["test"]),
            )
        roots.append(root)
    return roots


def _listed_definition(draft: _Draft, clause: str, lead: re.Match[str]) -> list[str]:
    items = _lettered_items(clause) or _lettered_items(clause, inline=True)
    if not items or clause[lead.end() : items[0].start()].strip():
        return []
    last = clause[items[-1].end() :].strip()
    meanings = _joined_items(clause, items, join="and")
    if (
        not meanings
        or _dedented_tail(last, items[-1][1])
        or not _plain(lead["term"][1:-1])
        or any(
            not part or _DEFINITION_SCOPE_CUE.search(part)
            for part in [lead["base"], *meanings]
        )
    ):
        return []
    return [
        draft.node(
            "definition",
            clause,
            value="includes",
            term=lead["term"],
            meaning=(lead["base"], *meanings),
        )
    ]


def _unique_evidence(proposal: ExtractionProposal, selection: Selection) -> bool:
    segments = {segment.id: segment.text for segment in selection.segments}
    excerpts = [
        evidence
        for node in proposal.nodes
        for evidence in (*node.evidence, *node.term, *node.meaning)
    ]
    excerpts.extend(evidence for link in proposal.links for evidence in link.evidence)
    if any(item.segment.startswith("q") for item in excerpts):
        segments.update((part.id, part.text) for part in citation_segments(selection))
    return all(
        0
        <= segments[item.segment].find(item.excerpt)
        == segments[item.segment].rfind(item.excerpt)
        for item in excerpts
    )


def _conditional(
    draft: _Draft, tests: list[str], effect: str, consequence: tuple[str, ...]
) -> str:
    if not tests:
        return effect
    condition = draft.node("atom", tests[0])
    if len(tests) > 1:
        group = draft.node("all", tests[0], excerpts=tuple(tests))
        draft.link(group, "member", condition, tests[0])
        for test in tests[1:]:
            draft.link(group, "member", draft.node("atom", test), test)
        condition = group
    return _guarded(draft, (condition, tuple(tests)), effect, consequence)


def _scoped_statement(
    draft: _Draft, clause: str, tests: list[str], definitions: list[str]
) -> str | None:
    if _INTERNAL_STOP.search(clause) or (
        "\n" in clause
        and (
            ";" in clause
            or _PARAGRAPH.search(clause)
            or re.search(r"\n[^\S\n]*\n", clause)
        )
    ):
        return None
    if not tests and (presumption := _REBUTTABLE_DIRECTION.fullmatch(clause)):
        test, directive, cue, rebuttal, proposition = presumption.groups()
        evidence = (directive, proposition)
        presumption_effect = draft.node(
            "effect", directive, value="require", excerpts=evidence
        )
        rule = _guarded(draft, _leaf(draft, test), presumption_effect, evidence)
        return _except_when(draft, rule, cue, _leaf(draft, rebuttal))
    text = clause
    shared_tests = len(tests)
    while _LEADING_TEST.match(text):
        if named := _NAMED_TEST.fullmatch(text):
            _, meaning, naming, scope, term, text = named.groups()
            tests.append(named[0][: named.end(3)])
            definition = draft.node(
                "definition", naming[1:-1], value="means", term=term, meaning=(meaning,)
            )
            definitions.append(definition)
            if scope.lower() == "section":
                draft.definition_scopes[definition] = None
            break
        prefix = _STAGED_TEST.fullmatch(text) or _LEADING_TEST_BODY.fullmatch(text)
        if prefix is None:
            return None
        test, text = prefix.groups()
        if timing := _REQUIRED_AFTER.fullmatch(test):
            tests.extend(timing.groups())
        else:
            tests.append(test)

    effect_parts: tuple[str, ...] = (text,)
    if applies := _APPLICABLE_CASE.fullmatch(text):
        head, applicability, tail = applies.groups()
        text = head
        effect_parts = (head, tail) if tail else (head,)
        tests.append(applicability)
    elif (
        tests
        and not EMBEDDED_QUESTION.search(text)
        and (trailing := re.fullmatch(r"(.+?)\s+(if[^\S\r\n]+.+)", text, re.IGNORECASE))
    ):
        if re.search(rf"\b{QUESTION_VERB}\Z", trailing[1], re.I):
            return None
        text = trailing[1]
        effect_parts = (text,)
        tests.append(trailing[2])

    effect = _SCOPED_EFFECT.fullmatch(text)
    if effect is None or any(_UNSUPPORTED_SCOPE.search(part) for part in effect_parts):
        return None
    verb = " ".join(effect["verb"].lower().split())
    subject = effect["subject"]
    mode = effect_mode(subject, verb, effect["body"])
    if mode is None:
        return None
    if _APPLICABILITY.search(subject) or (
        verb == "is deemed" and len(tests) == shared_tests
    ):
        tests.append(subject)
        effect_parts = (text[effect.start("verb") :], *effect_parts[1:])
    consequence = draft.node("effect", text, value=mode, excerpts=effect_parts)
    return _conditional(draft, tests, consequence, effect_parts)


def _reference(
    draft: _Draft,
    citation: str | Evidence,
    label: str,
    sections: dict[str, str],
    section: str,
    *,
    present: set[str] | None = None,
) -> str:
    if label.startswith("("):
        path = label.upper()
        end = path.index(")") + 1
        number = path[1 : end - 1]
        target = sections.get(number if end == len(path) else path)
        resolution = "local" if target else "unresolved"
        if present is not None and number not in present:
            resolution = "outside_selection"
    else:
        target = None
        resolution = (
            "outside_selection"
            if label.casefold() == "this act"
            or (section and label and label.upper() != section)
            else "unresolved"
        )
    reference = draft.node("reference", citation, value=resolution)
    if target:
        draft.link(reference, "refers_to", target, citation)
    return reference


def _lettered_items(
    text: str, *, nested: bool = False, inline: bool = False
) -> list[re.Match[str]]:
    items = inline_paragraphs(text) if inline else list(_PARAGRAPH.finditer(text))
    if nested and items:
        indent = items[0][1]
        if any(not item[1].startswith(indent) for item in items):
            return []
        items = [item for item in items if item[1] == indent]
    if not 2 <= len(items) <= MAX_SCOPE_BLOCKS:
        return []
    if [item[2] for item in items] != list("abcdefghijklmnopqrstuvwxyz"[: len(items)]):
        return []
    if any(item[1] != items[0][1] for item in items):
        return []
    return items


def _joined_items(
    text: str, items: list[re.Match[str]], *, join: Literal["and", "or"] = "or"
) -> list[str] | None:
    alternatives = []
    for item, following in pairwise(items):
        clause = text[item.end() : following.start()].strip()
        delimiter = rf";\s+{join}$" if following is items[-1] else r";$"
        match = re.search(delimiter, clause, re.IGNORECASE)
        if match is None:
            return None
        alternatives.append(clause[: match.start()].rstrip())
    alternatives.append(text[items[-1].end() :].strip())
    return alternatives


def _dedented_tail(last: str, indent: str) -> tuple[str, str] | None:
    tail = _DEDENTED_TAIL.fullmatch(last)
    if tail and len(tail[2]) < len(indent) and indent.startswith(tail[2]):
        return tail[1], tail[3]
    return None


def _writing_bar(
    draft: _Draft, text: str, lead: str, items: list[re.Match[str]]
) -> str | None:
    if not _ACTION_BAR.fullmatch(lead):
        return None
    alternatives = _joined_items(text, items)
    if not alternatives or not (tail := _dedented_tail(alternatives[-1], items[-1][1])):
        return None
    last, closing = tail
    exception = _WRITING_EXCEPTION.fullmatch(closing.removesuffix("."))
    if exception is None or not closing.endswith("."):
        return None
    alternatives[-1] = last[:-1]
    if any(
        not clause or _INTERNAL_STOP.search(clause) or _UNSUPPORTED_SCOPE.search(clause)
        for clause in alternatives
    ):
        return None
    claim = _test_group(draft, "any", [_leaf(draft, clause) for clause in alternatives])
    prohibition = draft.node("effect", lead, value="prohibit")
    rule = _guarded(draft, claim, prohibition, (lead,))
    document, record, written, signed, party, agent = exception.groups()
    records = _test_group(draft, "any", [_leaf(draft, document), _leaf(draft, record)])
    signers = _test_group(draft, "any", [_leaf(draft, party), _leaf(draft, agent)])
    signature = _test_group(draft, "all", [_leaf(draft, signed), signers])
    test = _test_group(draft, "all", [records, _leaf(draft, written), signature])
    return _except_when(draft, rule, exception[0], test)


def _deadline_alternatives(
    draft: _Draft, text: str, section: str
) -> list[tuple[str, str]]:
    items = _lettered_items(text) or _lettered_items(text, inline=True)
    if not items:
        return []
    lead = _DEADLINE_LEAD.fullmatch(text[: items[0].start()].strip())
    alternatives = _joined_items(text, items)
    if lead is None or alternatives is None:
        return []
    scope, self_ref, other_ref, other_section, duty = lead.groups()
    effect = _SCOPED_EFFECT.fullmatch(duty)
    if (
        effect is None
        or effect["verb"].lower() != "must"
        or MODAL_VERB.search(effect["body"])
    ):
        return []
    parsed = []
    for clause in alternatives:
        interval = _DEADLINE_BRANCH.fullmatch(clause.removesuffix("."))
        if (
            interval is None
            or _CONDITIONAL_CUE.search(clause)
            or _UNSUPPORTED_SCOPE.search(clause)
        ):
            return []
        parsed.append(interval.groups())
    roots = []
    for marker, (interval_text, applies_to) in zip(items, parsed, strict=True):
        consequence = (duty, interval_text)
        obligation = draft.node("effect", duty, value="require", excerpts=consequence)
        target = _guarded(draft, _leaf(draft, applies_to), obligation, consequence)
        qualified = draft.node("qualified", scope)
        draft.link(qualified, "qualifies", target, scope)
        for phrase, label in ((self_ref, section), (other_ref, other_section)):
            modifier = draft.node("subject_to", scope)
            reference = _reference(draft, phrase, label, {}, section)
            draft.link(modifier, "subject_to", reference, phrase)
            draft.link(qualified, "modifier", modifier, scope)
        roots.append((marker[2], qualified))
    return roots


def _extension_alternatives(draft: _Draft, text: str) -> str | None:
    items = _lettered_items(text) or _lettered_items(text, inline=True)
    if len(items) != 2:
        return None
    lead = _EXTENSION_LEAD.fullmatch(text[: items[0].start()].strip())
    alternatives = _joined_items(text, items)
    if lead is None or alternatives is None:
        return None
    application = _APPLICATION_GROUND.fullmatch(alternatives[0])
    prescribed = alternatives[1].removesuffix(".")
    if application is None or not _CLASS_GROUND.fullmatch(prescribed):
        return None
    individual = _test_group(
        draft, "all", [_leaf(draft, phrase) for phrase in application.groups()]
    )
    guard = _test_group(draft, "any", [individual, _leaf(draft, prescribed)])
    effect = draft.node("effect", lead[1], value="permit")
    return _guarded(draft, guard, effect, (lead[1],))


def _compounding_cap(draft: _Draft, clause: str) -> str | None:
    if fixed := _FIXED_COMPOUNDING_CAP.fullmatch(clause):
        prescribed = _leaf(draft, fixed["eligible"])
        reference = draft.node(
            "reference", fixed["eligible"], value="outside_selection"
        )
        draft.link(prescribed[0], "mentions", reference, fixed["eligible"])
        guard = _test_group(draft, "all", [prescribed, _leaf(draft, fixed["suspect"])])
        fixed_evidence = (fixed["power"], fixed["collection"])
        effect = draft.node(
            "effect", fixed["power"], value="permit", excerpts=fixed_evidence
        )
        return _guarded(draft, guard, effect, fixed_evidence)
    items = _lettered_items(clause)
    if len(items) != 2:
        return None
    lead = _COMPOUNDING_CAP_LEAD.fullmatch(clause[: items[0].start()].strip())
    fraction = clause[items[0].end() : items[1].start()].strip()
    amount = clause[items[1].end() :].strip()
    if (
        lead is None
        or not fraction.endswith(";")
        or not _FINE_FRACTION.fullmatch(fraction[:-1])
        or not re.fullmatch(r"\$[\d,]+(?:\.\d{2})?\.", amount)
    ):
        return None
    permission, offence, collection, suspect = lead.groups()
    guard = _test_group(draft, "all", [_leaf(draft, offence), _leaf(draft, suspect)])
    evidence = (permission, collection, fraction[:-1], amount[:-1])
    effect = draft.node("effect", permission, value="permit", excerpts=evidence)
    return _guarded(draft, guard, effect, evidence)


def _compounding_payment(draft: _Draft, clause: str, cap: str) -> str | None:
    payment = _COMPOUNDING_PAYMENT.fullmatch(clause)
    if payment is None:
        return None
    condition, amount, prohibition = payment.groups()
    guard = _leaf(draft, condition)
    reference = draft.node("reference", amount, value="local")
    draft.link(guard[0], "mentions", reference, amount)
    draft.link(reference, "refers_to", cap, amount)
    effect = draft.node("effect", prohibition, value="prohibit")
    return _guarded(draft, guard, effect, (prohibition,))


def _composition_deeming(draft: _Draft, clause: str) -> str | None:
    if not (words := _COMPOSITION_DEEMING.fullmatch(clause)):
        return None
    parts = (words["people"], words["status"], words["application"])
    effect = draft.node("effect", parts[0], value="state", excerpts=parts)
    for citation in ("act", "citation"):
        reference = draft.node("reference", words[citation], value="outside_selection")
        draft.link(effect, "mentions", reference, words[citation])
    return _guarded(draft, _leaf(draft, words["scope"]), effect, parts)


def _lapsing_rule(draft: _Draft, clause: str) -> str | None:
    if revocation := _REVOCATION_IF.fullmatch(clause):
        effect, condition = revocation.groups()
        if _CONDITIONAL_CUE.search(effect) or _CONDITIONAL_CUE.search(condition[2:]):
            return None
        return _guarded(
            draft,
            _leaf(draft, condition),
            draft.node("effect", effect, value="permit"),
            (effect,),
        )
    if derivative := _LAPSE_ON_REVOCATION.fullmatch(clause):
        condition, effect = derivative.groups()
        return _guarded(
            draft,
            _leaf(draft, condition),
            draft.node("effect", effect, value="state"),
            (effect,),
        )

    items = _lettered_items(clause)
    if not items:
        return None
    lead = _LAPSE_LEAD.fullmatch(clause[: items[0].start()].strip())
    alternatives = _joined_items(clause, items)
    if lead is None or not alternatives or not alternatives[-1].endswith("."):
        return None
    alternatives[-1] = alternatives[-1][:-1]
    branches = []
    for wording in alternatives:
        if timing := _TIMED_LAPSE_GROUND.fullmatch(wording):
            branches.append(timing.groups())
        elif _LEADING_TEST.match(wording) and not re.search(r"[,.;]", wording):
            branches.append((wording,))
        else:
            return None
    tests = []
    for phrases in branches:
        leaves = [_leaf(draft, phrase) for phrase in phrases]
        tests.append(
            leaves[0] if len(leaves) == 1 else _test_group(draft, "all", leaves)
        )
    guard = _test_group(draft, "any", tests)
    return _guarded(
        draft, guard, draft.node("effect", lead[1], value="state"), (lead[1],)
    )


def _offence_or_disclosure(draft: _Draft, clause: str) -> str | None:
    evidence: tuple[str, ...]
    if offence := _FAILURE_OFFENCE.fullmatch(clause):
        actor, wording, excuse, failure = offence.groups()
        guard = _test_group(
            draft, "all", [_leaf(draft, part) for part in (actor, failure, excuse)]
        )
        evidence = (wording,)
    elif liability := _CONVICTION_LIABILITY.fullmatch(clause):
        convicted, wording, timing, sanction = liability.groups()
        premises = (convicted, timing)
        guard = draft.node("atom", convicted, excerpts=premises), premises
        evidence = (wording, sanction)
    elif disclosure := _DISCLOSURE_DUTY.fullmatch(clause):
        wording, risk = disclosure.groups()
        guard = _leaf(draft, risk)
        evidence = (wording,)
    else:
        return None
    effect = draft.node("effect", wording, value="state", excerpts=evidence)
    return _guarded(draft, guard, effect, evidence)


def _offence_punishment(draft: _Draft, text: str) -> list[str]:
    match = _OFFENCE_PUNISHMENT.fullmatch(text)
    if match is None or not is_complete_penalty_effect(match["sanctions"]):
        return []
    trigger, name, verb, finding, sanctions = match.groups()
    if verb and (
        verb.lower() in {"is", "was", "has", "does", "commits"} or not _plain(trigger)
    ):
        return []
    if (
        name
        and len(words := name.lower().split()) > 1
        and (
            not _plain(name, wrapped=True)
            or _OFFENCE_NAME_QUALIFIER.search(name)
            or "of" in (words[0], words[-1])
        )
    ):
        return []
    effects: list[tuple[Literal["state", "require"], str]] = []
    if finding:
        effects.append(("state", finding))
    effects.append(("require", sanctions))

    roots = []
    for mode, wording in effects:
        guard = _leaf(draft, trigger)
        if name:
            reference = draft.node("reference", name, value="outside_selection")
            draft.link(guard[0], "mentions", reference, name)
        effect = draft.node("effect", wording, value=mode)
        roots.append(
            _guarded(
                draft, guard, effect, (wording,), excerpts=() if finding else (text,)
            )
        )
    return roots


def _conduct_punishment(draft: _Draft, text: str, section: str) -> str | None:
    match = _CONDUCT_PUNISHMENT.fullmatch(text)
    if match is None:
        return None
    conduct, sanctions = match["conduct"], match["sanctions"]
    if (
        not _OFFENCE_CONDUCT.fullmatch(conduct)
        or not _plain(conduct)
        or _CONDUCT_SCOPE_CUE.search(conduct)
        or not is_complete_penalty_effect(sanctions)
    ):
        return None

    additional_test = _test(draft, match["test"]) if match["test"] else None
    if match["test"] and additional_test is None:
        return None
    if match["exception"]:
        evidence = (match["subject"], conduct)
        trigger: Test = (draft.node("atom", conduct, excerpts=evidence), evidence)
    else:
        trigger = _leaf(draft, match[0][: match.end("conduct")])
    if additional_test:
        trigger = _test_group(
            draft, "all", [trigger, (additional_test, (match["condition"],))]
        )
    effect = draft.node("effect", sanctions, value="require")
    root = _guarded(draft, trigger, effect, (sanctions,), excerpts=(text,))
    if match["exception"]:
        citations = list(_SECTION_ALTERNATIVE_LABEL.finditer(match["ids"]))
        alternatives = []
        for index, label in enumerate(citations):
            citation = match["ids"][: label.end()] if index == 0 else label[0]
            test = _leaf(draft, citation)
            reference = _reference(draft, citation, label[0], {}, section)
            draft.link(test[0], "mentions", reference, citation)
            alternatives.append(test)
        exception = (
            _test_group(draft, "any", alternatives)
            if len(alternatives) > 1
            else alternatives[0]
        )
        root = _except_when(draft, root, match["exception"], exception)
    return root


def _fault_punishment(draft: _Draft, text: str) -> str | None:
    match = _FAULT_PUNISHMENT.fullmatch(text)
    if match is None:
        return None
    conduct, fault, sanctions = match.groups()
    if (
        _FAULT_BOUNDARY.search(conduct)
        or _AMBIGUOUS.search(conduct)
        or _INTERRUPTED_PUNISHMENT_SCOPE.search(f"{conduct} {fault}")
        or not is_complete_penalty_effect(sanctions)
    ):
        return None
    if alternatives := _FAULT_ALTERNATIVES.fullmatch(fault):
        proposition = alternatives["proposition"]
        if _FAULT_BOUNDARY.search(proposition) or _AMBIGUOUS.search(proposition):
            return None
        first = alternatives["knowledge"] or alternatives["intent"]
        second = alternatives["belief"] or alternatives["likelihood"]
        members: list[Test] = [
            (
                draft.node("atom", wording, excerpts=(wording, proposition)),
                (wording, proposition),
            )
            for wording in (first, second)
        ]
        requirement = _test_group(draft, "any", members, excerpts=(fault,))
    elif _SINGLE_FAULT.fullmatch(fault) and not _FAULT_BOUNDARY.search(
        fault.split(maxsplit=1)[1]
    ):
        requirement = _leaf(draft, fault)
    else:
        return None
    guard = _test_group(draft, "all", [_leaf(draft, conduct), requirement])
    effect = draft.node("effect", sanctions, value="require")
    return _guarded(draft, guard, effect, (sanctions,), excerpts=(text,))


def _interrupted_punishment(
    draft: _Draft, selection: Selection, text: str
) -> str | None:
    match = _INTERRUPTED_PUNISHMENT.fullmatch(text)
    if match is None:
        return None
    trigger, modal, condition, test, sanction = match.groups()
    if (
        _INTERRUPTED_PUNISHMENT_SCOPE.search(f"{trigger} {test}")
        or _INTERRUPTED_TRIGGER_JOIN.search(trigger)
        or _AMBIGUOUS.search(trigger)
        or _CONNECTOR.search(test)
        or test.casefold() in {"any", "applicable"}
        or not is_complete_penalty_effect(f"{modal} {sanction}")
    ):
        return None
    token = _mention_evidence(
        selection,
        Evidence(segment="s0", excerpt=text),
        modal,
        offset=match.start("modal"),
    )
    if token.excerpt != modal:
        return None
    guard = _test_group(draft, "all", [_leaf(draft, trigger), _leaf(draft, condition)])
    parts = (token, sanction)
    effect = draft.node("effect", sanction, value="require", excerpts=parts)
    return _guarded(draft, guard, effect, parts, excerpts=(text,))


def _branched_punishment(draft: _Draft, selection: Selection, text: str) -> list[str]:
    match = _BRANCHED_PUNISHMENT.fullmatch(text)
    if match is None:
        return []
    trigger, event, cause = match["trigger"], match["event"], match["cause"]
    if (
        event.casefold().split() != match["other_event"].casefold().split()
        or _INTERRUPTED_PUNISHMENT_SCOPE.search(f"{trigger} {event} {cause}")
        or _CONNECTOR.search(f"{event} {cause}")
        or not is_complete_penalty_effect(f"{match['modal']} {match['first']}")
        or not is_complete_penalty_effect(
            f"{match['modal']} {match['verb']} {match['second']}"
        )
    ):
        return []
    owner = Evidence(segment="s0", excerpt=text)
    modal, verb = (
        _mention_evidence(selection, owner, match[key], offset=match.start(key))
        for key in ("modal", "verb")
    )
    if modal.excerpt != match["modal"] or verb.excerpt != match["verb"]:
        return []

    roots = []
    for condition, parts in (
        (match["positive"], (modal, match["first"])),
        (match["negative"], (modal, verb, match["second"])),
    ):
        guard = _test_group(
            draft, "all", [_leaf(draft, trigger), _leaf(draft, condition)]
        )
        effect = draft.node("effect", parts[-1], value="require", excerpts=parts)
        roots.append(_guarded(draft, guard, effect, parts))
    return roots


def _admissibility_rule(
    draft: _Draft,
    selection: Selection,
    text: str,
    lead: str,
    items: list[re.Match[str]],
) -> str | None:
    if not _INCRIMINATION_CLAIM.fullmatch(lead):
        return None
    covered = _joined_items(text, items, join="and")
    if not covered or not (tail := _dedented_tail(covered[-1], items[-1][1])):
        return None
    last, closing = tail
    if not (admissibility := _ADMISSIBILITY_TAIL.fullmatch(closing)):
        return None
    prohibition, exception, proceedings = admissibility.groups()
    owner = Evidence(segment="s0", excerpt=text)
    subjects = tuple(
        _mention_evidence(selection, owner, wording, offset=item.end())
        for item, wording in zip(items, (*covered[:-1], last), strict=True)
    )
    if any(item.excerpt == text for item in subjects):
        return None
    evidence = (*subjects, prohibition)
    effect = draft.node("effect", prohibition, value="prohibit", excerpts=evidence)
    rule = _guarded(draft, _leaf(draft, lead), effect, evidence)
    return _except_when(draft, rule, exception, _leaf(draft, proceedings))


def _period_rules(
    draft: _Draft, text: str, subsections: list[re.Match[str]]
) -> list[str]:
    if [part[1] for part in subsections] != ["1", "2", "3"] or subsections[0].start():
        return []
    first, second, last = subsections
    ordinary = _PERIOD_DEFAULT.fullmatch(text[first.end() : second.start()].strip())
    deemed = _PERIOD_DEEMING.fullmatch(text[second.end() : last.start()].strip())
    if ordinary is None or deemed is None:
        return []
    scope = text[last.end() :].strip()
    items = _lettered_items(scope)
    if len(items) != 2 or not _INSTRUMENT_SCOPE.fullmatch(
        scope[: items[0].start()].strip()
    ):
        return []
    categories = _joined_items(scope, items, join="and")
    if (
        not categories
        or not (special := _SPECIAL_INSTRUMENT.fullmatch(categories[0]))
        or not _OTHER_INSTRUMENT.fullmatch(categories[1])
    ):
        return []

    def applicable_instrument() -> Test:
        special_applicable = _test_group(
            draft, "all", [_leaf(draft, phrase) for phrase in special.groups()]
        )
        other_applicable = _leaf(draft, categories[1][:-1])
        return _test_group(draft, "any", [special_applicable, other_applicable])

    ordinary_test = _test_group(
        draft, "all", [applicable_instrument(), _leaf(draft, ordinary[1])]
    )
    deeming_grounds = _test_group(
        draft, "any", [_leaf(draft, deemed[2]), _leaf(draft, deemed[3])]
    )
    deeming_test = _test_group(
        draft,
        "all",
        [applicable_instrument(), _leaf(draft, deemed[1]), deeming_grounds],
    )
    return [
        _guarded(draft, test, draft.node("effect", outcome, value="state"), (outcome,))
        for test, outcome in ((ordinary_test, ordinary[2]), (deeming_test, deemed[4]))
    ]


def _presumption_after_alternatives(
    draft: _Draft, text: str, wording: str, items: list[re.Match[str]]
) -> str | None:
    lead = _PRESUMPTION_LEAD.fullmatch(wording)
    alternatives = _joined_items(text, items)
    if lead is None or alternatives is None:
        return None
    closing = _CLOSING_PRESUMPTION.fullmatch(alternatives[-1])
    if closing is None:
        return None
    last, indent, consequence, cue, rebuttal = closing.groups()
    if len(indent) >= len(items[-1][1]) or not items[-1][1].startswith(indent):
        return None
    alternatives[-1] = last.rstrip()
    parsed = []
    for branch in alternatives:
        if attachment := _CONTINUING_CONDITION.fullmatch(branch):
            parsed.append(attachment.groups())
        elif branch and "," not in branch:
            parsed.append((branch,))
        else:
            return None
    tests = []
    for phrases in parsed:
        members = [_leaf(draft, phrase) for phrase in phrases]
        tests.append(
            _test_group(draft, "all", members) if len(members) > 1 else members[0]
        )
    condition = _test_group(
        draft, "all", [_leaf(draft, lead[1]), _test_group(draft, "any", tests)]
    )
    effect = draft.node("effect", consequence, value="state")
    rule = _guarded(draft, condition, effect, (consequence,))
    return _except_when(draft, rule, cue, _leaf(draft, rebuttal))


def _cited_list_subject(lead: str) -> str | None:
    if not lead.endswith(("—", "–", ":")):
        return None
    subject = lead[:-1].rstrip()
    intro = _CITED_LIST_SUBJECT.match(subject)
    if intro and SUBSECTION_CITATION.fullmatch(subject, intro.end()):
        return subject
    return None


def _depends_on_withheld(clause: str, withheld: set[str], section: str) -> bool:
    if _RELATIVE_SCOPE.search(clause):
        return True
    if any(
        withheld.intersection(re.findall(SUBSECTION_ID, citation["labels"].upper()))
        for citation in SUBSECTION_CITATION.finditer(clause)
    ):
        return True
    return any(
        (not section or citation["section"].upper() == section)
        and citation["subsection"]
        and withheld.intersection(
            re.findall(
                SUBSECTION_ID,
                clause[citation.start("subsection") : citation.end()].upper(),
            )
        )
        for citation in SECTION_CITATION.finditer(clause)
    )


def _prescribed_requirements(
    draft: _Draft, text: str, lead: str, items: list[re.Match[str]]
) -> list[str]:
    subject = _cited_list_subject(lead)
    if subject is None:
        return []
    closing = _SHARED_PRESCRIPTION.fullmatch(text[items[-1].end() :].strip())
    if closing is None:
        return []
    last, indent, prescription = closing.groups()
    if len(indent) >= len(items[-1][1]) or not items[-1][1].startswith(indent):
        return []
    requirements = []
    for item, following in zip(items[:-1], items[1:], strict=True):
        clause = text[item.end() : following.start()].strip()
        if not clause.endswith(";") and not _AND_TAIL.search(clause):
            return []
        requirements.append(_AND_TAIL.sub("", clause).removesuffix(";").rstrip())
    requirements.append(last.rstrip())
    for requirement in requirements:
        required = _REQUIRED_ITEM.fullmatch(requirement)
        if (
            required is None
            or MODAL_VERB.search(required[1])
            or _CONDITIONAL_CUE.search(requirement)
            or _UNSUPPORTED_SCOPE.search(requirement)
        ):
            return []
    roots = []
    for requirement in requirements:
        evidence = (requirement, prescription)
        effect = draft.node("effect", requirement, value="require", excerpts=evidence)
        roots.append(_conditional(draft, [subject], effect, evidence))
    return roots


def _paragraphs(
    draft: _Draft, selection: Selection, text: str, section: str
) -> list[str]:
    items = _lettered_items(text)
    inline = (
        not items
        and "\n" not in text
        and "\r" not in text
        and not _OTHER_INLINE_MARKER.search(text)
    )
    if inline:
        items = _lettered_items(text, inline=True)
    if not items:
        return []
    lead = text[: items[0].start()].strip()
    if not lead.endswith(("—", "–", ":")):
        return []
    wording = lead[:-1].rstrip()
    exception = _LIST_EXCEPTION.fullmatch(wording)
    precedence = _LIST_PRECEDENCE.fullmatch(wording)
    shared_exception = exception and _CONTRARY_INTENTION.fullmatch(exception[3])
    shared_prohibition = (
        precedence and precedence[4] and _joined_items(text, items, join="and")
    )
    if inline and not (shared_exception or shared_prohibition):
        return []
    if not (exception or precedence):
        if writing_bar := _writing_bar(draft, text, wording, items):
            return [writing_bar]
        if admissibility := _admissibility_rule(draft, selection, text, wording, items):
            return [admissibility]
        if presumption := _presumption_after_alternatives(draft, text, wording, items):
            return [presumption]
        return _prescribed_requirements(draft, text, lead, items)

    roots: list[str] = []
    definitions: list[str] = []
    bounds = [item.start() for item in items[1:]] + [len(text)]
    for item, end in zip(items, bounds, strict=True):
        clause = text[item.end() : end].strip()
        if item is not items[-1] and not (
            clause.endswith(";") or _AND_TAIL.search(clause)
        ):
            return []
        clause = _AND_TAIL.sub("", clause).rstrip()
        if exception:
            tests = [exception[1]] if exception[1] else []
            rule = _scoped_statement(draft, clause, tests, definitions)
            if rule is None:
                return []
            evidence = lead[exception.start(2) :]
            test = (
                draft.node("atom", exception[3])
                if _CONTRARY_INTENTION.fullmatch(exception[3])
                else _test(draft, exception[3])
            )
            if test is None:
                return []
            modifier = draft.node("exception", evidence)
            draft.link(modifier, "exception_when", test, exception[3])
            draft.link(modifier, "exception_to", rule, evidence)
        else:
            assert precedence is not None
            evidence, citation, label, subject = precedence.groups()
            if subject:
                prohibition = _LIST_PROHIBITION.fullmatch(clause)
                if (
                    prohibition is None
                    or _INTERNAL_STOP.search(clause)
                    or _UNSUPPORTED_SCOPE.search(clause)
                    or _CONDITIONAL_CUE.search(clause)
                    or MODAL_VERB.search(prohibition[2][len("shall be") :])
                ):
                    return []
                consequence_parts = (subject, prohibition[2])
                effect = draft.node(
                    "effect",
                    prohibition[2],
                    value="prohibit",
                    excerpts=consequence_parts,
                )
                rule = _conditional(draft, [prohibition[1]], effect, consequence_parts)
            else:
                rule = _scoped_statement(draft, clause, [], definitions)
                if rule is None:
                    return []
            modifier = draft.node("subject_to", evidence)
            reference = _reference(draft, citation, label, {}, section)
            draft.link(modifier, "subject_to", reference, citation)
        scope = draft.node("qualified", evidence)
        draft.link(scope, "qualifies", rule, evidence)
        draft.link(scope, "modifier", modifier, evidence)
        roots.append(scope)
    return definitions + roots


def _scoped_definition(draft: _Draft, clause: str, selection: Selection) -> str | None:
    purpose = _DEFINITION_PURPOSE.match(clause)
    if purpose is None:
        return None
    text = clause[purpose.end() :]
    items = _lettered_items(text) or _lettered_items(text, inline=True)
    if not items:
        return None
    lead = text[: items[0].start()].rstrip()
    definition = _DEFINITION.fullmatch(lead)
    if definition is None or not lead.endswith(("—", "–", ":")):
        return None
    bounds = [item.start() for item in items[1:]] + [len(text)]
    limbs = tuple(
        text[item.start() : end].strip()
        for item, end in zip(items, bounds, strict=True)
    )
    if not _AND_TAIL.search(limbs[-2]) or any(
        not limb.endswith(";") for limb in limbs[:-2]
    ):
        return None
    if _UNSUPPORTED_SCOPE.search(clause) or any(
        _CONDITIONAL_CUE.search(limb) for limb in limbs
    ):
        return None
    if _CONDITIONAL_CUE.search(DEFINITION_SEQUENCE_ALTERNATIVE.sub("", definition[3])):
        return None
    ident = draft.node(
        "definition",
        _mention_evidence(
            selection, Evidence(segment="s0", excerpt=lead), definition[2]
        ),
        value=definition[2].lower(),
        term=definition[1],
        meaning=(purpose[1], definition[3], *limbs),
    )
    draft.definition_scopes[ident] = purpose[2].upper()
    return ident


def _bind_definition_terms(draft: _Draft, selection: Selection) -> None:
    # A name repeated elsewhere still belongs to the line where it is defined.
    for index, node in enumerate(draft.nodes):
        if node.kind != "definition":
            continue
        (term,) = node.term
        if selection.source.text.count(term.excerpt) == 1:
            continue
        contexts = [
            segment
            for segment in selection.segments[1:]
            if segment.id.startswith(("s", "n"))
            and node.evidence[0].excerpt in segment.text
            and segment.text.count(term.excerpt) == 1
        ]
        positions = {
            segment.start
            + len(segment.text[: segment.text.index(term.excerpt)].encode("utf-8"))
            for segment in contexts
        }
        if len(positions) == 1:
            draft.nodes[index] = node.model_copy(
                update={
                    "term": (Evidence(segment=contexts[0].id, excerpt=term.excerpt),)
                }
            )


def _regulation_and_definition(
    draft: _Draft, clause: str
) -> tuple[str, str, str, str, str | None] | None:
    match = _REGULATIONS_DEFINITION.fullmatch(clause)
    if match is None:
        return None
    description = match["description"]
    passive = _PASSIVE_PROCESS_MODAL.search(description)
    if any(
        passive is None or occurrence.start() != passive.start("modal")
        for occurrence in MODAL_VERB.finditer(description)
    ):
        return None
    regulations = draft.node("effect", match["permission"], value="permit")
    definition = draft.node(
        "definition",
        match["cue"],
        value="means",
        term=match["term"],
        meaning=(match["meaning"],),
    )
    label = match["label"]
    draft.definition_scopes[definition] = label[1:-1].upper()
    alias = _SUCH_REGULATIONS.search(match["meaning"])
    return (
        regulations,
        definition,
        match["citation"],
        label,
        alias[1] if alias else None,
    )


def _mention_evidence(
    selection: Selection, owner: Evidence, phrase: str, *, offset: int | None = None
) -> Evidence:
    if selection.source.text.count(phrase) == 1:
        return Evidence(segment="s0", excerpt=phrase)
    enclosing = next(
        segment for segment in selection.segments if segment.id == owner.segment
    )
    index = enclosing.text.find(owner.excerpt)
    if (
        index < 0
        or index != enclosing.text.rfind(owner.excerpt)
        or (offset is None and owner.excerpt.count(phrase) != 1)
    ):
        return owner
    occurrence = owner.excerpt.index(phrase) if offset is None else offset
    position = enclosing.start + len(
        enclosing.text[: index + occurrence].encode("utf-8")
    )
    for segment in selection.segments[1:]:
        offset = segment.text.find(phrase)
        if (
            offset >= 0
            and offset == segment.text.rfind(phrase)
            and position == segment.start + len(segment.text[:offset].encode("utf-8"))
        ):
            return Evidence(segment=segment.id, excerpt=phrase)
    return owner


def _reading_class_test(
    draft: _Draft,
    wording: str,
    selection: Selection,
    sections: dict[str, str],
    present: set[str],
    section: str,
) -> Test | None:
    citation = SUBSECTION_CITATION.search(wording)
    if citation is None or citation.end() != len(wording):
        return _leaf(draft, wording)
    paths = path_citations(
        wording, citation.start(), citation.start("labels"), citation.end()
    )
    if len(paths) <= 1:
        return _leaf(draft, wording)
    if len(paths) != 2:
        return None
    (first_end, _, _), (last_end, short, target) = paths
    if wording[first_end : last_end - len(short)].strip().casefold() != "or":
        return None
    citation_evidence = _mention_evidence(
        selection, Evidence(segment="s0", excerpt=wording), short
    )
    if citation_evidence.excerpt != short:
        return None
    first = _leaf(draft, wording[:first_end])
    second = _leaf(draft, citation_evidence)
    mention = _reference(
        draft, citation_evidence, target, sections, section, present=present
    )
    draft.link(second[0], "mentions", mention, citation_evidence)
    return _test_group(draft, "any", [first, second])


def _reference_replacements(
    draft: _Draft,
    selection: Selection,
    text: str,
    lead: re.Match[str],
    sections: dict[str, str],
    present: set[str],
    section: str,
) -> list[str]:
    items = _lettered_items(text, nested=True)
    if not items or text[lead.end() : items[0].start()].strip():
        return []
    bounds = [item.start() for item in items[1:]] + [len(text)]
    roots = []
    for item, end in zip(items, bounds, strict=True):
        clause = text[item.end() : end].strip()
        if item is not items[-1] and not clause.endswith(";"):
            return []
        clause = clause.removesuffix(";").removesuffix(".")
        nested = list(_ROMAN_ITEM.finditer(clause))
        cases: list[tuple[str, str] | None] = [None]
        if nested:
            indent = nested[0][1]
            if (
                len(indent) <= len(item[1])
                or not indent.startswith(item[1])
                or any(marker[1] != indent for marker in nested)
                or [marker[2] for marker in nested]
                != list(_ROMAN_LABELS[: len(nested)])
                or len(nested) < 2
            ):
                return []
            alternatives = _joined_items(clause, nested)
            clause = clause[: nested[0].start()].rstrip()
            if alternatives is None or not clause.endswith(("—", "–", ":")):
                return []
            clause = clause[:-1].rstrip()
            cases = []
            for alternative in alternatives:
                case_match = _READING_CASE.fullmatch(alternative)
                if case_match is None:
                    return []
                cases.append((case_match[1], case_match[2]))
        reading = _READING_CLAUSE.fullmatch(clause)
        if reading is None:
            return []
        subject, verb, exception, condition, replacement = reading.groups()
        if exception:
            owner = Evidence(segment="s0", excerpt=f"{verb},")
            interrupted = _mention_evidence(selection, owner, verb)
            if interrupted.excerpt != verb:
                return []
            evidence: tuple[str | Evidence, ...] = (lead[4], interrupted, replacement)
        else:
            evidence = (lead[4], clause[reading.start(2) :])
        for circumstance in cases:
            tests = [_leaf(draft, lead[3]), _leaf(draft, subject)]
            parts = evidence
            if circumstance:
                classification, timing = circumstance
                group = _reading_class_test(
                    draft, classification, selection, sections, present, section
                )
                if group is None:
                    return []
                tests.append(group)
                parts = (*parts, timing)
            consequence = draft.node(
                "effect", replacement, value="require", excerpts=parts
            )
            rule = _guarded(draft, _test_group(draft, "all", tests), consequence, parts)
            if exception:
                rule = _except_when(draft, rule, exception, _leaf(draft, condition))
            roots.append(_except_when(draft, rule, lead[1], _leaf(draft, lead[2])))
    return roots


def _link_citations(
    draft: _Draft,
    selection: Selection,
    sections: dict[str, str],
    present: set[str] | None,
    section: str,
    *,
    represented: frozenset[tuple[int, str]] = frozenset(),
) -> bool:
    statute = selection.source.metadata.statute if selection.source.metadata else None
    explicit = {
        (link.owner, wording.segment, wording.excerpt)
        for link in draft.links
        if link.role == "mentions"
        for wording in link.evidence
    }
    segments = (
        {segment.id: segment for segment in selection.segments} if represented else {}
    )
    extended = None
    for node in tuple(draft.nodes):
        if node.kind not in {"atom", "effect"}:
            continue
        for evidence in node.evidence:
            for end, phrase, label in citation_mentions(
                evidence.excerpt, section, statute
            ):
                cite = _mention_evidence(
                    selection, evidence, phrase, offset=end - len(phrase)
                )
                if cite.excerpt != phrase:
                    if extended is None:
                        extended = Selection(
                            selection.source,
                            (*selection.segments, *citation_segments(selection)),
                        )
                    cite = _mention_evidence(
                        extended, evidence, phrase, offset=end - len(phrase)
                    )
                    if cite.excerpt != phrase:
                        return False
                if (segment := segments.get(cite.segment)) is not None:
                    raw = segment.text.encode()
                    quoted = cite.excerpt.encode()
                    relative = raw.find(quoted)
                    if (
                        relative >= 0
                        and raw.rfind(quoted) == relative
                        and (segment.start + relative, phrase) in represented
                    ):
                        continue
                if (node.id, cite.segment, phrase) not in explicit:
                    reference = _reference(
                        draft, cite, label, sections, section, present=present
                    )
                    draft.link(node.id, "mentions", reference, cite)
    return True


def _link_defined_terms(
    draft: _Draft, selection: Selection, sections: dict[str, str]
) -> None:
    if not draft.definition_scopes:
        return
    nodes = {node.id: node for node in draft.nodes}
    children: dict[str, list[str]] = {}
    conjunctions: dict[str, str] = {}
    for link in draft.links:
        if link.role not in {"refers_to", "exception_to"}:
            children.setdefault(link.owner, []).append(link.to)
        if link.role == "member" and nodes[link.owner].kind == "all":
            conjunctions[link.to] = link.owner
    names: dict[str, list[str]] = {}
    for ident, scope in draft.definition_scopes.items():
        (term,) = nodes[ident].term
        name = " ".join(term.excerpt.strip('"“”').casefold().split())
        variants = [name]
        if (
            scope is None
            and name.endswith("s")
            and not name.endswith(("ss", "us", "is", "es"))
        ):
            variants.append(name[:-1])
        names[ident] = variants
    frequencies = Counter(name for variants in names.values() for name in variants)
    for ident, scope in draft.definition_scopes.items():
        variants = names[ident]
        if any(frequencies[name] > 1 for name in variants):
            continue
        prefix = r"(?:(?:an?|the)\s+)?" if scope is None else ""
        spellings = [
            r"[^\S\r\n]+".join(map(re.escape, name.split())) for name in variants
        ]
        pattern = re.compile(
            r"\b" + prefix + "(?:" + "|".join(spellings) + r")\b",
            re.IGNORECASE,
        )
        if scope is None:
            targets = list(nodes)
        else:
            root = sections.get(scope)
            targets = [root] if root else []
            for owner in targets:
                targets.extend(children.get(owner, ()))
        mentions: dict[str, tuple[int, str, Evidence]] = {}
        declaration = nodes[ident].evidence[0].excerpt
        for owner in targets:
            if nodes[owner].kind not in {"atom", "effect"}:
                continue
            context = conjunctions.get(owner, owner)
            for piece in nodes[owner].evidence:
                declaration_start = (
                    piece.excerpt.find(declaration) if scope is None else -1
                )
                for match in pattern.finditer(piece.excerpt):
                    if (
                        0 <= declaration_start <= match.start()
                        and match.end() <= declaration_start + len(declaration)
                    ):
                        continue
                    prior = mentions.get(context)
                    # Cite the narrowest test when one conjunctive guard repeats the term.
                    size = len(piece.excerpt)
                    if prior is None or size < prior[0]:
                        mentions[context] = (
                            size,
                            owner,
                            _mention_evidence(selection, piece, match[0]),
                        )
        for _, owner, mention in mentions.values():
            reference = draft.node("reference", mention, value="local")
            draft.link(owner, "mentions", reference, mention)
            draft.link(reference, "refers_to", ident, mention)


def _section_from_metadata(selection: Selection) -> str:
    metadata = selection.source.metadata
    if metadata and (number := _PROVISION_SECTION.match(metadata.provision or "")):
        return number[1].upper()
    return ""


def _scoped_proposal(
    selection: Selection, text: str, *, subsection_limit: bool = False
) -> ExtractionProposal | None:
    composed_scopes = action_scopes(selection.source)
    by_wording = {scope.wording.text: scope for scope in composed_scopes}
    if len(by_wording) != len(composed_scopes):
        return None
    selection = Selection(
        selection.source,
        (
            *selection.segments,
            *clause_segments(selection),
            *interrupted_verb_segments(selection),
            *inline_scope_segments(selection),
            *action_scope_segments(selection),
        ),
    )
    heading = _SECTION.match(text)
    section = heading[1].upper() if heading else _section_from_metadata(selection)
    if heading:
        text = text[heading.end() :]
    subsections = subsection_markers(text)
    draft = _Draft()
    sections: dict[str, str] = {}
    if not subsection_limit and (period := _period_rules(draft, text, subsections)):
        roots = period
    elif not subsections:
        cap = _compounding_cap(draft, text)
        roots = [cap] if cap else _introduced_definitions(draft, text)
        if not roots:
            draft = _Draft()
            roots = _offence_punishment(draft, text)
        if not roots:
            punishment = (
                _interrupted_punishment(draft, selection, text)
                or _conduct_punishment(draft, text, section)
                or _fault_punishment(draft, text)
            )
            roots = (
                [punishment]
                if punishment
                else _branched_punishment(draft, selection, text)
                or _paragraphs(draft, selection, text, section)
            )
    elif subsections[0].start() == 0 and len(subsections) <= MAX_SCOPE_BLOCKS:
        if len(subsections) == 1 and not _READING_LEAD.match(
            text[subsections[0].end() :]
        ):
            return None
        roots = []
        if len({item[1] for item in subsections}) != len(subsections):
            return None
        withheld: set[str] = set()
        retained: list[str] = []
        present = {item[1].upper() for item in subsections}
        regulation_definitions = []
        previous_cap: str | None = None
        caps = 0
        bounds = [item.start() for item in subsections[1:]] + [len(text)]
        for item, end in zip(subsections, bounds, strict=True):
            clause = text[item.end() : end].strip()
            if not clause or len(clause.removesuffix(".")) > MAX_RULE_CHARACTERS:
                return None
            if action := by_wording.get(clause):
                roots.extend(_composed_result(selection, draft, action))
                retained.append(clause)
                continue
            if caps > 1 and _COMPOUNDING_PAYMENT.fullmatch(clause):
                return None
            payment = (
                _compounding_payment(draft, clause, previous_cap)
                if previous_cap
                else None
            )
            previous_cap = _compounding_cap(draft, clause)
            caps += previous_cap is not None
            if root := (
                payment
                or previous_cap
                or _lapsing_rule(draft, clause)
                or _offence_or_disclosure(draft, clause)
            ):
                sections[item[1]] = root
                roots.append(root)
                retained.append(clause)
                continue
            if reading_lead := _READING_LEAD.match(clause):
                replacements = _reference_replacements(
                    draft,
                    selection,
                    clause,
                    reading_lead,
                    sections,
                    present,
                    section,
                )
                if not replacements:
                    return None
                roots.extend(replacements)
                retained.append(clause)
                continue
            if exclusion := _SUBSECTION_EXCLUSION.fullmatch(clause):
                citation, label, cue, test = exclusion.groups()
                target = sections.get(label[1:-1].upper())
                if target is None or target not in roots:
                    return None
                condition = _leaf(draft, test)
                reference = _reference(draft, citation, label, sections, section)
                draft.link(condition[0], "mentions", reference, citation)
                if authority := _ACT_UNDER.search(test):
                    act = draft.node(
                        "reference", authority[1], value="outside_selection"
                    )
                    draft.link(condition[0], "mentions", act, authority[1])
                qualified = _except_when(draft, target, cue, condition)
                roots[roots.index(target)] = qualified
                sections[label[1:-1].upper()] = qualified
                retained.append(clause)
                continue
            if inline := _regulation_and_definition(draft, clause):
                roots.extend(inline[:2])
                regulation_definitions.append(inline)
                retained.append(clause)
                continue
            if deadlines := _deadline_alternatives(draft, clause, section):
                for letter, deadline in deadlines:
                    sections[f"({item[1]})({letter.upper()})"] = deadline
                    roots.append(deadline)
                retained.append(clause)
                continue
            if extension := _extension_alternatives(draft, clause):
                sections[item[1]] = extension
                roots.append(extension)
                retained.append(clause)
                continue
            if deeming := _composition_deeming(draft, clause):
                sections[item[1]] = deeming
                roots.append(deeming)
                retained.append(clause)
                continue
            node_count, link_count = len(draft.nodes), len(draft.links)
            root = _statement(draft, clause.removesuffix("."), wrapped=True)
            if root is None:
                del draft.nodes[node_count:]
                del draft.links[link_count:]
                if _DEFINITION_START.match(clause):
                    definition = _scoped_definition(draft, clause, selection)
                    if definition is None:
                        definition = draft.node(
                            "issue",
                            text[item.start() : end].strip(),
                            value="unsupported",
                            reason="The definition contains wording outside the supported patterns.",
                        )
                    else:
                        sections[item[1]] = definition
                        retained.append(clause)
                    roots.append(definition)
                    continue
                if _PARAGRAPH.search(clause):
                    children = _paragraphs(draft, selection, clause, section)
                    if not children:
                        items = _lettered_items(clause)
                        if not (
                            items
                            and clause.endswith(".")
                            and _cited_list_subject(clause[: items[0].start()].strip())
                            and not _RELATIVE_SCOPE.search(clause)
                        ):
                            return None
                        # Citation-led lists have their own subject and ending.
                        withheld.add(f"({item[1]})")
                        children = [
                            draft.node(
                                "issue",
                                text[item.start() : end].strip(),
                                value="unsupported",
                                reason="The cited subject's paragraph requirements could not be resolved.",
                            )
                        ]
                    else:
                        retained.append(clause)
                        if len(children) == 1:
                            sections[item[1]] = children[0]
                    roots.extend(children)
                    continue
                leading = _LEADING_TEST_BODY.fullmatch(clause)
                if leading and _mixed_connectives(leading[1]):
                    withheld.add(f"({item[1]})")
                    roots.append(
                        draft.node(
                            "issue",
                            text[item.start() : end].strip(),
                            value="ambiguous",
                            reason="The condition uses both ‘and’ and ‘or’ without establishing their grouping.",
                        )
                    )
                    continue
                definitions: list[str] = []
                root = _scoped_statement(draft, clause, [], definitions)
                if root is None:
                    return None
                roots.extend(definitions)
            roots.append(root)
            sections[item[1]] = root
            retained.append(clause)
        if withheld and (
            not retained
            or any(
                _depends_on_withheld(clause, withheld, section) for clause in retained
            )
        ):
            return None
        for regulations, definition, citation, label, alias in regulation_definitions:
            scope = _reference(
                draft, citation, label, sections, section, present=present
            )
            draft.link(definition, "mentions", scope, citation)
            if alias:
                link = draft.node("reference", alias, value="local")
                draft.link(definition, "mentions", link, alias)
                draft.link(link, "refers_to", regulations, alias)
        if not _link_citations(draft, selection, sections, present, section):
            return None
    else:
        return None
    if not roots:
        return None
    _bind_definition_terms(draft, selection)
    _link_defined_terms(draft, selection, sections)
    proposal = draft.proposal(selection, *roots)
    if not _unique_evidence(proposal, selection):
        return None
    try:
        # apply the same grounding constraints before accepting a scoped proposal
        _resolve_candidate(selection, proposal)
    except CompilerError as error:
        if all(
            diagnostic.code
            in {
                "EVIDENCE_CLAUSE",
                "EVIDENCE_ASSERTION",
                "EVIDENCE_SCOPE",
                "UNACCOUNTED_QUALIFIER",
                "WITHHELD_QUALIFIER_SCOPE",
                "RESOURCE_LIMIT",
            }
            for diagnostic in error.diagnostics
        ):
            return None
        raise
    return proposal


def _scoped_sentencing_partial(draft: _Draft, regions: list[str]) -> list[str]:
    """Retain a sentencing power with its section-wide exclusion."""
    if len(regions) < 3:
        return []
    clauses = [_SUBSECTION.sub("", region, count=1) for region in regions]
    power, exclusion, *remaining = clauses
    exception = _SECTION_NONAPPLICATION.fullmatch(exclusion)
    permission = _COURT_SENTENCING.fullmatch(power)
    if (
        permission is None
        or exception is None
        or not regions[0].startswith("(1)")
        or not regions[1].startswith("(2)")
        or _INTERNAL_STOP.search(exception["test"])
        or _INTERNAL_STOP.search(power)
        or _UNSUPPORTED_SCOPE.search(power)
    ):
        return []
    issues = []
    for clause in remaining:
        if (
            (lead := _SECTION_DEFINITIONS.match(clause))
            and all(
                _DEFINITION_HEAD.match(line)
                for line in clause[lead.end() :].splitlines()
                if line and not line[0].isspace()
            )
            and _DEFINITION_HEAD.match(clause[lead.end() :])
        ):
            issues.append(
                "Definitions in this subsection may affect the rule and remain unresolved."
            )
            continue
        items = _lettered_items(clause)
        if not items or not _JURISDICTION_LEAD.fullmatch(
            clause[: items[0].start()].strip()
        ):
            return []
        ends = [*(item.start() for item in items[1:]), len(clause)]
        for item, end in zip(items, ends, strict=True):
            wording = clause[item.end() : end].strip()
            wording = _AND_TAIL.sub("", wording).removesuffix(";").removesuffix(".")
            if not _JURISDICTION_ITEM.fullmatch(wording) or _UNSUPPORTED_SCOPE.search(
                wording
            ):
                return []
        issues.append("Court jurisdiction and its conditions remain unresolved.")

    wording = permission["effect"]
    effect = draft.node("effect", wording, value="permit")
    target = _guarded(draft, _leaf(draft, permission["trigger"]), effect, (wording,))
    rule = _except_when(
        draft, target, exception["lead"], _leaf(draft, exception["test"])
    )
    return [
        rule,
        *[
            draft.node("issue", region, value="unsupported", reason=reason)
            for region, reason in zip(regions[2:], issues, strict=True)
        ],
    ]


_INDEPENDENT_DUTY = re.compile(
    r"(?:the|a|an)\s+[^\W\d_][\w’' -]*\s+must\s+"
    r"(?:file|retain|record|store|deliver|publish|submit|keep)\s+(?P<obligation>.+)\.",
    re.IGNORECASE,
)
_CROSS_CLAUSE_WORDING = re.compile(
    r"\b(?:no|instead|subject|notwithstanding|appl(?:y|ies)|exempt\w*|dispense|said|"
    r"(?:this|that|such|preceding|previous|following)\s+(?:section|subsection|requirement|duty|rule))\b",
    re.IGNORECASE,
)


def _ordinary_withheld_duty(clause: str) -> bool:
    # Only bypass the clause budget for scope classification. This wording
    # supplies an independent positive duty with no apparent override.
    duty = _INDEPENDENT_DUTY.fullmatch(clause)
    return bool(
        duty and _plain(duty["obligation"]) and not _CROSS_CLAUSE_WORDING.search(clause)
    )


def _bounded_local_statement(draft: _Draft, clause: str) -> str | None:
    if (
        not clause.endswith(".")
        or len(clause) - 1 > MAX_RULE_CHARACTERS
        or re.match(
            r"(?:subsections?\s+\(|this\s+(?:subsection|section)\b)", clause, re.I
        )
    ):
        return None
    node_count, link_count = len(draft.nodes), len(draft.links)
    if root := _statement(draft, clause[:-1]):
        return root
    del draft.nodes[node_count:]
    del draft.links[link_count:]
    definitions: list[str] = []
    root = _scoped_statement(draft, clause, [], definitions)
    return root if not definitions else None


def _independent_subsection_partial(
    selection: Selection, regions: list[str], section: str
) -> ExtractionProposal | None:
    clauses = {}
    withheld: set[str] = set()
    for region in regions:
        marker = _SUBSECTION.match(region)
        if marker is None:
            return None
        label = f"({marker[1]})"
        clause = region[marker.end() :]
        clauses[label] = (region, clause)
        trial = _Draft()
        if _bounded_local_statement(trial, clause):
            continue
        if not _ordinary_withheld_duty(clause):
            return None
        withheld.add(label)
    if not withheld:
        return None
    unparsed = withheld.copy()

    # Dependencies propagate through explicit local citations. Relative
    # section-wide wording also depends on the material we could not resolve.
    while additions := {
        label
        for label, (_, clause) in clauses.items()
        if label not in withheld and _depends_on_withheld(clause, withheld, section)
    }:
        withheld.update(additions)
    if len(withheld) == len(clauses):
        return None

    draft = _Draft()
    sections = {}
    roots = []
    for label, (region, clause) in clauses.items():
        if label in withheld:
            root = draft.node(
                "issue",
                region,
                value="unsupported",
                reason=(
                    "The duty exceeds the bounded interpretation pattern."
                    if label in unparsed
                    else "A cited or section-wide dependency remains unresolved."
                ),
            )
        else:
            statement = _bounded_local_statement(draft, clause)
            assert statement is not None
            root = statement
            sections[label[1:-1]] = root
        roots.append(root)
    evidence = Selection(
        selection.source, (*selection.segments, *clause_segments(selection))
    )
    if not _link_citations(
        draft, evidence, sections, {label[1:-1] for label in clauses}, section
    ):
        return None
    proposal = draft.proposal(evidence, *roots)
    return proposal if _unique_evidence(proposal, evidence) else None


def _numbered_power(draft: _Draft, scope: SubsectionRestriction) -> str | None:
    wording, test, guard, necessary = scope.relief()
    if test is None or guard is None:
        return _bounded_local_statement(draft, scope.wording.text)
    effect = _effect(draft, wording.text)
    condition = _test(draft, test.text)
    if effect is None or condition is None:
        return None
    if necessary:
        negated = draft.node("not", guard.text)
        draft.link(negated, "operand", condition, test.text)
        return _except_when(
            draft,
            effect,
            guard.text,
            (negated, (guard.text, test.text)),
            target_evidence=(wording.text,),
        )
    return _guarded(draft, (condition, (guard.text,)), effect, (wording.text,))


def _numbered_test(draft: _Draft, scope: SubsectionRestriction) -> Test | None:
    assert scope.condition is not None
    text = scope.condition.text
    if scope.nominal:
        return _leaf(draft, text) if _plain(text) else None
    result = _test(draft, text)
    if result is None:
        return None
    if scope.mode == "only_if":
        cue = scope.cue.text
        negated = draft.node("not", cue)
        draft.link(negated, "operand", result, text)
        result = negated
    return result, (text, scope.cue.text)


def _record_result(draft: _Draft, claim: RecordClaim) -> str:
    if claim.unresolved:
        return draft.node(
            "issue",
            claim.wording.text,
            value="ambiguous",
            reason="The permission depends on a choice stated by reference. Its criterion remains unresolved.",
        )
    action = draft.node("effect", claim.effect.text, value=claim.mode)
    if claim.trigger:
        return _guarded(
            draft, _leaf(draft, claim.trigger.text), action, (claim.effect.text,)
        )
    return action


def _wording(passage: Passage) -> str:
    return passage.text


def _temporal_result(
    draft: _Draft,
    frame: TemporalFrame,
    evidence: Callable[[Passage], str | Evidence] = _wording,
    *,
    refers_to: str | None = None,
) -> str:
    words = tuple(evidence(piece) for piece in frame.effect)
    effect = draft.node("effect", words[0], value=frame.mode, excerpts=words)
    if frame.timing is not None:
        timing = frame.timing
        time, boundary = evidence(timing.wording), evidence(timing.event)
        event = draft.node("atom", boundary)
        modifier = draft.node("temporal", time, value=timing.relation)
        qualified = draft.node("qualified", evidence(frame.wording))
        draft.link(qualified, "qualifies", effect, *words)
        draft.link(qualified, "modifier", modifier, time)
        draft.link(modifier, "temporal_event", event, boundary)
        effect = qualified
        words = (*words, time)
    if frame.trigger is not None:
        trigger = evidence(frame.trigger)
        test = _leaf(draft, trigger)
        if refers_to is not None:
            reference = draft.node("reference", trigger, value="local")
            draft.link(test[0], "mentions", reference, trigger)
            draft.link(reference, "refers_to", refers_to, trigger)
        return _guarded(draft, test, effect, words, excerpts=(evidence(frame.wording),))
    return effect


def _composed_result(
    selection: Selection, draft: _Draft, scope: ActionScope
) -> list[str]:
    segments = {
        (part.start, part.text): part.id
        for part in selection.segments
        if part.id.startswith("x")
    }
    source = selection.source.text

    def evidence(passage: Passage) -> Evidence:
        start = len(source[: passage.start].encode())
        return Evidence(segment=segments[start, passage.text], excerpt=passage.text)

    first = _temporal_result(draft, scope.first, evidence)
    if scope.second is not None:
        second = _temporal_result(
            draft, scope.second, evidence, refers_to=first if scope.handoff else None
        )
    else:
        assert scope.unresolved is not None
        second = draft.node(
            "issue",
            evidence(scope.unresolved),
            value="ambiguous",
            reason="The second action has its own condition, but the wording leaves how its tests group unresolved.",
        )
    return [first, second]


def _composed_proposal(
    selection: Selection, operative: str
) -> ExtractionProposal | None:
    if numbered_parts(selection.source)[1]:
        return _scoped_proposal(
            selection, operative.removeprefix("\ufeff").strip(), subsection_limit=True
        ) or _numbered_remainder(selection, operative)
    segments = temporal_sentence_segments(selection)
    context = Selection(
        selection.source,
        (*selection.segments, *segments, *action_scope_segments(selection)),
    )
    draft = _Draft()
    roots = []
    for region, segment in zip(sentence_regions(operative), segments, strict=True):
        draft.segment = segment.id
        if scope := action_scope(region):
            roots.extend(_composed_result(context, draft, scope))
        elif frame := temporal_frame(region):
            roots.append(_temporal_result(draft, frame))
        else:
            return None
    if not _link_citations(draft, context, {}, None, _section_from_metadata(selection)):
        return None
    proposal = draft.proposal(context, *roots)
    if not _unique_evidence(proposal, context):
        return None
    try:
        _resolve_candidate(selection, proposal)
    except CompilerError as error:
        if all(
            item.code
            in {
                "EVIDENCE_CLAUSE",
                "EVIDENCE_ASSERTION",
                "EVIDENCE_SCOPE",
                "UNACCOUNTED_QUALIFIER",
                "WITHHELD_QUALIFIER_SCOPE",
                "UNRESOLVED_OVERLAP",
                "RESOURCE_LIMIT",
            }
            for item in error.diagnostics
        ):
            return None
        raise
    return proposal


def _temporal_proposal(
    selection: Selection, operative: str
) -> ExtractionProposal | None:
    if operative != selection.source.text:
        return None
    frames: list[TemporalFrame | Passage] = []
    if independent := independent_actions(selection.source):
        frames.extend(independent)
    else:
        for region in sentence_regions(operative):
            if (frame := temporal_frame(region)) is None:
                return None
            frames.append(frame)
        if not any(
            isinstance(frame, TemporalFrame) and frame.scoped for frame in frames
        ):
            return None

    segments = temporal_sentence_segments(selection)
    evidence = Selection(selection.source, (*selection.segments, *segments))
    draft = _Draft()
    roots = []
    for item, segment in zip(frames, segments, strict=True):
        draft.segment = segment.id
        root = (
            _temporal_result(draft, item)
            if isinstance(item, TemporalFrame)
            else draft.node(
                "issue",
                item.text,
                value="ambiguous",
                reason="This separate sentence may describe a possibility. Its legal force is unresolved.",
            )
        )
        roots.append(root)
    if not _link_citations(
        draft, evidence, {}, None, _section_from_metadata(selection)
    ):
        return None
    proposal = draft.proposal(evidence, *roots)
    if not _unique_evidence(proposal, evidence):
        return None
    try:
        _resolve_candidate(selection, proposal)
    except CompilerError as error:
        if all(
            item.code
            in {
                "EVIDENCE_CLAUSE",
                "EVIDENCE_ASSERTION",
                "EVIDENCE_SCOPE",
                "UNACCOUNTED_QUALIFIER",
                "WITHHELD_QUALIFIER_SCOPE",
                "UNRESOLVED_OVERLAP",
                "RESOURCE_LIMIT",
            }
            for item in error.diagnostics
        ):
            return None
        raise
    return proposal


def _single_rule_proposal(
    selection: Selection, operative: str
) -> ExtractionProposal | None:
    if (
        operative != selection.source.text
        or (frame := selection_rule(selection.source)) is None
    ):
        return None
    slices = single_rule_segments(selection)
    material = {
        part: Evidence(segment=segment.id, excerpt=part.text)
        for part, segment in zip(frame.evidence(), slices, strict=True)
    }
    context = Selection(selection.source, (*selection.segments, *slices))
    draft = _Draft()
    words = tuple(material[part] for part in frame.effect)
    effect = draft.node("effect", words[0], value=frame.mode, excerpts=words)
    root = effect
    if frame.exception is not None:
        cue = material[frame.exception]
        test = frame.exception.slice(len(frame.exception.text.split()[0]))
        condition = Evidence(segment=cue.segment, excerpt=test.text)
        root = _except_when(
            draft,
            effect,
            cue,
            _leaf(draft, condition),
            target_evidence=words,
            excerpts=(material[frame.wording],),
        )
    if frame.guards:
        tests = [_leaf(draft, material[part]) for part in frame.guards]
        root = _guarded(
            draft,
            tests[0] if len(tests) == 1 else _test_group(draft, "all", tests),
            root,
            words,
            excerpts=(material[frame.wording],),
        )
    if _link_citations(draft, context, {}, None, _section_from_metadata(selection)):
        proposal = draft.proposal(context, root)
        try:
            _resolve_candidate(selection, proposal)
        except CompilerError as error:
            if any(d.code == "RESOURCE_LIMIT" for d in error.diagnostics):
                return None
            RULE_LOG.info(
                "Single rule rejected in grounding (%s)", error.diagnostics[0].code
            )
            return None
        return proposal
    return None


_CLAIM_DEPENDENCY = re.compile(
    r"\b(?:subsection|section|paragraph|above|below|preceding|following|"
    r"such|other|this|that|these|those|it|they|he|she|them|him|her|their|its|his)\b",
    re.IGNORECASE,
)


def _write_claim(draft: _Draft, claim: WrittenClaim) -> str:
    if claim.qualification == "unresolved":
        return draft.node(
            "issue",
            claim.sentence.text,
            value="ambiguous",
            reason=(
                "The wording gives a condition, but the legal force of its consequence remains unresolved."
                if claim.mode is None
                else "The operative wording is clear, but the governing qualification could not be established."
            ),
        )
    assert claim.mode is not None
    effect = draft.node(
        "effect",
        claim.sentence.slice(0, -1).text
        if claim.citation_context and claim.condition is None
        else claim.effect.text,
        value=claim.mode,
    )
    root = effect
    if claim.qualification == "subject_to":
        assert claim.reference and claim.cue
        root = draft.node("qualified", claim.sentence.text)
        modifier = draft.node("subject_to", claim.cue.text)
        reference = draft.node(
            "reference", claim.reference.text, value="outside_selection"
        )
        draft.link(root, "qualifies", effect, claim.effect.text)
        draft.link(root, "modifier", modifier, claim.cue.text)
        draft.link(modifier, "subject_to", reference, claim.cue.text)
        return root
    if not claim.condition or not claim.cue:
        if claim.citation_context:
            _write_context_reference(draft, claim, effect)
        return root
    test = _leaf(draft, claim.condition.text)
    if claim.citation_context:
        _write_context_reference(draft, claim, test[0])
    elif claim.reference and OTHER_PROVISION.fullmatch(claim.reference.text):
        reference = draft.node(
            "reference", claim.reference.text, value="outside_selection"
        )
        draft.link(test[0], "mentions", reference, claim.reference.text)
    if claim.qualification:
        if claim.qualification == "necessary":
            negative = draft.node("not", claim.cue.text)
            draft.link(negative, "operand", test[0], claim.condition.text)
            test = negative, test[1]
        root = _except_when(
            draft,
            effect,
            claim.cue.text,
            test,
            target_evidence=(claim.effect.text,),
            excerpts=(claim.sentence.text,),
        )
    else:
        root = draft.node("conditional", claim.sentence.text)
        draft.link(root, "when", test[0], claim.cue.text)
        draft.link(root, "then", effect, claim.effect.text)
    return root


def _write_context_reference(draft: _Draft, claim: WrittenClaim, owner: str) -> None:
    assert claim.reference and claim.citation_context
    reference = draft.node("reference", claim.reference.text, value="outside_selection")
    draft.link(owner, "mentions", reference, claim.citation_context.text)


def _complete_claim_proposal(selection: Selection) -> ExtractionProposal | None:
    text = selection.source.text
    claims = source_claims(selection.source)
    if not claims:
        return None
    body = record_body(text)
    if len(claims) == 1:
        if claims[0].sentence != body:
            return None
    else:
        # Mix supported effects and warnings only when the claims account for
        # the whole selection and none refers to another sentence.
        if not any(
            claim.qualification == "unresolved"
            or claim.protected_condition
            or claim.identity
            for claim in claims
        ):
            return None
        end = body.start
        for claim in claims:
            if text[end : claim.sentence.start].strip() or _CLAIM_DEPENDENCY.search(
                claim.effect.text if claim.protected_condition else claim.sentence.text
            ):
                return None
            end = claim.sentence.start + len(claim.sentence.text)
        if end != body.start + len(body.text):
            return None
    draft = _Draft()
    roots = [_write_claim(draft, claim) for claim in claims]
    represented = frozenset(
        (len(text[: claim.reference.start].encode("utf-8")), claim.reference.text)
        for claim in claims
        if claim.citation_context and claim.reference and claim.mode
    )
    if not _link_citations(
        draft,
        selection,
        {},
        None,
        _section_from_metadata(selection),
        represented=represented,
    ):
        return None
    proposal = draft.proposal(selection, *roots)
    if not _unique_evidence(proposal, selection):
        return None
    try:
        _resolve_candidate(selection, proposal)
    except CompilerError:
        return None
    return proposal


def _record_proposal(selection: Selection, operative: str) -> ExtractionProposal | None:
    paragraphs = record_paragraphs(selection.source)
    draft = _Draft()
    if paragraphs:
        if all(claim.unresolved for claim in paragraphs):
            return None
        segments = record_paragraph_segments(selection)
        evidence = Selection(selection.source, (*selection.segments, *segments))
        roots = []
        for claim, segment in zip(paragraphs, segments, strict=True):
            draft.segment = segment.id
            roots.append(_record_result(draft, claim))
    elif (
        (standalone := record_claim(record_body(operative)))
        and standalone.trigger
        and not standalone.unresolved
    ):
        evidence = selection
        roots = [_record_result(draft, standalone)]
    else:
        return None
    if not _link_citations(
        draft, evidence, {}, None, _section_from_metadata(selection)
    ):
        return None
    proposal = draft.proposal(evidence, *roots)
    if not _unique_evidence(proposal, evidence):
        return None
    try:
        _resolve_candidate(selection, proposal)
    except CompilerError as error:
        if all(
            diagnostic.code
            in {
                "EVIDENCE_CLAUSE",
                "EVIDENCE_ASSERTION",
                "EVIDENCE_SCOPE",
                "UNACCOUNTED_QUALIFIER",
                "WITHHELD_QUALIFIER_SCOPE",
                "UNRESOLVED_OVERLAP",
                "RESOURCE_LIMIT",
            }
            for diagnostic in error.diagnostics
        ):
            return None
        raise
    return proposal


def _numbered_actions(
    selection: Selection, draft: _Draft, part: NumberedPart
) -> list[str]:
    body = part.qualification.consequence if part.qualification else part.clause
    if not (part.qualification or part.wider or part.overrides) and (
        scope := action_scope(body)
    ):
        return _composed_result(selection, draft, scope)
    if len(body.text.removesuffix(".")) > MAX_RULE_CHARACTERS:
        return []
    if (leading := _LEADING_TEST_BODY.fullmatch(body.text)) and _mixed_connectives(
        leading[1]
    ):
        return []
    if not any(ref.local_number for ref in part.other_references):
        if local := append_local_actions(selection, draft, body):
            return local
    node_count, link_count = len(draft.nodes), len(draft.links)
    if root := _statement(draft, body.text.removesuffix(".")):
        return [root]
    del draft.nodes[node_count:]
    del draft.links[link_count:]
    if len(list(MODAL_VERB.finditer(body.text))) <= 1:
        if root := _bounded_local_statement(draft, body.text):
            return [root]
        del draft.nodes[node_count:]
        del draft.links[link_count:]
    if (temporal := temporal_frame(body)) and temporal.scoped:
        return [_temporal_result(draft, temporal)]
    if (claim := record_claim(body)) and claim.trigger and not claim.unresolved:
        return [_record_result(draft, claim)]
    return []


def _numbered_remainder(
    selection: Selection, operative: str
) -> ExtractionProposal | None:
    section, parts = numbered_parts(selection.source, stop=len(operative))
    restrictions = subsection_restrictions(parts)
    if any(scope.paired and len(scope.targets) != 2 for scope in restrictions.values()):
        return None
    if not parts:
        return None
    segments = numbered_scope_segments(selection)
    if len(segments) != len(parts) or any(
        part.region.text != segment.text
        for part, segment in zip(parts, segments, strict=True)
    ):
        return None
    context = Selection(
        selection.source,
        (
            *selection.segments,
            *segments,
            *clause_segments(selection),
            *action_scope_segments(selection),
        ),
    )
    draft = _Draft()
    roots: dict[str, list[str]] = {}
    reasons: dict[str, str] = {}
    declarations: list[tuple[NumberedPart, str, str]] = []
    bounded_duties = set()
    duty_parts = set()
    partially_withheld = set()
    local_counts: dict[str, int] = {}
    for part, segment in zip(parts, segments, strict=True):
        qualifier = part.qualification
        if scope := restrictions.get(part.label):
            trial = _Draft()
            supported_restriction = (
                _numbered_power(trial, scope)
                if scope.mode == "power"
                else _numbered_test(trial, scope)
            )
            if not (scope.targets and supported_restriction):
                reasons[part.label] = (
                    "The restriction is written here, but its action or target could not be resolved."
                )
            continue
        if part.overrides:
            reasons[part.label] = (
                "The effect of this override on the cited subsection is unresolved."
            )
            continue
        trial = _Draft()
        local_roots = _numbered_actions(context, trial, part)
        supported = bool(local_roots)
        if part.wider or not (part.locally_stated or supported):
            return None
        if not supported:
            reasons[part.label] = (
                "The clause governed by this citation could not be resolved."
                if qualifier
                else "The wording of this subsection could not be resolved."
            )
        elif len(local_roots) == 1 and any(
            node.id == local_roots[0]
            and node.kind == "effect"
            and node.value in {"require", "prohibit"}
            for node in trial.nodes
        ):
            bounded_duties.add(part.label)
        if supported:
            local_counts[part.label] = len(local_roots)
            if any(node.kind == "issue" for node in trial.nodes):
                partially_withheld.add(part.label)
            effects = [node for node in trial.nodes if node.kind == "effect"]
            if effects and all(
                node.value in {"require", "prohibit"} for node in effects
            ):
                duty_parts.add(part.label)

    by_label = {part.label: part for part in parts}
    # A subject-to wrapper preserves the direction of a dependency. When we
    # withhold one side of an unclassified citation, either side may affect
    # the other. Keep that uncertainty away from independent statements.
    while True:
        added: dict[str, str] = {}
        for part in parts:
            scope = restrictions.get(part.label)
            if (
                scope
                and part.label not in reasons
                and any(
                    ref.local_number not in by_label
                    or ref.local_number in reasons
                    or ref.local_number in partially_withheld
                    or (
                        ref.local_number in restrictions
                        and restrictions[ref.local_number].mode != "power"
                    )
                    or (scope.paired and ref.local_number not in bounded_duties)
                    or scope.target_scope == "unresolved_duty"
                    or (
                        scope.target_scope != "all_rules"
                        and ref.local_number not in duty_parts
                    )
                    or (
                        scope.target_scope == "specific_duty"
                        and ref.local_number is not None
                        and local_counts.get(ref.local_number, 0) != 1
                    )
                    for ref in scope.targets
                )
            ):
                added[part.label] = (
                    "The restriction's target is outside the excerpt or could not be resolved."
                )
            dependencies = scope.targets if scope else part.other_references
            for reference in dependencies:
                target = reference.local_number
                if target is None or target not in by_label or target == part.label:
                    continue
                if (
                    part.label in reasons
                    and target not in reasons
                    and (
                        scope is not None
                        or part.may_restrict(reference, by_label[target])
                    )
                ):
                    added.setdefault(
                        target,
                        f"The unresolved override in subsection ({part.label}) can change this duty."
                        if reference in part.overrides
                        else f"The effect of the withheld citation in subsection ({part.label}) on this duty is unknown.",
                    )
                elif (
                    target in reasons or target in partially_withheld
                ) and part.label not in reasons:
                    added.setdefault(
                        part.label,
                        f"This clause cites subsection ({target}), whose meaning is withheld.",
                    )
        if not added:
            break
        reasons.update(added)
    if len(reasons) == len(parts):
        return None
    if (
        reasons
        and not restrictions
        and not any(part.qualification or part.references for part in parts)
        and not all(
            by_label[label].isolated_mixed_condition
            or by_label[label].proceeding_remedy
            for label in reasons
        )
    ):
        return None

    for part, segment in zip(parts, segments, strict=True):
        draft.segment = segment.id
        if part.label in reasons:
            roots[part.label] = [
                draft.node(
                    "issue",
                    part.region.text,
                    value="unsupported",
                    reason=reasons[part.label],
                )
            ]
            continue
        if scope := restrictions.get(part.label):
            if scope.mode == "power":
                power = _numbered_power(draft, scope)
                assert power is not None
                roots[part.label] = [power]
            continue
        qual = part.qualification
        local_roots = _numbered_actions(context, draft, part)
        assert local_roots
        if qual is None:
            roots[part.label] = local_roots
            continue
        qualified_roots = []
        issues = {node.id for node in draft.nodes if node.kind == "issue"}
        for root in local_roots:
            if root in issues:
                qualified_roots.append(root)
                continue
            qualified = draft.node("qualified", part.clause.text)
            modifier = draft.node("subject_to", qual.cue.text)
            draft.link(qualified, "qualifies", root, qual.consequence.text)
            draft.link(qualified, "modifier", modifier, qual.cue.text)
            declarations.append((part, modifier, segment.id))
            qualified_roots.append(qualified)
        roots[part.label] = qualified_roots
    power_roots = {
        label: nodes[0]
        for label, nodes in roots.items()
        if label not in reasons and label in restrictions
    }
    displayed_citations = set()
    for part, segment in zip(parts, segments, strict=True):
        scope = restrictions.get(part.label)
        if scope is not None and part.label not in reasons:
            draft.segment = segment.id
            for designation in scope.targets:
                label = designation.local_number
                assert label is not None
                words = designation.wording.text
                if scope.mode == "power":
                    displayed_citations.add(
                        (
                            len(
                                selection.source.text[
                                    : designation.wording.start
                                ].encode()
                            ),
                            words,
                        )
                    )
                target_segment = segments[parts.index(by_label[label])]
                target_words = Evidence(
                    segment=target_segment.id, excerpt=by_label[label].clause.text
                )
                wrapped = []
                for target in roots[label]:
                    if scope.mode == "power":
                        wrapper = draft.node("qualified", target_words)
                        modifier = draft.node("subject_to", scope.cue.text)
                        ref = draft.node("reference", words, value="local")
                        draft.link(wrapper, "qualifies", target, target_words)
                        draft.link(wrapper, "modifier", modifier, scope.cue.text, words)
                        draft.link(modifier, "subject_to", ref, scope.cue.text, words)
                        draft.link(ref, "refers_to", power_roots[part.label], words)
                    else:
                        test = _numbered_test(draft, scope)
                        assert test is not None
                        wrapper = _except_when(
                            draft,
                            target,
                            scope.cue.text,
                            test,
                            target_evidence=(target_words, words),
                            excerpts=(words, scope.cue.text),
                        )
                    wrapped.append(wrapper)
                roots[label] = wrapped
    retained = {
        label: nodes[0]
        for label, nodes in roots.items()
        if label not in reasons and label not in partially_withheld and len(nodes) == 1
    }
    for part, modifier, segment_id in declarations:
        draft.segment = segment_id
        qual = part.qualification
        assert qual is not None
        citation = qual.citation
        reference_node = _reference(
            draft,
            citation.wording.text,
            citation.label,
            retained,
            section,
            present=set(by_label),
        )
        draft.link(modifier, "subject_to", reference_node, qual.cue.text)
    if not _link_citations(
        draft,
        context,
        retained,
        set(by_label),
        section,
        represented=frozenset(displayed_citations),
    ):
        return None
    proposal = draft.proposal(
        context, *(root for nodes in roots.values() for root in nodes)
    )
    if not _unique_evidence(proposal, context):
        return None
    try:
        _resolve_candidate(selection, proposal)
    except CompilerError as error:
        if all(
            diagnostic.code
            in {
                "EVIDENCE_SCOPE",
                "EVIDENCE_CLAUSE",
                "EVIDENCE_ASSERTION",
                "UNACCOUNTED_QUALIFIER",
                "WITHHELD_QUALIFIER_SCOPE",
                "RESOURCE_LIMIT",
                "UNRESOLVED_OVERLAP",
            }
            for diagnostic in error.diagnostics
        ):
            return None
        raise
    return proposal


def _illustrated_punishment_partial(draft: _Draft, regions: list[str]) -> list[str]:
    """Retain the stated consequence and flag how its explanations may affect it."""
    if len(regions) < 2:
        return []
    first, *explanations = regions
    for number, explanation in enumerate(explanations, 1):
        heading = _NUMBERED_EXPLANATION.match(explanation)
        if (
            heading is None
            or heading[1] != str(number)
            or any(
                illustration_boundary(line.strip())
                for line in explanation.splitlines()[1:]
            )
        ):
            return []
    heading = _SECTION.match(first)
    body = first[heading.end() :] if heading else first
    match = _ALTERNATIVE_CONDUCT_PUNISHMENT.fullmatch(body)
    if (
        match is None
        or _INTERRUPTED_PUNISHMENT_SCOPE.search(match["trigger"])
        or len(_CONNECTOR.split(match["trigger"])) != 3
        or not is_complete_penalty_effect(match["sanctions"])
    ):
        return []
    sanctions = match["sanctions"]
    effect = draft.node("effect", sanctions, value="require")
    return [
        _guarded(draft, _leaf(draft, match["trigger"]), effect, (sanctions,)),
        *(
            draft.node(
                "issue",
                passage,
                value="unsupported",
                reason="This explanation may affect the offence trigger and remains unresolved.",
            )
            for passage in explanations
        ),
    ]


def _segmented_proposal(
    selection: Selection, operative: str, illustrations: tuple[Anchor, ...] = ()
) -> ExtractionProposal | None:
    """Reuse whole-scope lowering over verified layout and retain exact evidence."""
    if len(illustrations) > MAX_SCOPE_BLOCKS:
        return None
    regions = []
    if illustrations:
        raw = selection.source.original_bytes()
        pieces = []
        start = 0
        for span in illustrations:
            region = raw[start : span.start].decode()
            regions.append(region)
            pieces.append(region)
            # Preserve character positions for evidence in the structured rules.
            pieces.append(re.sub(r"[^\r\n]", " ", raw[span.start : span.end].decode()))
            start = span.end
        regions.append(raw[start:].decode())
        pieces.append(regions[-1])
        operative = "".join(pieces)

    wording = operative.removeprefix("\ufeff").strip()
    heading = _SECTION.match(wording)
    body = wording[heading.end() :] if heading else wording
    subsections = complete_subsections(body)
    rule_text = "".join(regions) if illustrations else operative
    within_limit = len(rule_text.strip().removesuffix(".")) <= MAX_RULE_CHARACTERS
    has_labelled_exceptions = bool(
        NUMBERED_EXCEPTION.search(body) or ORDINAL_EXCEPTION.search(body)
    )
    has_trailing_fragment = bool(TRAILING_NUMERIC_FRAGMENT.search(body))
    if not (
        illustrations or subsections or has_labelled_exceptions or has_trailing_fragment
    ):
        return None

    proposal = None
    if subsections or (within_limit and not _SUBSECTION.match(body)):
        proposal = _scoped_proposal(
            selection, wording, subsection_limit=not within_limit
        )
    if proposal is None and (
        has_labelled_exceptions
        or has_trailing_fragment
        or subsections
        or (within_limit and not _SUBSECTION.match(body))
    ):
        proposal = propose_structured(
            selection, text=operative, bounded_sections=not within_limit
        )
    if not illustrations and not subsections and not within_limit:
        return proposal

    if not regions:
        boundaries = [*(mark.start() for mark in subsections), len(body)]
        regions = [body[start:end] for start, end in pairwise(boundaries)]
    regions = [part.strip() for part in regions if part.strip()]
    if proposal is None:
        draft = _Draft()
        partial = (
            _illustrated_punishment_partial(draft, regions)
            if illustrations
            else _scoped_sentencing_partial(draft, regions)
        )
        if partial:
            candidate = draft.proposal(selection, *partial)
            if _unique_evidence(candidate, selection):
                proposal = candidate
        if proposal is None and not illustrations and subsections:
            proposal = _independent_subsection_partial(
                selection, regions, heading[1].upper() if heading else ""
            )
    if proposal is not None:
        try:
            _resolve_candidate(selection, proposal, excluded=illustrations)
        except CompilerError as error:
            if any(
                diagnostic.code
                not in {
                    "ILLUSTRATION_EVIDENCE",
                    "EVIDENCE_CLAUSE",
                    "EVIDENCE_ASSERTION",
                    "EVIDENCE_SCOPE",
                    "UNACCOUNTED_QUALIFIER",
                    "WITHHELD_QUALIFIER_SCOPE",
                    "RESOURCE_LIMIT",
                }
                for diagnostic in error.diagnostics
            ):
                raise
        else:
            return proposal

    draft = _Draft()
    roots = [
        draft.node(
            "issue",
            region,
            value="unsupported",
            reason="The rules could not resolve this passage in the full selection.",
        )
        for region in regions
    ]
    proposal = draft.proposal(selection, *roots)
    return proposal if _unique_evidence(proposal, selection) else None


def _schedule_proposal(selection: Selection) -> ExtractionProposal | None:
    text = selection.source.text
    if not (entries := schedule_entries(text)):
        return None
    data = selection.source.original_bytes()
    lines = {segment.start: segment for segment in selection.segments[1:]}
    draft = _Draft()
    roots = [
        draft.node(
            "issue",
            data[: entries[0].start].decode().strip(),
            value="unsupported",
            reason="The schedule's legal effect depends on the provision that invokes it.",
        )
    ]
    for entry in entries:
        segment = lines.get(entry.start)
        if segment is None:
            return None
        number = Evidence(
            segment=segment.id, excerpt=data[entry.start : entry.number_end].decode()
        )
        body = Evidence(
            segment=segment.id, excerpt=data[entry.body_start : entry.end].decode()
        )
        roots.append(
            draft.node(
                "issue",
                body,
                value="unsupported",
                excerpts=(number, body),
                reason=f"Schedule entry {entry.number}. {body.excerpt[:155]}",
            )
        )
    proposal = draft.proposal(selection, *roots)
    return proposal if _unique_evidence(proposal, selection) else None


def _before_trailing_section_fragment(
    selection: Selection, operative: str
) -> ExtractionProposal | None:
    match = _TRAILING_SECTION_FRAGMENT.search(operative.rstrip())
    if match is None:
        return None
    body = operative[: match.start()]
    wording = body.removeprefix("\ufeff").strip()
    heading = _SECTION.match(wording)
    operative_body = wording[heading.end() :] if heading else wording
    if _SUBSECTION.match(operative_body) and not complete_subsections(operative_body):
        return None
    proposal = _scoped_proposal(selection, wording) or propose_structured(
        selection, text=body
    )
    if proposal is None or all(node.kind == "issue" for node in proposal.nodes):
        return None
    draft = _Draft(nodes=list(proposal.nodes), links=list(proposal.links))
    issue = draft.node(
        "issue",
        match[0].strip(),
        value="unsupported",
        reason="The isolated trailing bracket fragment has no settled meaning in this selection.",
    )
    combined = draft.proposal(selection, *proposal.roots, issue)
    return combined if _unique_evidence(combined, selection) else None


def _independent_statements(
    selection: Selection, wording: str
) -> ExtractionProposal | None:
    claims = bounded_claims(wording)
    if len(claims) < 2 or _SUBSECTION.search(wording) or inline_subsections(wording):
        return None  # numbered clauses already have their own scope and reference pass
    draft = _Draft()
    roots = []
    segments = modal_sentence_segments(selection)
    if len(segments) != len(claims):
        return None
    for (sentence, mode), segment in zip(claims, segments, strict=True):
        draft.segment = segment.id
        node_count, link_count = len(draft.nodes), len(draft.links)
        root = _statement(draft, sentence["clause"]) if mode else None
        if root is None:
            del draft.nodes[node_count:]
            del draft.links[link_count:]
            root = draft.node(
                "issue",
                sentence[0],
                value="ambiguous" if _AMBIGUOUS.search(sentence[0]) else "unsupported",
                reason="The wording of this clause could not be resolved.",
            )
        roots.append(root)
    proposal = draft.proposal(selection, *roots)
    return (
        proposal
        if _unique_evidence(proposal, Selection(selection.source, segments))
        else None
    )


def _numbered_statement(
    selection: Selection, wording: str
) -> ExtractionProposal | None:
    """Apply the same clause grammar to an isolated numbered provision."""
    heading = _SECTION.match(wording)
    body = wording[heading.end() :].lstrip() if heading else wording
    subsection = _SUBSECTION.match(body)
    if not heading and not subsection:
        return None
    if subsection:
        body = body[subsection.end() :].lstrip()
    if not body.endswith(".") or _INTERNAL_STOP.search(body):
        return None
    draft = _Draft()
    root = _statement(draft, body[:-1])
    if root is None:
        return None
    present = {subsection[1].upper()} if subsection else None
    section = heading[1].upper() if heading else _section_from_metadata(selection)
    if not _link_citations(draft, selection, {}, present, section):
        return None
    proposal = draft.proposal(selection, root)
    return proposal if _unique_evidence(proposal, selection) else None


def group_derivations(selection: Selection) -> Iterator[ExtractionProposal]:
    """Re-derive complete readings using source grammars with explicit role captures."""
    source = selection.source
    illustrations = find_illustrations(source)
    for recognize in (
        propose_contextual_consent,
        propose_sentencing_context,
        propose_dispersal_context,
    ):
        if contextual := recognize(selection, illustrations):
            yield contextual
            return
    if specified := propose_specified_offences(selection):
        yield specified
        return
    prefix = (
        prefix_before_illustrations(source, illustrations) if illustrations else None
    )
    if illustrations and prefix is None:
        spans = interleaved_illustration_spans(source, illustrations)
        if spans and (parts := _segmented_proposal(selection, source.text, spans)):
            yield parts
        return
    operative = prefix.decode() if prefix else source.text
    wording = operative.removeprefix("\ufeff").strip()
    if len(wording.removesuffix(".")) <= MAX_RULE_CHARACTERS:
        if scoped := _scoped_proposal(selection, wording):
            yield scoped
        if structured := propose_structured(selection, text=operative):
            yield structured
        # A receipt grammar ties both articles to the same recipient. Use it only
        # for the single exception on a direct consequence.
        body = record_body(wording).text
        clause = body.removesuffix(".")
        receipt = re.fullmatch(r"(.+?)\s+unless\s+(.+)", clause, re.IGNORECASE)
        if (
            receipt
            and shared_receipt(receipt[2])
            and _effect(_Draft(), receipt[1], wrapped=True)
        ):
            draft = _Draft()
            if root := _statement(draft, clause):
                yield draft.proposal(selection, root)
        if before_fragment := _before_trailing_section_fragment(selection, operative):
            yield before_fragment
    elif segmented := _segmented_proposal(selection, operative):
        yield segmented


def _actor_roster_proposal(selection: Selection) -> ExtractionProposal | None:
    if not (roster := offence_roster(selection.source)):
        return None
    slices = sentencing_segments(selection)
    context = Selection(selection.source, (*selection.segments, *slices))
    evidence = {
        part: Evidence(segment=segment.id, excerpt=part.text)
        for part, segment in zip(
            roster.excerpts, slices[-len(roster.excerpts) :], strict=True
        )
    }
    draft = _Draft()
    roots = []
    for actor in roster.actors:
        guard = _test_group(
            draft,
            "all",
            [
                _leaf(draft, evidence[term])
                for term in (*roster.events[:1], *actor.terms)
            ],
        )
        verdict = evidence[roster.verdict]
        effect = draft.node(
            "effect", verdict, value="state", excerpts=(evidence[actor.actor], verdict)
        )
        roots.append(_guarded(draft, guard, effect, (verdict,)))
    for actor in roster.actors:
        for penalty in roster.penalties:
            assert roster.force and roster.conviction
            guard = _test_group(
                draft,
                "all",
                [
                    _leaf(draft, evidence[term])
                    for term in (*actor.terms, roster.conviction, *penalty.qualifiers)
                ],
            )
            force, sanction = evidence[roster.force], evidence[penalty.sanction]
            effect = draft.node(
                "effect", sanction, value="state", excerpts=(force, sanction)
            )
            roots.append(_guarded(draft, guard, effect, (sanction,)))
    if roster.interaction:
        roots.append(
            draft.node(
                "issue",
                evidence[roster.interaction.connector],
                value="ambiguous",
                reason=PENALTY_INTERACTION_UNRESOLVED,
            )
        )
    if roster.withheld_penalty:
        roots.append(
            draft.node(
                "issue",
                evidence[roster.withheld_penalty],
                value="ambiguous",
                reason=PENALTY_UNRESOLVED,
            )
        )
    if not _link_citations(draft, context, {}, None, _section_from_metadata(selection)):
        return None
    proposal = draft.proposal(context, *roots)
    if not _unique_evidence(proposal, context):
        return None
    try:
        _resolve_candidate(selection, proposal)
    except CompilerError:
        return None
    return proposal


def _sentencing_proposal(selection: Selection) -> ExtractionProposal | None:
    clauses = sentencing_clauses(selection.source)
    if not clauses:
        return None
    context = Selection(
        selection.source, (*selection.segments, *sentencing_segments(selection))
    )
    draft = _Draft()
    roots = []
    next_scope = len(clauses) + 1
    for index, clause in enumerate(clauses, 1):
        draft.segment = f"z{index}"
        if clause.offence:
            roots.append(draft.node("effect", clause.offence.text, value="state"))
        premise = tuple(
            Evidence(segment=draft.segment, excerpt=part.text)
            for part in clause.premise
        )
        if clause.tiers:
            force = Evidence(segment=draft.segment, excerpt=clause.force.text)
            wording = Evidence(segment=draft.segment, excerpt=clause.wording.text)
            for tier in clause.tiers:
                segment = f"z{next_scope}"
                next_scope += 1
                for qualifiers, sanction in tier.branches:
                    scoped = (
                        *premise,
                        *(
                            Evidence(segment=segment, excerpt=part.text)
                            for part in qualifiers
                        ),
                    )
                    guard = draft.node("atom", scoped[0], excerpts=scoped)
                    penalty = Evidence(segment=segment, excerpt=sanction.text)
                    proof = (force, penalty)
                    effect = draft.node(
                        "effect", penalty, value=clause.mode, excerpts=proof
                    )
                    roots.append(
                        _guarded(
                            draft,
                            (guard, scoped),
                            effect,
                            proof,
                            excerpts=(penalty if clause.interaction else wording,),
                        )
                    )
            if clause.interaction:
                connector = Evidence(
                    segment=f"z{next_scope}", excerpt=clause.interaction.connector.text
                )
                roots.append(
                    draft.node(
                        "issue",
                        connector,
                        value="ambiguous",
                        reason=PENALTY_INTERACTION_UNRESOLVED,
                    )
                )
                next_scope += 1
            continue
        guard = draft.node("atom", premise[0], excerpts=premise)
        if clause.supplement:
            draft.segment = f"z{next_scope}"
            next_scope += 2
        consequence = Evidence(segment=draft.segment, excerpt=clause.consequence.text)
        force = Evidence(segment=draft.segment, excerpt=clause.force.text)
        base_evidence: tuple[Evidence, ...] = (consequence,)
        if clause.choice:
            effect = draft.node(
                "sanction_group", clause.sanction_scope.text, value=clause.choice
            )
            for sanction in clause.sanctions:
                member = draft.node("effect", sanction.text, value=clause.mode)
                draft.link(effect, "sanction", member, sanction.text)
        else:
            if clause.base_limb:
                limb = Evidence(segment=draft.segment, excerpt=clause.base_limb.text)
                base_evidence = (force, limb)
            effect = draft.node(
                "effect", consequence, value=clause.mode, excerpts=base_evidence
            )
        wording = Evidence(segment=f"z{index}", excerpt=clause.wording.text)
        roots.append(
            _guarded(
                draft,
                (guard, premise),
                effect,
                base_evidence,
                excerpts=(wording,),
            )
        )
        if supplement := clause.supplement:
            local = f"z{next_scope - 1}"
            fine = Evidence(segment=local, excerpt=supplement.fine.text)
            supplemental_premise = premise + tuple(
                Evidence(segment=local, excerpt=condition.text)
                for condition in supplement.premise
            )
            supplemental_guard = draft.node(
                "atom", supplemental_premise[0], excerpts=supplemental_premise
            )
            supplemental_effect = draft.node(
                "effect", fine, value=clause.mode, excerpts=(force, fine)
            )
            roots.append(
                _guarded(
                    draft,
                    (supplemental_guard, supplemental_premise),
                    supplemental_effect,
                    (force, fine),
                    excerpts=(wording,),
                )
            )
    if not _link_citations(draft, context, {}, None, _section_from_metadata(selection)):
        return None
    proposal = draft.proposal(context, *roots)
    if not _unique_evidence(proposal, context):
        return None
    try:
        _resolve_candidate(selection, proposal)
    except CompilerError:
        return None
    RULE_LOG.info("Selected _sentencing_proposal")
    return proposal


def _written_proposal(selection: Selection) -> ExtractionProposal | None:
    statements = written_provisions(selection.source)
    if not statements:
        return None
    source = selection.source
    segments = numbered_scope_segments(selection) or temporal_sentence_segments(
        selection
    )
    context = Selection(source, (*selection.segments, *segments))
    draft = _Draft()
    roots = []
    for statement in statements:
        # Repeated words must resolve inside their own occurrence, including
        # repeated descriptions on opposite sides of the operative wording.
        sentence = statement.sentence
        offset = len(source.text[: sentence.start].encode())
        draft.segment = next(
            (
                s.id
                for s in segments
                if s.start <= offset
                and s.text.encode().startswith(sentence.text.encode(), offset - s.start)
            ),
            "s0",
        )
        if isinstance(statement, Description):
            roots.append(
                draft.node(
                    "issue",
                    sentence.text,
                    value="unsupported",
                    reason="Legal effect unresolved.",
                )
            )
            continue
        outcome = statement.outcome
        if statement.shared_force and selection.source.text.count(outcome[0].text) > 1:
            # A repeated list heading can be identified by its governing modal.
            outcome = statement.shared_force
        words = tuple(part.text for part in outcome)
        result = draft.node("effect", words[0], excerpts=words, value=statement.mode)
        if statement.condition:
            test = tuple(part.text for part in statement.condition)
            condition = draft.node("atom", test[0], excerpts=test)
            result = _guarded(
                draft,
                (condition, test),
                result,
                words,
                excerpts=(statement.sentence.text,),
            )
        roots.append(result)
    proposal = draft.proposal(context, *roots)
    if not _unique_evidence(proposal, context):
        return None
    return proposal


class RulesExtractor:
    def propose(self, selection: Selection) -> ExtractionProposal:
        proposal = self._propose(selection)
        source = selection.source
        withheld = any(n.kind == "issue" for n in proposal.nodes)
        flat = all(n.kind in {"effect", "reference"} for n in proposal.nodes)
        if (
            (withheld or flat)
            and not find_illustrations(source)
            and (complete := _written_proposal(selection))
            and (
                withheld
                or len(complete.roots) > len(proposal.roots)
                or (
                    len(complete.roots) == len(proposal.roots) > 1
                    and any(n.kind == "conditional" for n in complete.nodes)
                )
            )
        ):
            return complete
        local_owner = (
            has_conduct_qualification(source)
            or has_assessment_wording(source.text)
            or has_earlier_reference(source.text)
        )
        if (
            not local_owner
            and not any(
                node.kind in {"conditional", "exception"} for node in proposal.nodes
            )
            and selection_rule(source) is None
            and not has_scope_wording(source)
            and not source_claims(source)
            and not sentencing_clauses(source)
        ):
            return proposal
        try:
            ground_proposal(selection, proposal)
        except CompilerError as error:
            diagnostic = error.diagnostics[0]
            if diagnostic.code in {"GROUP_SCOPE_UNVERIFIED", "EVIDENCE_SCOPE"} and any(
                n.id == diagnostic.node_id and n.kind in {"all", "any"}
                for n in proposal.nodes
            ):
                resolved, _ = _resolve_candidate(selection, proposal)
                if local := recover_group_scope(
                    selection,
                    proposal,
                    resolved,
                    diagnostic.node_id or "",
                    quote_guard=False,
                    reason=diagnostic.message,
                ):
                    return local
            if any(
                diagnostic.code
                not in {
                    "GROUP_SCOPE_UNVERIFIED",
                    "UNRESOLVED_CONDITION_OWNER",
                    "EVIDENCE_SCOPE",
                    "UNACCOUNTED_QUALIFIER",
                    "EVIDENCE_CLAUSE",
                    "EVIDENCE_ASSERTION",
                }
                for diagnostic in error.diagnostics
            ):
                raise
            if diagnostic.code != "UNRESOLVED_CONDITION_OWNER" and (
                single := _single_rule_proposal(selection, selection.source.text)
            ):
                return single
            if (
                complete := _actor_roster_proposal(selection)
                or _sentencing_proposal(selection)
                or _complete_claim_proposal(selection)
                or _written_proposal(selection)
            ):
                return complete
            draft = _Draft()
            issue = draft.node(
                "issue",
                selection.source.text,
                value="ambiguous",
                reason=(
                    error.diagnostics[0].message
                    if (local_owner or diagnostic.code == "UNRESOLVED_CONDITION_OWNER")
                    and len(error.diagnostics[0].message) <= 240
                    else "The wording of the operative rule or its scope could not be grounded."
                ),
            )
            return draft.proposal(selection, issue)
        if all(node.kind == "issue" for node in proposal.nodes) and not (
            (opening := roster_opening(source)) and opening.inline
        ):
            if single := _single_rule_proposal(selection, selection.source.text):
                return single
        return proposal

    def _propose(self, selection: Selection) -> ExtractionProposal:
        source = selection.source
        original = source.text
        if specified_offences := propose_specified_offences(selection):
            RULE_LOG.info("Selected propose_specified_offences")
            return specified_offences
        if schedule := _schedule_proposal(selection):
            RULE_LOG.info("Selected _schedule_proposal")
            return schedule
        groups = find_illustrations(source)
        for recognize in (
            propose_contextual_consent,
            propose_sentencing_context,
            propose_dispersal_context,
        ):
            if context := recognize(selection, groups):
                RULE_LOG.info("Selected %s", recognize.__name__)
                return context
        prefix = prefix_before_illustrations(source, groups) if groups else None
        if (
            groups
            and prefix is None
            and (spans := interleaved_illustration_spans(source, groups))
        ):
            if segmented := _segmented_proposal(selection, original, spans):
                RULE_LOG.info("Selected _segmented_proposal")
                return segmented
            draft = _Draft()
            issue = draft.node(
                "issue",
                original,
                value="unsupported",
                reason="The rule passages could not be grounded separately from the illustrations.",
            )
            return draft.proposal(selection, issue)
        operative = (
            prefix.decode()
            if prefix is not None and prefix.decode().strip()
            else original
        )
        if operative == original and action_scopes(source):
            if composed := _composed_proposal(selection, operative):
                return composed
            draft = _Draft()
            issue = draft.node(
                "issue",
                original,
                value="ambiguous",
                reason="The selection contains separate actions whose scope could not be established together.",
            )
            return draft.proposal(selection, issue)
        wording = operative.removeprefix("\ufeff").strip()
        text = wording.removesuffix(".")
        draft = _Draft()
        within_limit = len(text) <= MAX_RULE_CHARACTERS
        if (opening := roster_opening(source)) and opening.inline:
            if roster := _actor_roster_proposal(selection):
                return roster
            issue = draft.node(
                "issue",
                original,
                value="ambiguous",
                reason=opening.inline.reason or ROSTER_UNRESOLVED,
            )
            return draft.proposal(selection, issue)
        root: str | None
        if within_limit and (defence := standalone_defence(original)):
            consequence = defence.action.text
            effect = draft.node("effect", consequence, value="state")
            root = _guarded(
                draft, _leaf(draft, defence.whole.text), effect, (consequence,)
            )
        else:
            root = _statement(draft, text) if within_limit else None
        if root is not None:
            linked = _link_citations(
                draft, selection, {}, None, _section_from_metadata(selection)
            )
            proposal = draft.proposal(selection, root)
            if linked and _unique_evidence(proposal, selection):
                RULE_LOG.info("Selected _statement")
                return proposal
            status, reason = (
                "ambiguous",
                "A supporting phrase repeats in the selection.",
            )
        elif within_limit and (
            independent := _independent_statements(selection, wording)
        ):
            RULE_LOG.info("Selected _independent_statements")
            return independent
        elif within_limit and (scoped := _scoped_proposal(selection, wording)):
            RULE_LOG.info("Selected _scoped_proposal")
            return scoped
        elif within_limit and (
            structured := propose_structured(selection, text=operative)
        ):
            return structured
        elif temporal := _temporal_proposal(selection, operative):
            RULE_LOG.info("Selected _temporal_proposal")
            return temporal
        elif remainder := _numbered_remainder(selection, operative):
            RULE_LOG.info("Selected _numbered_remainder")
            return remainder
        elif records := _record_proposal(selection, operative):
            RULE_LOG.info("Selected _record_proposal")
            return records
        elif within_limit and (numbered := _numbered_statement(selection, wording)):
            RULE_LOG.info("Selected _numbered_statement")
            return numbered
        elif within_limit and (
            before_fragment := _before_trailing_section_fragment(selection, operative)
        ):
            RULE_LOG.info("Selected _before_trailing_section_fragment")
            return before_fragment
        elif (
            not within_limit
            and (not groups or prefix is not None)
            and (segmented := _segmented_proposal(selection, operative))
        ):
            RULE_LOG.info("Selected _segmented_proposal")
            return segmented
        elif within_limit and (complete := _complete_claim_proposal(selection)):
            RULE_LOG.info("Selected _complete_claim_proposal")
            return complete
        elif within_limit and (sentencing := _sentencing_proposal(selection)):
            return sentencing
        elif within_limit and (roster := _actor_roster_proposal(selection)):
            return roster
        elif within_limit and roster_opening(selection.source):
            status, reason = ("ambiguous", ROSTER_UNRESOLVED)
        elif within_limit and unresolved_offence_tiers(selection.source):
            status, reason = (
                "ambiguous",
                "The wording does not establish how the offence-history penalties relate to one another.",
            )
        elif within_limit and _DETACHED_ITEM.match(text):
            status, reason = (
                "unsupported",
                "This paragraph starts inside a list. Include the lead-in to identify the rule it qualifies.",
            )
        elif (
            within_limit and text.endswith(("—", "–", ":")) and MODAL_VERB.search(text)
        ):
            status, reason = (
                "unsupported",
                "The selection ends at a list opening. Include the paragraphs to identify the complete rule.",
            )
        elif within_limit and (_AMBIGUOUS.search(text) or _mixed_connectives(text)):
            status, reason = (
                "ambiguous",
                "The deterministic rules cannot resolve the scope of this wording.",
            )
        else:
            status, reason = (
                "unsupported",
                "The selection falls outside the deterministic extraction patterns.",
            )
        draft = _Draft()
        RULE_LOG.info("Withheld selection (%s)", status)
        root = draft.node("issue", original, value=status, reason=reason)
        return draft.proposal(selection, root)
