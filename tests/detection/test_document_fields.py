"""Behavioural tests for label/layout-aware document field detection."""

from __future__ import annotations

import pytest

from tijori_lite.detection import RuleDetector


def _spans(text: str, entity_type: str) -> list[tuple[int, int]]:
    return [
        (finding.start, finding.end)
        for finding in RuleDetector().detect(text)
        if finding.entity_type == entity_type
    ]


def test_detects_labeled_names_father_mother_and_spouse() -> None:
    text = (
        "Name: Ramesh Kumar\n"
        "Father's Name: Suresh Kumar\n"
        "Mother's Name: Sunita Devi\n"
        "Spouse's Name: Meera Sharma\n"
    )
    findings = RuleDetector().detect(text)
    persons = [f for f in findings if f.entity_type == "PERSON"]
    assert [text[f.start : f.end] for f in persons] == [
        "Ramesh Kumar",
        "Suresh Kumar",
        "Sunita Devi",
        "Meera Sharma",
    ]
    # Findings keep offsets only; matched text is not stored on the object.
    assert "Ramesh" not in repr(findings)


def test_detects_pan_card_layout_with_label_only_lines() -> None:
    text = (
        "INCOME TAX DEPARTMENT\n"
        "Permanent Account Number Card\n"
        "ABCPE 1234 F\n"
        "Name\n"
        "RAHUL SHARMA\n"
        "Father's Name\n"
        "SURESH SHARMA\n"
        "Date of Birth\n"
        "01/01/1990\n"
    )
    findings = RuleDetector().detect(text)
    pairs = [(f.entity_type, text[f.start : f.end]) for f in findings]
    assert ("PAN", "ABCPE 1234 F") in pairs
    assert ("PERSON", "RAHUL SHARMA") in pairs
    assert ("PERSON", "SURESH SHARMA") in pairs
    assert ("DOB", "01/01/1990") in pairs


def test_detects_unlabelled_aadhaar_card_name_and_gender() -> None:
    text = (
        "GOVERNMENT OF INDIA\n"
        "PHOTO\n"
        "Ramesh Kumar\n"
        "DOB: 01/01/1990\n"
        "Male\n"
        "Aadhaar No. : 8000 0000 0008\n"
        "Address: 12 Sample Street, Bengaluru, Karnataka 560001\n"
    )
    findings = RuleDetector().detect(text)
    pairs = [(f.entity_type, text[f.start : f.end]) for f in findings]
    assert ("PERSON", "Ramesh Kumar") in pairs
    assert ("DOB", "01/01/1990") in pairs
    assert ("GENDER", "Male") in pairs
    assert ("AADHAAR", "8000 0000 0008") in pairs
    assert ("ADDRESS", "12 Sample Street, Bengaluru, Karnataka 560001") in pairs


def test_detects_multiline_address_until_next_label() -> None:
    text = (
        "Address:\n"
        "12 Sample Street\n"
        "Bengaluru, Karnataka\n"
        "560001\n"
        "DOB: 01/01/1990\n"
        "PAN: ABCPE 1234 F\n"
        "Aadhaar No. : 8000 0000 0008\n"
    )
    findings = RuleDetector().detect(text)
    addresses = [f for f in findings if f.entity_type == "ADDRESS"]
    assert len(addresses) == 1
    span = addresses[0]
    assert text[span.start : span.end] == "12 Sample Street\nBengaluru, Karnataka\n560001"
    assert any(f.entity_type == "DOB" for f in findings)
    assert any(f.entity_type == "PAN" for f in findings)
    assert any(f.entity_type == "AADHAAR" for f in findings)


@pytest.mark.parametrize(
    ("label", "value"),
    [
        ("DOB", "01/01/1990"),
        ("Date of Birth", "1990-01-01"),
        ("D.O.B.", "1 Jan 1990"),
        ("Birth Date", "January 15, 1990"),
        ("Year of Birth", "1990"),
    ],
)
def test_detects_dob_formats(label: str, value: str) -> None:
    text = f"{label}: {value}"
    spans = _spans(text, "DOB")
    assert spans == [(len(label) + 2, len(text))]


@pytest.mark.parametrize(
    "text",
    [
        "DOB: not a date",
        "DOB: 31/02/1990",
        "DOB: 99/99/9999",
        "Date of Birth: 1800-01-01",
    ],
)
def test_rejects_invalid_or_implausible_dob(text: str) -> None:
    assert _spans(text, "DOB") == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Gender: Male", "Male"),
        ("Sex: F", "F"),
        ("लिंग: महिला", None),
        ("GENDER: Transgender", "Transgender"),
    ],
)
def test_gender_label_values(text: str, expected: str | None) -> None:
    spans = _spans(text, "GENDER")
    if expected is None:
        assert spans == []
    else:
        assert [text[start:end] for start, end in spans] == [expected]


def test_standalone_gender_only_in_document_context() -> None:
    plain = "The male candidate and female students were listed."
    assert _spans(plain, "GENDER") == []

    document = "GOVERNMENT OF INDIA\nName: Asha Rao\nDOB: 02/03/1991\nFemale\n"
    spans = _spans(document, "GENDER")
    assert [document[start:end] for start, end in spans] == ["Female"]


@pytest.mark.parametrize(
    "text",
    [
        "Address the issue in the next meeting.",
        "Name of Document: report.pdf",
        "Gender: maybe",
        "The address is not printed here.",
    ],
)
def test_does_not_emit_document_fields_from_prose_or_empty_values(text: str) -> None:
    findings = RuleDetector().detect(text)
    assert [f.entity_type for f in findings if f.entity_type in {"PERSON", "ADDRESS", "DOB", "GENDER"}] == []


def test_empty_name_before_dob_does_not_capture_the_next_label() -> None:
    text = "Name: \nDOB: 01/01/1990"
    findings = RuleDetector().detect(text)
    assert [f.entity_type for f in findings] == ["DOB"]


def test_paragraph_name_without_document_context_is_still_a_person() -> None:
    text = "Ramesh Kumar\nDOB: 01/01/1990"
    findings = RuleDetector().detect(text)
    # Free-prose multi-word capitalized names are detected without a document
    # hint; the explicit DOB label still fires too.
    assert [f.entity_type for f in findings] == ["PERSON", "DOB"]


def test_pan_with_ocr_spaces_offsets_cover_rendered_span() -> None:
    text = "Permanent Account Number Card\nABCPE 1234 F\nName: Rahul Sharma"
    findings = RuleDetector().detect(text)
    pan = next(f for f in findings if f.entity_type == "PAN")
    assert text[pan.start : pan.end] == "ABCPE 1234 F"
    assert "<TJ_PAN_" not in text


def test_detects_fields_in_prose_and_inline_separated_values() -> None:
    text = (
        "My name is Rahul Sharma and my father's name is Suresh Sharma. "
        "My DOB is 12/03/1990. My address is 12 MG Road, Pune 411001. "
        "Gender: Male"
    )
    findings = RuleDetector().detect(text)
    pairs = [(f.entity_type, text[f.start : f.end]) for f in findings]
    assert ("PERSON", "Rahul Sharma") in pairs
    assert ("PERSON", "Suresh Sharma") in pairs
    assert ("DOB", "12/03/1990") in pairs
    assert ("ADDRESS", "12 MG Road, Pune 411001") in pairs
    assert ("GENDER", "Male") in pairs

    inline = (
        "Name: Rahul Sharma, Father's Name: Suresh Sharma, "
        "DOB: 12/03/1990, Address: 12 MG Road, Pune 411001, Gender: Male"
    )
    inline_pairs = [
        (f.entity_type, inline[f.start : f.end])
        for f in RuleDetector().detect(inline)
    ]
    assert ("PERSON", "Rahul Sharma") in inline_pairs
    assert ("PERSON", "Suresh Sharma") in inline_pairs
    assert ("DOB", "12/03/1990") in inline_pairs
    assert ("ADDRESS", "12 MG Road, Pune 411001") in inline_pairs
    assert ("GENDER", "Male") in inline_pairs


def test_lowercase_prose_names_detected_without_capturing_negation() -> None:
    assert [
        (f.entity_type, "my name is rahul sharma"[f.start : f.end])
        for f in RuleDetector().detect("my name is rahul sharma")
    ] == [("PERSON", "rahul sharma")]
    assert [
        f for f in RuleDetector().detect("My name is not available")
        if f.entity_type == "PERSON"
    ] == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Shreyas Jadhav is my name.", ["Shreyas Jadhav"]),
        ("Shreyas Jadhav is a Person.", ["Shreyas Jadhav"]),
        (
            "Shreya Shashidhara Hiremath Rao is a Person.",
            ["Shreya Shashidhara Hiremath Rao"],
        ),
        (
            "Shreyas Jadhav is a person. Please contact Shreyas Jadhav later.",
            ["Shreyas Jadhav", "Shreyas Jadhav"],
        ),
        ("shreyas jadhav is my name.", ["shreyas jadhav"]),
        ("SHREYAS   JADHAV   is   my   name!", ["SHREYAS   JADHAV"]),
        ("Hello, Shreyas Jadhav is my name.", ["Shreyas Jadhav"]),
        ("My name is Shreyas Jadhav.", ["Shreyas Jadhav"]),
        ("I am Shreyas Jadhav.", ["Shreyas Jadhav"]),
        ("I'm Shreyas Jadhav and I need help.", ["Shreyas Jadhav"]),
        ("I\u2019m Shreyas Jadhav, pleased to meet you.", ["Shreyas Jadhav"]),
        ("Please call me Shreyas Jadhav.", ["Shreyas Jadhav"]),
        ("this is Shreyas Jadhav.", ["Shreyas Jadhav"]),
        ("This is A. P. J. Abdul Kalam.", ["A. P. J. Abdul Kalam"]),
        ("I am Shreya Shashidhara Hiremath.", ["Shreya Shashidhara Hiremath"]),
        (
            "Shreyas Jadhav is my name. Please email Shreyas Jadhav later.",
            ["Shreyas Jadhav", "Shreyas Jadhav"],
        ),
        (
            "My name is Shreyas Jadhav. Send shreyas jadhav a copy.",
            ["Shreyas Jadhav", "shreyas jadhav"],
        ),
        ("Shreyas Jadhav is a human.", ["Shreyas Jadhav"]),
        ("Shreyas Jadhav works here.", ["Shreyas Jadhav"]),
        ("Shreyas Jadhav works in Bengaluru.", ["Shreyas Jadhav"]),
        (
            "Please contact Shreyas Jadhav about the report.",
            ["Shreyas Jadhav"],
        ),
        ("Vandana is a person.", ["Vandana"]),
        ("Vandana is a human.", ["Vandana"]),
        ("Vandana is my name.", ["Vandana"]),
        ("My name is Vandana.", ["Vandana"]),
        ("I am Vandana.", ["Vandana"]),
        ("Please call me Vandana.", ["Vandana"]),
    ],
)
def test_detects_free_prose_self_identification_names(
    text: str, expected: list[str]
) -> None:
    findings = RuleDetector().detect(text)
    persons = [f for f in findings if f.entity_type == "PERSON"]
    assert [text[f.start : f.end] for f in persons] == expected
    # Contract: matched values must never be stored on findings.
    for val in expected:
        assert val not in repr(findings)


@pytest.mark.parametrize(
    "text",
    [
        "I am tired",
        "I am happy today",
        "I am a student",
        "I am Going Home",
        "I'm very busy right now",
        "this is a test",
        "This is a test.",
        "this is a great idea",
        "this is not working",
        "This is A Test",
        "my name is unknown",
        "My name is Anonymous",
        "call me later",
        "call me tomorrow morning",
        "Please call me Right Now",
        "Single word name",
        "Gateway Proof",
        "Model Received",
        "Sensitive Data Detected",
    ],
)
def test_free_prose_person_rejects_false_positives_and_unanchored_names(
    text: str,
) -> None:
    findings = RuleDetector().detect(text)
    persons = [f for f in findings if f.entity_type == "PERSON"]
    assert persons == []
