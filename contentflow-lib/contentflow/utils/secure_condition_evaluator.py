"""
Secure condition evaluation system for pipeline steps.

This module provides a secure way to evaluate conditions on pipeline steps,
allowing for dynamic step execution based on document data while preventing
code injection attacks.
"""

import logging
import re
from typing import Any, Dict, List, Optional, Union
from dataclasses import dataclass
from enum import Enum

class ComparisonOperator(Enum):
    """Supported comparison operators for condition evaluation."""
    EQUALS = "=="
    NOT_EQUALS = "!="
    GREATER_THAN = ">"
    GREATER_THAN_OR_EQUAL = ">="
    LESS_THAN = "<"
    LESS_THAN_OR_EQUAL = "<="
    CONTAINS = "contains"
    NOT_CONTAINS = "not_contains"
    IN = "in"
    NOT_IN = "not_in"
    STARTS_WITH = "starts_with"
    ENDS_WITH = "ends_with"
    REGEX_MATCH = "regex_match"
    IS_EMPTY = "is_empty"
    IS_NOT_EMPTY = "is_not_empty"


class LogicalOperator(Enum):
    """Supported logical operators for combining conditions."""
    AND = "and"
    OR = "or"
    NOT = "not"  # negates a group with a single member


@dataclass
class Condition:
    """Represents a single condition to evaluate."""
    field_path: str  # Dot notation path to the field (e.g., "document_type.primary_type")
    operator: ComparisonOperator
    value: Any = None  # The value to compare against (not needed for is_empty/is_not_empty)
    
    def __post_init__(self):
        """Validate condition parameters."""
        if self.operator in [ComparisonOperator.IS_EMPTY, ComparisonOperator.IS_NOT_EMPTY]:
            if self.value is not None:
                raise ValueError(f"Operator {self.operator.value} should not have a value")
        else:
            if self.value is None:
                raise ValueError(f"Operator {self.operator.value} requires a value")


@dataclass
class ConditionGroup:
    """Represents a group of conditions combined with logical operators."""
    conditions: List[Union[Condition, 'ConditionGroup']]
    logical_operator: LogicalOperator = LogicalOperator.AND


class ConditionEvaluationError(Exception):
    """Exception raised when condition evaluation fails."""
    pass


class SecureConditionEvaluator:
    """
    A secure condition evaluator that prevents code injection while allowing
    flexible condition evaluation on document data.
    """
    
    # Maximum depth for nested field access to prevent stack overflow
    MAX_FIELD_DEPTH = 10
    
    # Pattern for valid field names (alphanumeric, underscore, hyphen)
    VALID_FIELD_PATTERN = re.compile(r'^[a-zA-Z_][a-zA-Z0-9_-]*$')
    
    # Dangerous patterns that should be rejected for security
    DANGEROUS_PATTERNS = [
        '__class__', '__name__', '__module__', '__dict__', '__doc__', '__bases__',
        '__subclasses__', '__mro__', '__globals__', '__locals__', '__builtins__',
        '__import__'
    ]
    
    _NONE_IS_FALSE = {
        ComparisonOperator.GREATER_THAN, ComparisonOperator.GREATER_THAN_OR_EQUAL,
        ComparisonOperator.LESS_THAN, ComparisonOperator.LESS_THAN_OR_EQUAL,
        ComparisonOperator.CONTAINS, ComparisonOperator.STARTS_WITH,
        ComparisonOperator.ENDS_WITH, ComparisonOperator.REGEX_MATCH,
    }
    
    def __init__(self):
        """Initialize the secure condition evaluator."""
        self._compiled_regex_cache = {}
    
    def parse_condition_string(self, condition_string: str) -> ConditionGroup:
        """
        Parse a condition string into a structured ConditionGroup.
        
        Grammar (operator precedence ``not`` > ``and`` > ``or``; parentheses group)::
        
            expression := or_expr
            or_expr    := and_expr ("or" and_expr)*
            and_expr   := not_expr ("and" not_expr)*
            not_expr   := "not" not_expr | "(" expression ")" | comparison
            comparison := field_path unary_operator
                        | field_path binary_operator value
        
        Operators and logical keywords are matched as whole words, so field names and values
        may contain them (``data.kind in ['pdf']``, ``data.contains_pii == true``).
        Quoted values may contain spaces and the words ``and``/``or``.
        
        Supports expressions like:
        - "document_type.primary_type == 'pdf'"
        - "document_type.confidence > 0.8"
        - "document_type.category in ['office_document', 'pdf']"
        - "(data.type == 'invoice' or data.type == 'receipt') and data.amount > 100"
        - "not data.summary is_empty"
        
        Args:
            condition_string: The condition string to parse
            
        Returns:
            ConditionGroup: Parsed condition structure
            
        Raises:
            ConditionEvaluationError: If the condition string is invalid
        """
        if not condition_string or not condition_string.strip():
            raise ConditionEvaluationError("Condition string cannot be empty")
        
        # Remove extra whitespace
        condition_string = condition_string.strip()
        
        # Security validation: check for dangerous patterns in the condition string
        self._validate_condition_security(condition_string)
        
        parser = _ConditionParser(self, condition_string)
        node = parser.parse()
        if isinstance(node, Condition):
            return ConditionGroup([node])
        return node
    
    def _validate_field_path(self, field_path: str):
        """
        Validate that a field path is safe and well-formed.
        
        Args:
            field_path: The field path to validate
            
        Raises:
            ConditionEvaluationError: If the field path is invalid
        """
        if not field_path:
            raise ConditionEvaluationError("Field path cannot be empty")
        
        # Check for dangerous patterns first
        for dangerous_pattern in self.DANGEROUS_PATTERNS:
            if dangerous_pattern in field_path:
                raise ConditionEvaluationError(f"Dangerous pattern detected in field path: {dangerous_pattern}")
        
        # Split by dots and validate each part
        parts = field_path.split('.')
        if len(parts) > self.MAX_FIELD_DEPTH:
            raise ConditionEvaluationError(f"Field path depth exceeds maximum ({self.MAX_FIELD_DEPTH})")
        
        for part in parts:
            if not part:
                raise ConditionEvaluationError("Field path cannot contain empty parts")
            
            # Check for array access patterns like [0] or ['key']
            if '[' in part and ']' in part:
                # Extract the field name and index/key
                field_name = part.split('[')[0]
                index_part = part[part.index('[')+1:part.rindex(']')]
                
                if field_name and not self.VALID_FIELD_PATTERN.match(field_name):
                    raise ConditionEvaluationError(f"Invalid field name: {field_name}")
                
                # Check for dangerous patterns in field name
                for dangerous_pattern in self.DANGEROUS_PATTERNS:
                    if dangerous_pattern in field_name:
                        raise ConditionEvaluationError(f"Dangerous pattern detected in field name: {dangerous_pattern}")
                
                # Validate index (must be integer or quoted string)
                if not (index_part.isdigit() or 
                        (index_part.startswith('"') and index_part.endswith('"')) or
                        (index_part.startswith("'") and index_part.endswith("'"))):
                    raise ConditionEvaluationError(f"Invalid array index: {index_part}")
            else:
                if not self.VALID_FIELD_PATTERN.match(part):
                    raise ConditionEvaluationError(f"Invalid field name: {part}")
                    
                # Check for dangerous patterns in individual parts
                for dangerous_pattern in self.DANGEROUS_PATTERNS:
                    if dangerous_pattern in part:
                        raise ConditionEvaluationError(f"Dangerous pattern detected in field name: {dangerous_pattern}")
    
    def _parse_value(self, value_str: str) -> Any:
        """
        Parse a value string into its appropriate type.
        
        Args:
            value_str: The value string to parse
            
        Returns:
            Any: Parsed value
        """
        value_str = value_str.strip()
        
        # Handle quoted strings
        if ((value_str.startswith('"') and value_str.endswith('"')) or
            (value_str.startswith("'") and value_str.endswith("'"))):
            return value_str[1:-1]  # Remove quotes
        
        # Handle lists/arrays
        if value_str.startswith('[') and value_str.endswith(']'):
            list_content = value_str[1:-1].strip()
            if not list_content:
                return []
            
            # Split by comma and parse each item
            items = []
            for item in list_content.split(','):
                items.append(self._parse_value(item.strip()))
            return items
        
        # Handle booleans
        if value_str.lower() in ['true', 'false']:
            return value_str.lower() == 'true'
        
        # Handle null/none
        if value_str.lower() in ['null', 'none']:
            return None
        
        # Handle numbers
        try:
            if '.' in value_str:
                return float(value_str)
            else:
                return int(value_str)
        except ValueError:
            pass
        
        # Return as string if no other type matches
        return value_str
    
    def evaluate(self, condition_group: ConditionGroup, data: Dict[str, Any]) -> bool:
        """
        Evaluate a condition group against the provided data.
        
        Args:
            condition_group: The condition group to evaluate
            data: The data dictionary to evaluate against
            
        Returns:
            bool: True if the condition is satisfied, False otherwise
            
        Raises:
            ConditionEvaluationError: If evaluation fails
        """
        try:
            return self._evaluate_condition_group(condition_group, data)
        except Exception as e:
            raise ConditionEvaluationError(f"Condition evaluation failed: {str(e)}")
    
    def _evaluate_condition_group(self, condition_group: ConditionGroup, data: Dict[str, Any]) -> bool:
        """
        Evaluate a condition group.
        
        Args:
            condition_group: The condition group to evaluate
            data: The data dictionary to evaluate against
            
        Returns:
            bool: Evaluation result
        """
        results = []
        
        for condition in condition_group.conditions:
            if isinstance(condition, Condition):
                results.append(self._evaluate_single_condition(condition, data))
            elif isinstance(condition, ConditionGroup):
                results.append(self._evaluate_condition_group(condition, data))
            else:
                raise ConditionEvaluationError(f"Invalid condition type: {type(condition)}")
        
        # Apply logical operator
        if condition_group.logical_operator == LogicalOperator.AND:
            return all(results)
        elif condition_group.logical_operator == LogicalOperator.OR:
            return any(results)
        elif condition_group.logical_operator == LogicalOperator.NOT:
            if len(results) != 1:
                raise ConditionEvaluationError("'not' applies to exactly one condition")
            return not results[0]
        else:
            raise ConditionEvaluationError(f"Unknown logical operator: {condition_group.logical_operator}")
    
    def _evaluate_single_condition(self, condition: Condition, data: Dict[str, Any]) -> bool:
        """
        Evaluate a single condition.
        
        Args:
            condition: The condition to evaluate
            data: The data dictionary to evaluate against
            
        Returns:
            bool: Evaluation result
        """
        # Get the field value from the data
        field_value = self._get_field_value(condition.field_path, data)
        
        # A missing field never satisfies an ordering or text comparison
        if field_value is None and condition.operator in self._NONE_IS_FALSE:
            return False
        if field_value is None and condition.operator == ComparisonOperator.NOT_CONTAINS:
            return True
        
        # Evaluate based on operator
        if condition.operator == ComparisonOperator.EQUALS:
            return field_value == condition.value
        elif condition.operator == ComparisonOperator.NOT_EQUALS:
            return field_value != condition.value
        elif condition.operator == ComparisonOperator.GREATER_THAN:
            return field_value > condition.value
        elif condition.operator == ComparisonOperator.GREATER_THAN_OR_EQUAL:
            return field_value >= condition.value
        elif condition.operator == ComparisonOperator.LESS_THAN:
            return field_value < condition.value
        elif condition.operator == ComparisonOperator.LESS_THAN_OR_EQUAL:
            return field_value <= condition.value
        elif condition.operator == ComparisonOperator.CONTAINS:
            return condition.value in field_value
        elif condition.operator == ComparisonOperator.NOT_CONTAINS:
            return condition.value not in field_value
        elif condition.operator == ComparisonOperator.IN:
            return field_value in condition.value
        elif condition.operator == ComparisonOperator.NOT_IN:
            return field_value not in condition.value
        elif condition.operator == ComparisonOperator.STARTS_WITH:
            return str(field_value).startswith(str(condition.value))
        elif condition.operator == ComparisonOperator.ENDS_WITH:
            return str(field_value).endswith(str(condition.value))
        elif condition.operator == ComparisonOperator.REGEX_MATCH:
            return self._regex_match(field_value, condition.value)
        elif condition.operator == ComparisonOperator.IS_EMPTY:
            return field_value is None or field_value == "" or field_value == []
        elif condition.operator == ComparisonOperator.IS_NOT_EMPTY:
            return field_value is not None and field_value != "" and field_value != []
        else:
            raise ConditionEvaluationError(f"Unknown operator: {condition.operator}")
    
    def _get_field_value(self, field_path: str, data: Dict[str, Any]) -> Any:
        """
        Safely get a field value from nested data using dot notation.
        
        Args:
            field_path: Dot notation path to the field
            data: The data dictionary
            
        Returns:
            Any: The field value or None if not found
        """
        parts = field_path.split('.')
        current = data
        
        for part in parts:
            if current is None:
                return None
            
            # Handle array access
            if '[' in part and ']' in part:
                field_name = part.split('[')[0]
                index_part = part[part.index('[')+1:part.rindex(']')]
                
                # Get the field first
                if field_name:
                    if isinstance(current, dict):
                        current = current.get(field_name)
                    else:
                        return None
                
                # Apply index
                if isinstance(current, (list, tuple)):
                    try:
                        index = int(index_part)
                        if 0 <= index < len(current):
                            current = current[index]
                        else:
                            return None
                    except (ValueError, IndexError):
                        return None
                elif isinstance(current, dict):
                    # Remove quotes from string keys
                    key = index_part
                    if ((key.startswith('"') and key.endswith('"')) or
                        (key.startswith("'") and key.endswith("'"))):
                        key = key[1:-1]
                    current = current.get(key)
                else:
                    return None
            else:
                # Simple field access
                if isinstance(current, dict):
                    current = current.get(part)
                else:
                    return None
        
        return current
    
    def _regex_match(self, field_value: Any, pattern: str) -> bool:
        """
        Perform regex matching with caching for performance.
        
        Args:
            field_value: The value to match against
            pattern: The regex pattern
            
        Returns:
            bool: True if the pattern matches, False otherwise
        """
        try:
            # Cache compiled regex patterns
            if pattern not in self._compiled_regex_cache:
                self._compiled_regex_cache[pattern] = re.compile(pattern)
            
            regex = self._compiled_regex_cache[pattern]
            return bool(regex.search(str(field_value)))
        except re.error as e:
            raise ConditionEvaluationError(f"Invalid regex pattern '{pattern}': {e}")
    
    def validate_condition_string(self, condition_string: str) -> List[str]:
        """
        Validate a condition string and return any errors.
        
        Args:
            condition_string: The condition string to validate
            
        Returns:
            List[str]: List of validation errors (empty if valid)
        """
        errors = []
        
        try:
            self.parse_condition_string(condition_string)
        except ConditionEvaluationError as e:
            errors.append(str(e))
        except Exception as e:
            errors.append(f"Unexpected error: {str(e)}")
        
        return errors
    
    def _validate_condition_security(self, condition_string: str):
        """
        Validate that a condition string doesn't contain dangerous patterns.
        
        Args:
            condition_string: The condition string to validate
            
        Raises:
            ConditionEvaluationError: If dangerous patterns are detected
        """
        # Check for semicolons which could be used for command injection
        if ';' in condition_string:
            raise ConditionEvaluationError("Semicolons are not allowed in condition strings")
        
        # Check for dangerous function calls
        dangerous_functions = [
            'eval(', 'exec(', 'compile(', '__import__(', 'open(', 'file(', 
            'input(', 'raw_input(', 'globals(', 'locals(', 'vars(', 'dir(',
            'getattr(', 'setattr(', 'hasattr(', 'delattr('
        ]
        for func in dangerous_functions:
            if func in condition_string:
                raise ConditionEvaluationError(f"Dangerous function call detected: {func}")
        
        # Check for other dangerous patterns
        for dangerous_pattern in self.DANGEROUS_PATTERNS:
            if dangerous_pattern in condition_string:
                raise ConditionEvaluationError(f"Dangerous pattern detected: {dangerous_pattern}")


_SYMBOL_OPERATORS = [
    ("==", ComparisonOperator.EQUALS),
    ("!=", ComparisonOperator.NOT_EQUALS),
    (">=", ComparisonOperator.GREATER_THAN_OR_EQUAL),
    ("<=", ComparisonOperator.LESS_THAN_OR_EQUAL),
    (">", ComparisonOperator.GREATER_THAN),
    ("<", ComparisonOperator.LESS_THAN),
]
_WORD_OPERATORS = {
    op.value: op for op in ComparisonOperator if op.value[0].isalpha()
}
_UNARY_OPERATORS = {ComparisonOperator.IS_EMPTY, ComparisonOperator.IS_NOT_EMPTY}
_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_INDEX_RE = re.compile(r"\[(?:\d+|'[^']*'|\"[^\"]*\")\]")
_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_NUMBER_RE = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?")
_LOGICAL_KEYWORDS = {"and", "or", "not"}


class _ConditionParser:
    """Recursive-descent parser for condition strings (no eval, no Python expressions)."""
    
    def __init__(self, evaluator: "SecureConditionEvaluator", text: str):
        self.evaluator = evaluator
        self.text = text
        self.pos = 0
    
    # -- scanning helpers ---------------------------------------------------
    
    def _skip_ws(self) -> None:
        while self.pos < len(self.text) and self.text[self.pos].isspace():
            self.pos += 1
    
    def _at_end(self) -> bool:
        self._skip_ws()
        return self.pos >= len(self.text)
    
    def _peek_word(self, offset_pos: Optional[int] = None, path_aware: bool = True) -> Optional[str]:
        """The whole word (letters, digits, underscore) at the current position, lower-cased."""
        pos = self.pos if offset_pos is None else offset_pos
        match = _WORD_RE.match(self.text, pos)
        if not match:
            return None
        end = match.end()
        # Where a field path may start, a word followed by '.', '[' or '-' is part of the path
        if path_aware and end < len(self.text) and self.text[end] in ".[-":
            return None
        return match.group(0).lower()
    
    def _accept_word(self, word: str) -> bool:
        self._skip_ws()
        if self._peek_word() == word:
            self.pos += len(word)
            return True
        return False
    
    def _error(self, message: str) -> ConditionEvaluationError:
        return ConditionEvaluationError(f"{message} at position {self.pos} in condition: {self.text}")
    
    # -- grammar ------------------------------------------------------------
    
    def parse(self) -> Union[Condition, ConditionGroup]:
        node = self._parse_or()
        if not self._at_end():
            raise self._error(f"Unexpected text '{self.text[self.pos:]}'")
        return node
    
    def _parse_or(self) -> Union[Condition, ConditionGroup]:
        parts = [self._parse_and()]
        while self._accept_word("or"):
            parts.append(self._parse_and())
        return parts[0] if len(parts) == 1 else ConditionGroup(parts, LogicalOperator.OR)
    
    def _parse_and(self) -> Union[Condition, ConditionGroup]:
        parts = [self._parse_not()]
        while self._accept_word("and"):
            parts.append(self._parse_not())
        return parts[0] if len(parts) == 1 else ConditionGroup(parts, LogicalOperator.AND)
    
    def _parse_not(self) -> Union[Condition, ConditionGroup]:
        self._skip_ws()
        if self._accept_word("not"):
            return ConditionGroup([self._parse_not()], LogicalOperator.NOT)
        if self.pos < len(self.text) and self.text[self.pos] == "(":
            self.pos += 1
            node = self._parse_or()
            self._skip_ws()
            if self.pos >= len(self.text) or self.text[self.pos] != ")":
                raise self._error("Missing closing parenthesis")
            self.pos += 1
            return node
        return self._parse_comparison()
    
    def _parse_comparison(self) -> Condition:
        self._skip_ws()
        field_path = self._read_field_path()
        self.evaluator._validate_field_path(field_path)
        operator = self._read_operator()
        if operator in _UNARY_OPERATORS:
            return Condition(field_path, operator)
        value = self._read_value()
        try:
            return Condition(field_path, operator, value)
        except ValueError as e:
            raise ConditionEvaluationError(str(e))
    
    def _read_field_path(self) -> str:
        start = self.pos
        while True:
            match = _NAME_RE.match(self.text, self.pos)
            if match:
                self.pos = match.end()
            elif self.pos == start or self.text[self.pos:self.pos + 1] != "[":
                break
            while True:
                index = _INDEX_RE.match(self.text, self.pos)
                if not index:
                    break
                self.pos = index.end()
            if self.text[self.pos:self.pos + 1] == "." and self.pos + 1 < len(self.text):
                self.pos += 1
                continue
            break
        field_path = self.text[start:self.pos]
        if not field_path:
            raise self._error("Expected a field path")
        if field_path.lower() in _LOGICAL_KEYWORDS or field_path.lower() in _WORD_OPERATORS:
            raise self._error(f"Expected a field path, found keyword '{field_path}'")
        return field_path
    
    def _read_operator(self) -> ComparisonOperator:
        self._skip_ws()
        for symbol, operator in _SYMBOL_OPERATORS:
            if self.text.startswith(symbol, self.pos):
                self.pos += len(symbol)
                return operator
        word = self._peek_word(path_aware=False)
        if word == "not":
            # "not in" / "not contains" are accepted as aliases of not_in / not_contains
            save = self.pos
            self.pos += 3
            self._skip_ws()
            follow = self._peek_word(path_aware=False)
            if follow in ("in", "contains"):
                self.pos += len(follow)
                return ComparisonOperator.NOT_IN if follow == "in" else ComparisonOperator.NOT_CONTAINS
            self.pos = save
        if word in _WORD_OPERATORS:
            self.pos += len(word)
            return _WORD_OPERATORS[word]
        raise self._error("Expected a comparison operator (==, !=, >, >=, <, <=, in, not_in, contains, "
                          "not_contains, starts_with, ends_with, regex_match, is_empty, is_not_empty)")
    
    def _read_quoted(self) -> str:
        quote = self.text[self.pos]
        end = self.text.find(quote, self.pos + 1)
        if end == -1:
            raise self._error("Unterminated quoted value")
        value = self.text[self.pos + 1:end]
        self.pos = end + 1
        return value
    
    def _read_value(self) -> Any:
        self._skip_ws()
        if self.pos >= len(self.text):
            raise self._error("Expected a value")
        char = self.text[self.pos]
        if char in "'\"":
            return self._read_quoted()
        if char == "[":
            return self._read_list()
        return self._read_bare_value(stop_chars=")")
    
    def _read_list(self) -> List[Any]:
        self.pos += 1  # '['
        items: List[Any] = []
        while True:
            self._skip_ws()
            if self.pos >= len(self.text):
                raise self._error("Unterminated list value")
            if self.text[self.pos] == "]":
                self.pos += 1
                return items
            if self.text[self.pos] in "'\"":
                items.append(self._read_quoted())
            else:
                items.append(self._read_bare_value(stop_chars=",]", stop_at_keywords=False))
            self._skip_ws()
            if self.pos < len(self.text) and self.text[self.pos] == ",":
                self.pos += 1
            elif self.pos < len(self.text) and self.text[self.pos] == "]":
                continue
            else:
                raise self._error("Expected ',' or ']' in list value")
    
    def _read_bare_value(self, stop_chars: str, stop_at_keywords: bool = True) -> Any:
        """An unquoted value: runs until a stop character, a logical keyword or the end."""
        start = self.pos
        while self.pos < len(self.text):
            char = self.text[self.pos]
            if char in stop_chars:
                break
            if stop_at_keywords and char.isspace():
                lookahead = self.pos
                while lookahead < len(self.text) and self.text[lookahead].isspace():
                    lookahead += 1
                if self._peek_word(lookahead) in ("and", "or"):
                    break
            self.pos += 1
        raw = self.text[start:self.pos].strip()
        if not raw:
            raise self._error("Expected a value")
        return self.evaluator._parse_value(raw)


# Convenience functions for common use cases
def evaluate_condition(condition_string: str, data: Dict[str, Any]) -> bool:
    """
    Evaluate a condition string against data.
    
    Args:
        condition_string: The condition string to evaluate
        data: The data dictionary to evaluate against
        
    Returns:
        bool: True if the condition is satisfied, False otherwise
    """
    evaluator = SecureConditionEvaluator()
    condition_group = evaluator.parse_condition_string(condition_string)
    return evaluator.evaluate(condition_group, data)


def validate_condition(condition_string: str) -> List[str]:
    """
    Validate a condition string.
    
    Args:
        condition_string: The condition string to validate
        
    Returns:
        List[str]: List of validation errors (empty if valid)
    """
    evaluator = SecureConditionEvaluator()
    return evaluator.validate_condition_string(condition_string)
