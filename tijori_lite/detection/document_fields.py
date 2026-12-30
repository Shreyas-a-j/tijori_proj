"""Label- and layout-aware detection for personal fields in documents.

The rule detector uses this module for personal fields that have no reliable
standalone syntax: names, addresses, dates of birth and gender. Detection is
anchored to visible labels (including label-only lines whose value sits on the
next line) and, for common identity-document layouts, to an unlabelled name
line adjacent to a DOB, gender or identifier field.
For PERSON, conservative free-prose rules also recognize a small set of
context-gated self-identification phrases and repeats within the same message.

Only entity types and character offsets are returned. Matched text is never
stored or logged.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Final

from tijori_lite.contracts import Finding

LABELED_ENTITY_TYPES: Final = frozenset({"PERSON", "ADDRESS", "DOB", "GENDER"})

_LABELS: dict[str, tuple[str, ...]] = {
    "PERSON": (
        "name",
        "full name",
        "candidate name",
        "employee name",
        "student name",
        "patient name",
        "applicant name",
        "holder name",
        "account holder name",
        "account holder",
        "cardholder name",
        "card holder name",
        "customer name",
        "candidate's name",
        "employee's name",
        "student's name",
        "patient's name",
        "applicant's name",
        "holder's name",
        "account holder's name",
        "cardholder's name",
        "card holder's name",
        "customer's name",
        "father's name",
        "fathers name",
        "father name",
        "father / guardian name",
        "father/guardian name",
        "father's / guardian's name",
        "father's/guardian's name",
        "guardian's / father's name",
        "father's / husband's name",
        "father's/husband's name",
        "father's / husband name",
        "father / husband name",
        "father/husband name",
        "husband's / father's name",
        "husband's/father's name",
        "husband / father name",
        "husband/father name",
        "mother's name",
        "mothers name",
        "mother name",
        "mother's maiden name",
        "mothers maiden name",
        "spouse's name",
        "spouses name",
        "spouse name",
        "husband's name",
        "husbands name",
        "husband name",
        "wife's name",
        "wifes name",
        "wife name",
        "guardian's name",
        "guardians name",
        "guardian name",
        "legal guardian name",
        "name of applicant",
        "name of the applicant",
        "name of candidate",
        "name of the candidate",
        "name of employee",
        "name of the employee",
        "name of student",
        "name of the student",
        "name of patient",
        "name of the patient",
        "name of holder",
        "name of the holder",
        "name of father",
        "name of mother",
        "name of spouse",
        "name of guardian",
        "given name",
        "surname",
        "last name",
        "first name",
        "middle name",
        "s/o",
        "d/o",
        "w/o",
        "son of",
        "daughter of",
        "wife of",
        "नाम",
        "पिता का नाम",
        "माता का नाम",
        "अभिभावक का नाम",
    ),
    "ADDRESS": (
        "address",
        "residential address",
        "permanent address",
        "temporary address",
        "communication address",
        "correspondence address",
        "present address",
        "current address",
        "postal address",
        "home address",
        "office address",
        "residence address",
        "full address",
        "address line 1",
        "address line 2",
        "address line 3",
        "address line1",
        "address line2",
        "address line3",
        "addr",
        "पता",
        "आवासीय पता",
        "स्थायी पता",
        "वर्तमान पता",
        "निवास",
    ),
    "DOB": (
        "date of birth",
        "dob",
        "d.o.b.",
        "d.o.b",
        "d o b",
        "birth date",
        "year of birth",
        "birth year",
        "born on",
        "born",
        "जन्म तिथि",
        "जन्म तारीख",
        "जन्म वर्ष",
    ),
    "GENDER": (
        "gender",
        "sex",
        "m/f",
        "लिंग",
    ),
}

_APOSTROPHE_TRANSLATION = str.maketrans(
    {"\u2018": "'", "\u2019": "'", "\u00a0": " "}
)


def _phrase_pattern(label: str) -> str:
    return r"\s+".join(re.escape(part) for part in label.split())


def _collapse(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


_LABEL_TO_ENTITY: dict[str, str] = {}
for _entity_type, _labels in _LABELS.items():
    for _label in _labels:
        _LABEL_TO_ENTITY[_collapse(_label)] = _entity_type

_ALL_LABELS = sorted(_LABEL_TO_ENTITY, key=lambda label: (-len(label), label))
_LABEL_ALTERNATION = "|".join(_phrase_pattern(label) for label in _ALL_LABELS)
_LABEL_RE = re.compile(
    r"^(?P<prefix>[ \t]*(?:(?:\d{1,2}[.)])|[-*•·])?[ \t]*)"
    r"(?P<label>"
    + _LABEL_ALTERNATION
    + r")(?P<tail>.*)$",
    re.IGNORECASE,
)
_LABEL_ANY_RE = re.compile(
    r"(?<![A-Za-z0-9])(?P<label>"
    + _LABEL_ALTERNATION
    + r")(?![A-Za-z0-9])",
    re.IGNORECASE,
)

_MONTH_PATTERN = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?"
    r"|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?"
    r"|dec(?:ember)?)"
)
_DOB_VALUE_RE = re.compile(
    rf"(?:"
    rf"\d{{1,2}}[./-]\d{{1,2}}[./-]\d{{2,4}}"
    rf"|\d{{4}}[./-]\d{{1,2}}[./-]\d{{1,2}}"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH_PATTERN}\.?,?\s+\d{{2,4}}"
    rf"|{_MONTH_PATTERN}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{2,4}}"
    rf"|\d{{4}}"
    rf")(?![0-9A-Za-z])",
    re.IGNORECASE,
)
_GENDER_VALUE_RE = re.compile(
    r"(male|female|transgender|other|m|f|t|o)(?![A-Za-z])",
    re.IGNORECASE,
)

# A unicode "word" made of letters plus common name punctuation. Digits are
# deliberately excluded so IDs and addresses are not mistaken for names.
_NAME_WORD = r"[^\W\d_]+(?:[.'\u2019\-][^\W\d_]+)*\.?"
_NAME_VALUE_RE = re.compile(
    rf"(?:{_NAME_WORD})(?:[ \t]+(?:{_NAME_WORD})){{0,7}}"
)

_NON_NAME_TOKENS: Final = frozenset(
    {
        "government",
        "govt",
        "india",
        "bharat",
        "भारत",
        "सरकार",
        "income",
        "tax",
        "department",
        "permanent",
        "account",
        "number",
        "card",
        "photo",
        "photograph",
        "signature",
        "address",
        "addressline",
        "aadhaar",
        "आधार",
        "uidai",
        "pan",
        "dob",
        "d.o.b",
        "d.o.b.",
        "date",
        "birth",
        "gender",
        "sex",
        "male",
        "female",
        "transgender",
        "other",
        "father",
        "father's",
        "fathers",
        "mother",
        "mother's",
        "mothers",
        "spouse",
        "spouse's",
        "guardian",
        "guardian's",
        "husband",
        "husband's",
        "wife",
        "wife's",
        "name",
        "mobile",
        "phone",
        "email",
        "proof",
        "identity",
        "document",
        "passport",
        "licence",
        "license",
        "voter",
        "election",
        "commission",
        "bank",
        "branch",
        "ifsc",
        "state",
        "district",
        "pin",
        "code",
        "s/o",
        "d/o",
        "w/o",
        "son",
        "daughter",
        "not",
        "none",
        "unknown",
        "anonymous",
        "required",
        "optional",
        "missing",
        "printed",
        "given",
        "shown",
        "below",
        "above",
        "here",
        "there",
        "this",
        "that",
        "please",
        "call",
    }
)

_DOCUMENT_HINT_RE = re.compile(
    r"aadhaar|uidai|आधार|permanent\s+account\s+number|pan\s*card"
    r"|income\s+tax\s+department|government\s+of\s+india|govt\.?\s+of\s+india"
    r"|भारत\s+सरकार|election\s+commission|\bvoter\b|\bepic\b|\bpassport\b"
    r"|driving\s+licen[cs]e|ration\s+card|bank\s+passbook"
    # Aadhaar- or PAN-shaped token also implies an identity-document layout.
    r"|(?<![0-9])[2-9][0-9]{3}[ \t\-]?[0-9]{4}[ \t\-]?[0-9]{4}(?![0-9])"
    r"|(?<![A-Za-z0-9])[A-Z]{5}[0-9]{4}[A-Z](?![A-Za-z0-9])",
    re.IGNORECASE,
)

_ID_LIKE_RE = re.compile(
    r"(?<![0-9])[2-9][0-9]{3}[ \t\-]?[0-9]{4}[ \t\-]?[0-9]{4}(?![0-9])"
    r"|(?<![A-Za-z0-9])[A-Z]{5}[0-9]{4}[A-Z](?![A-Za-z0-9])"
)

_UNLABELED_NAME_NEXT_RE = re.compile(
    r"^\s*(?:dob\b|d\.o\.b\b|date\s+of\s+birth\b|year\s+of\s+birth\b"
    r"|birth\s*(?:date|year)\b|gender\b|sex\b|aadhaar\b|uidai\b|\bpan\b"
    r"|father(?:'s)?\s+name\b|mother(?:'s)?\s+name\b|spouse(?:'s)?\s+name\b"
    r"|address\b|s\s*/\s*o\b|d\s*/\s*o\b|w\s*/\s*o\b)",
    re.IGNORECASE,
)

_ADDRESS_STOP_RE = re.compile(
    r"^(?:government\s+of\s+india|govt\.?\s+of\s+india|भारत\s+सरकार"
    r"|income\s+tax\s+department|permanent\s+account\s+number|aadhaar\b|uidai\b"
    r"|pan\b|gstin\b|ifsc\b|mobile\b|phone\b|email\b|voter\b|epic\b"
    r"|election\s+commission|passport\b|driving\s+licen[cs]e|ration\s+card"
    r"|signature\b|photo(?:graph)?\b)",
    re.IGNORECASE,
)

_FIELD_BOUNDARY_RE = re.compile(
    r"\t|\||;|,"
    r"|\s{2,}(?=(?:DOB|D\.O\.B\.?|Date\s+of\s+Birth|Gender|Sex|Father|Mother"
    r"|Address|PAN|Aadhaar|Mobile|Phone|Email|Signature)\b)"
    r"|\s+(?=(?:DOB|D\.O\.B\.?|Date\s+of\s+Birth|Gender|Sex|Father|Mother"
    r"|Address|PAN|Aadhaar|Mobile|Phone|Email|Signature)\b)",
    re.IGNORECASE,
)

_WS = " \t\u00a0"

# Extra stopwords rejected inside context-gated free-prose PERSON matches so
# ordinary sentences ("I am Going Home", "This is A Test", "call me Right Now")
# are never mistaken for person names.
_PROSE_STOPWORDS: Final = frozenset(
    {
        "a",
        "an",
        "the",
        "am",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "i",
        "im",
        "i'm",
        "me",
        "my",
        "mine",
        "you",
        "your",
        "yours",
        "he",
        "him",
        "his",
        "she",
        "her",
        "hers",
        "we",
        "us",
        "our",
        "they",
        "them",
        "their",
        "it",
        "its",
        "this",
        "that",
        "these",
        "those",
        "hi",
        "hello",
        "hey",
        "yes",
        "no",
        "ok",
        "okay",
        "sure",
        "well",
        "so",
        "but",
        "or",
        "and",
        "for",
        "nor",
        "yet",
        "of",
        "to",
        "in",
        "on",
        "at",
        "by",
        "from",
        "with",
        "about",
        "into",
        "over",
        "after",
        "before",
        "under",
        "between",
        "said",
        "says",
        "say",
        "told",
        "tell",
        "actually",
        "basically",
        "literally",
        "really",
        "very",
        "just",
        "only",
        "also",
        "already",
        "still",
        "always",
        "never",
        "sometimes",
        "maybe",
        "perhaps",
        "probably",
        "test",
        "testing",
        "demo",
        "sample",
        "example",
        "error",
        "issue",
        "bug",
        "problem",
        "question",
        "request",
        "message",
        "note",
        "file",
        "form",
        "page",
        "app",
        "system",
        "service",
        "server",
        "client",
        "gateway",
        "proxy",
        "model",
        "chat",
        "user",
        "admin",
        "developer",
        "student",
        "employee",
        "customer",
        "teacher",
        "engineer",
        "doctor",
        "friend",
        "manager",
        "owner",
        "guest",
        "human",
        "bot",
        "assistant",
        "tired",
        "happy",
        "sad",
        "busy",
        "ready",
        "done",
        "fine",
        "good",
        "bad",
        "great",
        "sorry",
        "late",
        "early",
        "home",
        "work",
        "going",
        "coming",
        "looking",
        "trying",
        "asking",
        "writing",
        "calling",
        "speaking",
        "talking",
        "working",
        "living",
        "checking",
        "sending",
        "using",
        "having",
        "making",
        "getting",
        "taking",
        "giving",
        "running",
        "reading",
        "right",
        "left",
        "now",
        "today",
        "tomorrow",
        "yesterday",
        "later",
        "soon",
        "again",
        "new",
        "old",
        "first",
        "second",
        "last",
        "next",
        "same",
        "different",
        "full",
        "real",
        "true",
        "false",
        "valid",
        "invalid",
        "available",
        "unavailable",
        "anonymous",
        "confidential",
        "secret",
        "private",
        "public",
        "what",
        "who",
        "whom",
        "whose",
        "which",
        "when",
        "where",
        "why",
        "how",
        "if",
        "then",
        "than",
        "because",
        "while",
        "though",
        "although",
        "until",
        "unless",
        "since",
        "whether",
        "please",
        "thank",
        "thanks",
        "welcome",
        "meeting",
        "summary",
        "report",
        "proof",
        "sensitive",
        "data",
        "detected",
        "received",
        "wrote",
        "masking",
        "masked",
        "highlighted",
        "tokens",
        "outbound",
        "works",
        "contact",
        "email",
        "send",
        "lives",
        "live",
        "located",
        "based",
        "studies",
        "study",
        "name",
        "dr",
        "mr",
        "mrs",
        "ms",
        "prof",
    }
)

_PROSE_PREFIX_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?P<cue>i\s+am|i'\s*m|call\s+me|this\s+is)"
    r"[ \t]+",
    re.IGNORECASE,
)

_PROSE_SUFFIX_ANCHOR_RE = re.compile(
    r"[ \t]+is[ \t]+my[ \t]+name(?![A-Za-z0-9])",
    re.IGNORECASE,
)

_PROSE_PERSON_LABEL_ANCHOR_RE = re.compile(
    r"[ \t]+is[ \t]+a[ \t]+(?:person|human)(?![A-Za-z0-9])",
    re.IGNORECASE,
)

_PROSE_SUFFIX_TAIL_RE = re.compile(
    rf"(?P<cand>{_NAME_WORD}(?:[ \t]+{_NAME_WORD}){{0,3}})$",
    re.IGNORECASE,
)

_PROSE_END_RE = re.compile(
    r"[,;|!?()\[\]{}]|\t|(?<![A-Z])\.(?=\s|$)"
    r"|\s+(?:and|or|but|from|with|at|in|on|for|to|of|who|that|which|because"
    r"|when|where|while|please|thank|thanks|living|working|calling|speaking"
    r"|here|today|tomorrow|yesterday|now|is|was|are|were|am)\b",
    re.IGNORECASE,
)

# General free-prose candidate: a sequence of 2–5 capitalized/initial tokens.
# Runs are split on known stopwords so ordinary English phrases do not match.
_PROSE_CAP_TOKEN = r"[A-Z][^\W\d_]*(?:[.'\u2019\-][^\W\d_]+)*\.?"
_GENERAL_PROSE_NAME_RE = re.compile(
    rf"(?<![A-Za-z0-9_@./+\-])"
    rf"(?P<cand>{_PROSE_CAP_TOKEN}(?:[ \t]+{_PROSE_CAP_TOKEN}){{1,4}})"
    rf"(?![A-Za-z0-9_@./+\-])"
)


def _is_capitalized_name_token(token: str) -> bool:
    stripped = token.strip(".")
    if not stripped:
        return False
    # Accept Title Case ("Shreyas", "O'Brien", "Anne-Marie"), initials ("R."),
    # and ALL CAPS ("SHREYAS"). Reject lowercase words ("tired", "test").
    return stripped[0].isupper()


def _valid_prose_person(
    candidate: str,
    *,
    require_capitalized: bool = True,
    allow_four_word_name: bool = False,
    allow_single: bool = False,
) -> bool:
    cleaned = candidate.strip(_WS + ",.;!?")
    if not cleaned or len(cleaned) < 3 or len(cleaned) > 60:
        return False
    if not _NAME_VALUE_RE.fullmatch(cleaned):
        return False
    raw_tokens = cleaned.split()
    non_initials = [tok for tok in raw_tokens if not (len(tok.strip(".")) == 1 and tok.endswith("."))]
    min_words = 1 if allow_single else 2
    if not (min_words <= len(raw_tokens) <= 5) or len(non_initials) == 0:
        return False
    max_name_words = 4 if allow_four_word_name else 3
    if len(raw_tokens) >= 4 and len(non_initials) > max_name_words:
        return False
    for tok in raw_tokens:
        is_initial = len(tok.strip(".")) == 1 and tok.endswith(".")
        low = tok.strip(".").casefold()
        if not low:
            return False
        if not is_initial and (low in _NON_NAME_TOKENS or low in _PROSE_STOPWORDS):
            return False
        if require_capitalized and not _is_capitalized_name_token(tok):
            return False
    return True


def _trim_leading_prose_words(text: str, start: int, end: int) -> tuple[int, int]:
    """Drop leading greetings/conjunctions/stopwords before a suffix-anchored name."""
    segment = text[start:end]
    tokens = list(re.finditer(r"[^\s]+", segment))
    keep_from = 0
    for idx, tok_match in enumerate(tokens):
        low = tok_match.group(0).strip(".,;!?").casefold()
        if low in _NON_NAME_TOKENS or low in _PROSE_STOPWORDS:
            keep_from = idx + 1
    if keep_from >= len(tokens):
        return start, start
    return start + tokens[keep_from].start(), start + tokens[-1].end()


def _detect_prose_person_spans(
    text: str,
    existing_spans: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Find context-gated free-prose PERSON spans and exact repeats in ``text``."""
    normalized = text.translate(_APOSTROPHE_TRANSLATION)
    found: list[tuple[int, int]] = []
    seen_spans: set[tuple[int, int]] = set(existing_spans)
    known_names_folded: set[str] = set()

    def record(start: int, end: int) -> None:
        start, end = _strip_span(text, start, end)
        while end > start and text[end - 1] in ",.;!?":
            end -= 1
        if end <= start:
            return
        if any(not (end <= s or start >= e) for s, e in seen_spans):
            return
        seen_spans.add((start, end))
        found.append((start, end))
        # Normalized key held only in local memory for repeat matching within
        # this single call; never logged or returned.
        known_names_folded.add(re.sub(r"\s+", " ", text[start:end]).casefold())

    # 1. Seed repeat matching with any multi-word PERSON already found by labels
    #    (e.g. "My name is Shreyas Jadhav. Send Shreyas Jadhav the summary.").
    for s, e in existing_spans:
        candidate = text[s:e].strip(_WS + ",.;!?")
        if len(candidate.split()) >= 2:
            known_names_folded.add(re.sub(r"\s+", " ", candidate).casefold())

    # 2. Context-gated label: "<Name> is a Person".
    for anchor in _PROSE_PERSON_LABEL_ANCHOR_RE.finditer(normalized):
        anchor_start = anchor.start()
        line_start = normalized.rfind("\n", 0, anchor_start) + 1
        window_start = max(line_start, anchor_start - 80)
        window = normalized[window_start:anchor_start]
        tail_match = _PROSE_SUFFIX_TAIL_RE.search(window)
        if tail_match is None:
            continue
        cand_start = window_start + tail_match.start("cand")
        cand_end = window_start + tail_match.end("cand")
        candidate = normalized[cand_start:cand_end]
        if _valid_prose_person(
            candidate,
            require_capitalized=True,
            allow_four_word_name=True,
            allow_single=True,
        ):
            record(cand_start, cand_end)

    # 3. Suffix pattern: "<Name> is my name" (handles Title, ALL CAPS, lower).
    #    Scan for the literal anchor first and inspect only the preceding 80
    #    characters on the same line to avoid regex backtracking on large inputs.
    for anchor in _PROSE_SUFFIX_ANCHOR_RE.finditer(normalized):
        anchor_start = anchor.start()
        line_start = normalized.rfind("\n", 0, anchor_start) + 1
        window_start = max(line_start, anchor_start - 80)
        window = normalized[window_start:anchor_start]
        tail_match = _PROSE_SUFFIX_TAIL_RE.search(window)
        if tail_match is None:
            continue
        cand_start = window_start + tail_match.start("cand")
        cand_end = window_start + tail_match.end("cand")
        cand_start, cand_end = _trim_leading_prose_words(normalized, cand_start, cand_end)
        if cand_end <= cand_start:
            continue
        candidate = normalized[cand_start:cand_end]
        if _valid_prose_person(
            candidate, require_capitalized=False, allow_single=True
        ):
            record(cand_start, cand_end)

    # 4. Prefix patterns: "I am <Name>", "I'm <Name>", "call me <Name>", "this is <Name>".
    for match in _PROSE_PREFIX_RE.finditer(normalized):
        after_start = match.end()
        line_end = normalized.find("\n", after_start)
        if line_end == -1:
            line_end = len(normalized)
        suffix = normalized[after_start:line_end]
        boundary = _PROSE_END_RE.search(suffix)
        if boundary is not None:
            suffix = suffix[: boundary.start()]
        s_off, e_off = _strip_span(suffix, 0, len(suffix))
        if e_off <= s_off:
            continue
        candidate = suffix[s_off:e_off].rstrip(_WS + ",.;!?")
        if _valid_prose_person(
            candidate, require_capitalized=True, allow_single=True
        ):
            record(after_start + s_off, after_start + s_off + len(candidate))

    # 5. General free-prose names: 2–5 capitalized/initial tokens anywhere in
    #    a sentence, split into runs on stopwords so ordinary capitalized
    #    phrases ("Gateway Proof", "Model Received") are not treated as names.
    for match in _GENERAL_PROSE_NAME_RE.finditer(normalized):
        cand_start = match.start("cand")
        cand_end = match.end("cand")
        candidate = normalized[cand_start:cand_end]
        run_start = -1
        run_end = -1
        tokens = list(re.finditer(r"[^\s]+", candidate))
        for token_match in tokens:
            raw_tok = token_match.group(0)
            cleaned = raw_tok.strip(",;:!?()[]{}\"'")
            stripped_dots = cleaned.rstrip(".")
            low = stripped_dots.casefold()
            is_initial = len(stripped_dots) == 1 and cleaned.endswith(".")
            is_stop = (
                not is_initial
                and (low in _PROSE_STOPWORDS or low in _NON_NAME_TOKENS)
            )
            if is_stop:
                if run_start >= 0:
                    run_candidate = normalized[run_start:run_end]
                    if _valid_prose_person(
                        run_candidate,
                        require_capitalized=True,
                        allow_four_word_name=True,
                    ):
                        record(run_start, run_end)
                    run_start = -1
                    run_end = -1
                continue
            token_start = cand_start + token_match.start()
            token_end = cand_start + token_match.end()
            if run_start < 0:
                run_start = token_start
            run_end = token_end
        if run_start >= 0:
            run_candidate = normalized[run_start:run_end]
            if _valid_prose_person(
                run_candidate,
                require_capitalized=True,
                allow_four_word_name=True,
            ):
                record(run_start, run_end)

    # 6. Repeated occurrences of any multi-word prose PERSON name found above.
    for folded in sorted(known_names_folded, key=len, reverse=True):
        parts = folded.split()
        if len(parts) < 2:
            continue
        rep_re = re.compile(
            r"(?<![A-Za-z0-9])"
            + r"[ \t]+".join(re.escape(part) for part in parts)
            + r"(?![A-Za-z0-9])",
            re.IGNORECASE,
        )
        for rep_match in rep_re.finditer(normalized):
            rs, re_ = rep_match.start(), rep_match.end()
            if any(not (re_ <= es or rs >= ee) for es, ee in seen_spans):
                continue
            record(rs, re_)

    return found


def _normalize_line(line: str) -> str:
    return line.translate(_APOSTROPHE_TRANSLATION)


def _lstrip_ws(value: str) -> int:
    count = 0
    while count < len(value) and value[count] in _WS:
        count += 1
    return count


def _split_lines(text: str) -> list[tuple[int, str]]:
    lines: list[tuple[int, str]] = []
    offset = 0
    for raw in text.splitlines(keepends=True):
        lines.append((offset, raw.rstrip("\r\n")))
        offset += len(raw)
    return lines


def _next_nonempty(lines: list[tuple[int, str]], index: int) -> int | None:
    cursor = index + 1
    while cursor < len(lines) and not lines[cursor][1].strip():
        cursor += 1
    return cursor if cursor < len(lines) else None


def _parse_label_line(line: str) -> tuple[str, int] | None:
    normalized = _normalize_line(line)
    match = _LABEL_RE.match(normalized)
    if match is None:
        return None
    tail = match.group("tail")
    if tail and (tail[0].isalnum() or tail[0] == "_"):
        return None
    entity_type = _LABEL_TO_ENTITY.get(_collapse(match.group("label")))
    if entity_type is None:
        return None
    return entity_type, match.start("tail")


def _format_hint_length(value: str) -> int:
    if not value.startswith("("):
        return 0
    close = value.find(")")
    if close < 0 or close > 32:
        return 0
    inside = value[1:close].casefold()
    if not any(token in inside for token in ("dd", "mm", "yyyy", "yy", "date", "format")):
        return 0
    return close + 1


def _delimiter_selection(
    line: str, tail_start: int, *, allow_lowercase: bool = False
) -> tuple[str, int, str] | None:
    """Classify what follows a label.

    Returns ``("next", 0, "")`` when the value is on the next line,
    ``("value", start, suffix)`` for a same-line value, or ``None`` when the
    label is part of prose rather than a field line.
    """
    rest = line[tail_start:]
    if not rest.strip(_WS):
        return ("next", 0, "")

    leading = _lstrip_ws(rest)
    after = rest[leading:]
    consumed = leading
    hint_len = _format_hint_length(after)
    if hint_len:
        consumed += hint_len
        after = after[hint_len:]
        spaces = _lstrip_ws(after)
        consumed += spaces
        after = after[spaces:]
    if not after.strip(_WS):
        return ("next", 0, "")

    if after[0] in ":：-–—.=":
        punctuation_skip = 1
        rest_after = after[punctuation_skip:]
        spaces = _lstrip_ws(rest_after)
        punctuation_skip += spaces
        value = rest_after[spaces:]
        if not value.strip(_WS):
            return ("next", 0, "")
        value_start = tail_start + consumed + punctuation_skip
        return ("value", value_start, value)

    if leading > 0:
        candidate = after
        is_match = re.match(r"(?:is|was|are)[ \t]+", candidate, re.IGNORECASE)
        if is_match is not None:
            consumed += is_match.end()
            candidate = candidate[is_match.end() :]
        if not candidate:
            return ("next", 0, "")
        if (
            allow_lowercase
            or leading >= 2
            or "\t" in rest[:leading]
            or not candidate[0].islower()
        ):
            return ("value", tail_start + consumed, candidate)
    return None


def _label_matches(line: str) -> list[tuple[int, int, str]]:
    """Return ``(label_start, label_end, entity_type)`` for every label."""
    normalized = _normalize_line(line)
    matches: list[tuple[int, int, str]] = []
    cursor = 0
    while cursor < len(normalized):
        match = _LABEL_ANY_RE.search(normalized, cursor)
        if match is None:
            break
        entity_type = _LABEL_TO_ENTITY.get(_collapse(match.group("label")))
        start = match.start("label")
        end = match.end("label")
        if entity_type is not None:
            matches.append((start, end, entity_type))
        cursor = max(end, start + 1)
    return matches


_CONNECTOR_TAIL_RE = re.compile(
    r"(?:[\s,;|&]+|\b(?:and|&|my|his|her|our|their|its)\b)+$",
    re.IGNORECASE,
)


def _trim_before_label(line: str, end: int) -> int:
    """Drop separators/connectors sitting before the next field label."""
    prefix = line[:end]
    trimmed = _CONNECTOR_TAIL_RE.sub("", prefix)
    return len(trimmed)


_PERSON_END_RE = re.compile(
    r"[,;|]|\t|\s+(?:and|&)\s+|\.(?=\s|$)", re.IGNORECASE
)


def _trim_value_end(value: str) -> str:
    return value.rstrip(_WS + ",;.")


def _strip_span(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start] in _WS:
        start += 1
    while end > start and text[end - 1] in _WS:
        end -= 1
    return start, end


def _valid_person_name(value: str) -> bool:
    candidate = value.strip(_WS)
    if not candidate or len(candidate) > 80:
        return False
    if not _NAME_VALUE_RE.fullmatch(candidate):
        return False
    words = [word.strip(".").casefold() for word in candidate.split()]
    if not words or len(words) > 6:
        return False
    if any(word in _NON_NAME_TOKENS for word in words):
        return False
    return True


def _person_value(
    line: str, value_start: int, line_start: int
) -> tuple[int, int] | None:
    suffix = line[value_start:]
    boundary = _FIELD_BOUNDARY_RE.search(suffix)
    if boundary is not None:
        suffix = suffix[: boundary.start()]
    prose_boundary = _PERSON_END_RE.search(suffix)
    if prose_boundary is not None:
        suffix = suffix[: prose_boundary.start()]
    start, end = _strip_span(suffix, 0, len(suffix))
    if end <= start:
        return None
    candidate = _trim_value_end(suffix[start:end])
    if not _valid_person_name(candidate):
        return None
    end = start + len(candidate)
    return line_start + value_start + start, line_start + value_start + end


def _extract_year(token: str) -> int | None:
    try:
        year = int(token)
    except ValueError:
        return None
    if len(token) == 2:
        year += 1900 if year >= 30 else 2000
    if not 1900 <= year <= 2100:
        return None
    return year


def _valid_date(year: int, month: int, day: int) -> bool:
    try:
        date(year, month, day)
    except ValueError:
        return False
    return True


def _valid_dob(value: str) -> bool:
    candidate = value.strip()
    if re.fullmatch(r"\d{4}", candidate):
        year = _extract_year(candidate)
        return year is not None

    numeric = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})", candidate)
    if numeric is not None:
        first, second, year_text = numeric.groups()
        year = _extract_year(year_text)
        if year is None:
            return False
        a, b = int(first), int(second)
        return _valid_date(year, b, a) or _valid_date(year, a, b)

    iso = re.fullmatch(r"(\d{4})[./-](\d{1,2})[./-](\d{1,2})", candidate)
    if iso is not None:
        year = _extract_year(iso.group(1))
        if year is None:
            return False
        return _valid_date(year, int(iso.group(2)), int(iso.group(3)))

    month_day = re.fullmatch(
        rf"(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_PATTERN})\.?,?\s+(\d{{2,4}})",
        candidate,
        re.IGNORECASE,
    )
    if month_day is not None:
        day = int(month_day.group(1))
        month_word = month_day.group(2)[:3].casefold()
        year = _extract_year(month_day.group(3))
        return _parse_month_date(year, month_word, day)

    day_month = re.fullmatch(
        rf"({_MONTH_PATTERN})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{2,4}})",
        candidate,
        re.IGNORECASE,
    )
    if day_month is not None:
        month_word = day_month.group(1)[:3].casefold()
        day = int(day_month.group(2))
        year = _extract_year(day_month.group(3))
        return _parse_month_date(year, month_word, day)
    return False


_MONTHS: Final = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}


def _parse_month_date(year: int | None, month_word: str, day: int) -> bool:
    if year is None:
        return False
    month = _MONTHS.get(month_word)
    if month is None:
        return False
    return _valid_date(year, month, day)


def _dob_value(
    line: str, value_start: int, line_start: int
) -> tuple[int, int] | None:
    suffix = line[value_start:]
    leading = _lstrip_ws(suffix)
    candidate_start = value_start + leading
    match = _DOB_VALUE_RE.match(line, candidate_start)
    if match is None:
        return None
    if not _valid_dob(match.group(0)):
        return None
    return line_start + match.start(), line_start + match.end()


def _gender_value(
    line: str, value_start: int, line_start: int
) -> tuple[int, int] | None:
    suffix = line[value_start:]
    leading = _lstrip_ws(suffix)
    candidate_start = value_start + leading
    match = _GENDER_VALUE_RE.match(line, candidate_start)
    if match is None:
        return None
    value = match.group(1).casefold()
    if value in {"m", "f", "t", "o"}:
        # Single-letter values are only safe when an explicit label introduced
        # them (the caller only invokes this after label parsing).
        pass
    return line_start + match.start(), line_start + match.end()


def _valid_address(value: str) -> bool:
    candidate = value.strip(_WS)
    if len(candidate) < 3 or len(candidate) > 600:
        return False
    if _parse_label_line(candidate.splitlines()[0]) is not None:
        return False
    return any(ch.isalnum() for ch in candidate)


def _address_span(
    lines: list[tuple[int, str]],
    index: int,
    value_start: int,
    *,
    line_limit: int | None = None,
) -> tuple[int, int] | None:
    line_start, line = lines[index]
    if line_limit is not None:
        line = line[:line_limit]
    suffix = line[value_start:]
    boundary = re.search(r"\t|\|", suffix)
    if boundary is not None:
        suffix = suffix[: boundary.start()]
    start_in_line, end_in_line = _strip_span(suffix, 0, len(suffix))
    if end_in_line <= start_in_line:
        return None
    first_value = suffix[start_in_line:end_in_line].rstrip(_WS + ",;.")
    if not _valid_address(first_value):
        return None

    global_start = line_start + value_start + start_in_line
    global_end = global_start + len(first_value)
    in_span = first_value
    inline_bounded = (
        line_limit is not None and line_limit < len(lines[index][1])
    )
    cursor = index + 1
    added = 0
    while not inline_bounded and cursor < len(lines) and added < 5:
        next_start, next_line = lines[cursor]
        if not next_line.strip():
            break
        if _parse_label_line(next_line) is not None:
            break
        if _ADDRESS_STOP_RE.match(next_line.strip()) is not None:
            break
        if _GENDER_VALUE_RE.fullmatch(next_line.strip()) is not None:
            break
        candidate = next_line.strip(_WS)
        if not candidate:
            break
        in_span = in_span + "\n" + candidate
        if not _valid_address(in_span):
            break
        lead = _lstrip_ws(next_line)
        trim_end = len(next_line.rstrip(_WS))
        if trim_end <= lead:
            break
        global_end = next_start + trim_end
        cursor += 1
        added += 1
    return global_start, global_end


def _is_name_like_line(line: str) -> bool:
    candidate = line.strip(_WS)
    if not candidate:
        return False
    if len(candidate) > 60:
        return False
    if _parse_label_line(candidate) is not None:
        return False
    words = candidate.split()
    if not 1 <= len(words) <= 5:
        return False
    if any(any(ch.isdigit() for ch in word) for word in words):
        return False
    return _valid_person_name(candidate)


def _is_gender_token(value: str) -> bool:
    return value.strip(_WS).casefold() in {"male", "female", "transgender"}


def detect_labeled_fields(text: str) -> list[Finding]:
    """Return document-field findings sorted by offset.

    ``PERSON`` covers holder, father/mother/spouse/guardian names and the
    unlabelled name line found on common Indian ID-card layouts. ``ADDRESS``,
    ``DOB`` and ``GENDER`` are emitted only from an explicit label or a clear
    document-layout context. The function is total for normal strings and never
    returns matched text.
    """
    if not text:
        return []
    lines = _split_lines(text)
    findings: list[tuple[str, int, int]] = []
    seen: set[tuple[str, int, int]] = set()

    def add(entity_type: str, start: int, end: int) -> None:
        if end <= start:
            return
        key = (entity_type, start, end)
        if key in seen:
            return
        seen.add(key)
        findings.append(key)

    for index, (_line_start, line) in enumerate(lines):
        if not line.strip():
            continue
        labels = _label_matches(line)
        if not labels:
            continue
        for position, (_label_start, label_end, entity_type) in enumerate(labels):
            next_label = labels[position + 1][0] if position + 1 < len(labels) else None
            if next_label is not None:
                delimiter_line = line[: _trim_before_label(line, next_label)]
            else:
                delimiter_line = line
            selection = _delimiter_selection(
                delimiter_line,
                label_end,
                allow_lowercase=entity_type in {"PERSON", "GENDER"},
            )
            if selection is None:
                continue

            kind, value_start, _suffix = selection
            target_index = index
            line_limit: int | None = None
            if kind == "next":
                next_index = _next_nonempty(lines, index)
                if next_index is None:
                    continue
                next_line = lines[next_index][1]
                if _parse_label_line(next_line) is not None:
                    continue
                if not next_line.strip():
                    continue
                target_index = next_index
                target_line = next_line
                target_start = _lstrip_ws(target_line)
                target_line_start = lines[target_index][0]
            else:
                target_line = delimiter_line
                target_start = value_start
                target_line_start = lines[target_index][0]
                if kind == "value":
                    target_line_start = lines[index][0]
                    target_start = value_start
                    line_limit = len(delimiter_line)

            if entity_type == "PERSON":
                span = _person_value(target_line, target_start, target_line_start)
                if span is not None:
                    add("PERSON", span[0], span[1])
            elif entity_type == "DOB":
                span = _dob_value(target_line, target_start, target_line_start)
                if span is not None:
                    add("DOB", span[0], span[1])
            elif entity_type == "GENDER":
                span = _gender_value(target_line, target_start, target_line_start)
                if span is not None:
                    add("GENDER", span[0], span[1])
            elif entity_type == "ADDRESS":
                span = _address_span(
                    lines,
                    target_index,
                    target_start,
                    line_limit=line_limit,
                )
                if span is not None:
                    add("ADDRESS", span[0], span[1])

    document_context = _DOCUMENT_HINT_RE.search(text) is not None
    if document_context:
        # Unlabelled gender tokens on ID cards (e.g. the "Male" line below DOB).
        for line_start, line in lines:
            stripped = line.strip(_WS)
            if _is_gender_token(stripped):
                start = line_start + _lstrip_ws(line)
                add("GENDER", start, start + len(stripped))

        # Common card layout: an unlabelled name line immediately before DOB,
        # gender, an ID number or an explicit field label.
        for index, (line_start, line) in enumerate(lines):
            if not _is_name_like_line(line):
                continue
            next_index = _next_nonempty(lines, index)
            if next_index is None:
                continue
            next_line = lines[next_index][1].strip(_WS)
            if not next_line:
                continue
            if (
                _UNLABELED_NAME_NEXT_RE.match(next_line) is None
                and not _is_gender_token(next_line)
                and _ID_LIKE_RE.search(next_line) is None
            ):
                continue
            candidate = line.strip(_WS)
            start = line_start + _lstrip_ws(line)
            add("PERSON", start, start + len(candidate))

    existing_person_spans = [
        (start, end) for entity_type, start, end in findings if entity_type == "PERSON"
    ]
    for start, end in _detect_prose_person_spans(text, existing_person_spans):
        add("PERSON", start, end)

    ordered = sorted(findings, key=lambda item: (item[1], item[2], item[0]))
    return [Finding(entity_type=item[0], start=item[1], end=item[2]) for item in ordered]
