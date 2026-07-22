"""Safe, path-traversal-proof filename generation for generated deliverables."""

import re

_UNSAFE_CHARS_RE = re.compile(r"[^A-Za-z0-9_\-]+")
_MAX_SLUG_LEN = 60


def safe_slug(text: str) -> str:
    """Collapse any string to a filesystem-safe slug - strips path separators,
    dot-dot sequences, and any character outside [A-Za-z0-9_-]."""
    text = text.strip().replace(" ", "_")
    text = _UNSAFE_CHARS_RE.sub("", text)
    text = text.strip("._-")
    if not text:
        text = "unnamed"
    return text[:_MAX_SLUG_LEN]


def deliverable_basename(customer_name: str, project_name: str) -> str:
    return f"{safe_slug(customer_name)}_{safe_slug(project_name)}_Technical_Compliance"


_FORMULA_TRIGGER_CHARS = ("=", "+", "-", "@")


def escape_formula_injection(value: str) -> str:
    """Neutralize spreadsheet formula injection: a cell value beginning with
    =, +, -, or @ is prefixed with a leading apostrophe so openpyxl stores it
    as a literal string rather than a formula, and Excel/LibreOffice render
    it as plain text rather than evaluating it."""
    if value and value[0] in _FORMULA_TRIGGER_CHARS:
        return "'" + value
    return value
