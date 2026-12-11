"""Tests for the condition parser: whole-word operators, precedence, parentheses and safety."""

import pytest

from contentflow.utils.secure_condition_evaluator import (
    ConditionEvaluationError,
    SecureConditionEvaluator,
    evaluate_condition,
    validate_condition,
)

ITEM = {
    "id": {"filename": "Q1.PDF"},
    "data": {
        "kind": "pdf",
        "contains_pii": True,
        "title": "Terms and conditions",
        "n": 5,
        "pages": [{"text": "x"}],
        "summary": "",
    },
    "summary_data": {"language": "en"},
}


@pytest.mark.parametrize(
    "expression, expected",
    [
        # Field names containing operator words (previously split in the wrong place)
        ("data.kind in ['pdf', 'docx']", True),
        ("data.kind not_in ['pdf']", False),
        ("data.contains_pii == true", True),
        # Logical keywords inside quoted values
        ("data.title == 'Terms and conditions'", True),
        ("data.title contains ' or ' or data.n == 5", True),
        # 'and' binds tighter than 'or'
        ("data.n == 5 or data.n == 6 and data.kind == 'docx'", True),
        # Parentheses group
        ("(data.n == 5 or data.n == 6) and data.kind == 'docx'", False),
        ("summary_data.language == 'en' and (data.n < 3 or data.n >= 5)", True),
        # 'not' binds tighter than 'and'
        ("not data.kind == 'docx' and data.n > 2", True),
        ("not (data.kind == 'pdf' and data.n > 2)", False),
        ("data.kind not in ['docx']", True),
        ("data.summary is_empty", True),
        ("id.filename regex_match '(?i)\\.pdf$'", True),
        ("data.pages[0].text == x", True),
        ("data.kind == pdf", True),
        # A missing field does not raise for ordering comparisons
        ("data.missing > 3", False),
        ("data.missing != 3", True),
    ],
)
def test_evaluate(expression, expected):
    assert evaluate_condition(expression, ITEM) is expected


def test_existing_and_or_expressions_keep_working():
    evaluator = SecureConditionEvaluator()
    group = evaluator.parse_condition_string("data.kind == 'pdf' AND summary_data.language == 'en'")
    assert evaluator.evaluate(group, ITEM) is True
    group = evaluator.parse_condition_string("data.kind == 'docx' or data.kind == 'pdf'")
    assert evaluator.evaluate(group, ITEM) is True


@pytest.mark.parametrize(
    "expression",
    [
        "data.x == 1; import os",
        "data.__class__ == 1",
        "data.x == eval(1)",
        "(data.x == 1",
        "data.x ==",
        "data.x foo 1",
        "and == 1",
        "data.x == 'unterminated",
    ],
)
def test_invalid_or_unsafe_expressions_are_rejected(expression):
    assert validate_condition(expression)
    with pytest.raises(ConditionEvaluationError):
        SecureConditionEvaluator().parse_condition_string(expression)
