"""
Helpers that normalise executor settings given as YAML values, UI text or JSON text.

Executor settings arrive from three places with different shapes:

- pipeline YAML (native lists and mappings, or strings),
- the web UI (single-line text inputs, so lists arrive as comma-separated text and objects as JSON text),
- the executor catalog defaults.

These helpers accept all of them so an executor reads one consistent Python value.
"""

import json
from typing import Any, List, Optional

_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", ",": ",", "0": "\0"}


def unescape_setting(value: str) -> str:
    """Interpret backslash escapes typed as text (``\\n``, ``\\t``, ``\\r``, ``\\\\``, ``\\,``).

    Real control characters (from a double-quoted YAML string) are kept as they are. Unknown escapes
    are left untouched so regular expressions and Windows paths survive.
    """
    if not isinstance(value, str) or "\\" not in value:
        return value
    out = []
    i = 0
    while i < len(value):
        char = value[i]
        if char == "\\" and i + 1 < len(value) and value[i + 1] in _ESCAPES:
            out.append(_ESCAPES[value[i + 1]])
            i += 2
            continue
        out.append(char)
        i += 1
    return "".join(out)


def _split_unescaped(text: str, separator: str) -> List[str]:
    """Split on a separator character that is not preceded by a backslash."""
    parts, current, i = [], [], 0
    while i < len(text):
        char = text[i]
        if char == "\\" and i + 1 < len(text):
            current.append(text[i:i + 2])
            i += 2
            continue
        if char == separator:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
        i += 1
    parts.append("".join(current))
    return parts


def parse_list_setting(
    value: Any,
    *,
    separator: str = ",",
    strip: bool = True,
    unescape: bool = False,
    keep_empty: bool = False,
) -> Optional[List[Any]]:
    """Return a list from a YAML list, a JSON array string or a comma-separated string.

    Args:
        value: The raw setting value.
        separator: Separator for the text form (default ``,``; ``\\,`` is a literal comma when
            ``unescape`` is set).
        strip: Strip surrounding whitespace from string items (turn off for separators where
            whitespace is meaningful).
        unescape: Interpret ``\\n``, ``\\t``, ``\\r``, ``\\\\`` and ``\\,`` in string items.
        keep_empty: Keep empty string items (for example the ``""`` character-level fallback of a
            text splitter).

    Returns:
        ``None`` when the value is ``None`` or empty text, otherwise a list. Non-string items of a
        list (numbers, mappings) are returned unchanged.
    """
    if value is None:
        return None
    if isinstance(value, (list, tuple, set)):
        items = list(value)
    elif isinstance(value, str):
        text = value
        stripped = text.strip()
        if not stripped and not keep_empty:
            return None
        if stripped.startswith("[") and stripped.endswith("]"):
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, list):
                return parse_list_setting(parsed, separator=separator, strip=strip, unescape=unescape,
                                          keep_empty=keep_empty)
        items = _split_unescaped(text, separator) if (unescape and separator == ",") else text.split(separator)
    else:
        items = [value]

    result = []
    for item in items:
        if isinstance(item, str):
            if unescape:
                item = unescape_setting(item)
            if strip:
                item = item.strip()
            if item == "" and not keep_empty:
                continue
        result.append(item)
    return result


def parse_json_setting(value: Any, *, setting_name: str = "setting", expected: type = dict) -> Any:
    """Return a mapping (or list) from a YAML value or JSON text.

    ``None``, empty text and the literal strings ``"None"``/``"null"`` mean "not set" and return
    ``None``.

    Raises:
        ValueError: If the text is not valid JSON or does not have the expected type.
    """
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if text == "" or text.lower() in ("none", "null"):
            return None
        try:
            value = json.loads(text)
        except json.JSONDecodeError as e:
            raise ValueError(f"'{setting_name}' must be a {expected.__name__} or valid JSON text: {e}") from e
    if expected is not None and not isinstance(value, expected):
        raise ValueError(f"'{setting_name}' must be a {expected.__name__}, got {type(value).__name__}")
    return value
