"""Deterministic (non-LLM) classification of a requirement's product-scope
category: whether it asks for evidence a software platform vendor can
document at all, or whether it's inherently a hardware-manufacturing or
third-party-certification claim outside that scope.

This does not change any YES/PARTIALLY/NO verdict - a hardware/certification
requirement with no approved evidence is still honestly NO. It only tags the
row so the aggregate compliance rate can be reported both ways: the raw rate
(everything, as today) and the software-scope rate (excluding requirements
that were never going to be satisfied by product documentation alone, e.g.
"the current transformer casing shall be flame-retardant nylon" or "the
system shall hold IEC 62443 certification").

Regex-only, zero LLM calls, zero added tokens - runs once at extraction time.
"""

import re

RequirementCategory = str  # "software" | "hardware" | "certification"

# Named third-party standards/certification bodies and code patterns. A match
# here means the requirement is fundamentally asking "does this hold formal
# certification X", which a software capability description cannot answer -
# that's a certification/compliance-audit question, not a product-feature one.
_CERTIFICATION_RE = re.compile(
    r"\bIEC\s?\d{2,5}\b"
    r"|\bISO[/\s]?IEC\s?\d{3,6}\b"
    r"|\bISO\s?\d{3,6}\b"
    r"|\bANSI\s?C\d+\b"
    r"|\bITU-T\b"
    r"|\bNIST\s?CSF\b"
    r"|\bOIML\b"
    r"|\bUL\s?\d{2,4}[A-Z]?\d?\b"
    r"|National Electrical Code"
    r"|Water Supply and Sanitation Standards"
    r"|Applicable Standards\b",
    re.IGNORECASE,
)

# Physical construction, electrical, or mechanical specifications of hardware
# devices (meters, current transformers, enclosures) - a software platform
# vendor does not manufacture or certify these components.
_HARDWARE_RE = re.compile(
    r"\bcurrent transformer(s)?\b"
    r"|\bcasing\b"
    r"|\bcore material\b"
    r"|\benclosure rating\b"
    r"|\bIP6\d\b"
    r"|\brated voltage\b"
    r"|\bvoltage input\b"
    r"|\bwithstand voltage\b"
    r"|\bcable entry\b"
    r"|\bDIN rail\b"
    r"|\blithium battery\b"
    r"|\bpipe compatibility\b"
    r"|\bpressure rating\b"
    r"|\bflame retardant\b"
    r"|\bCRGO steel\b"
    r"|\bspare parts\b"
    r"|\blead wires\b",
    re.IGNORECASE,
)


def classify_requirement_scope(text: str) -> RequirementCategory:
    """Certification checked first: a hardware clause that also cites a
    certification code (e.g. "IEC 60044-1" for a current transformer) is
    reported as a certification gap, since that's the more specific claim
    actually being tested."""
    if _CERTIFICATION_RE.search(text):
        return "certification"
    if _HARDWARE_RE.search(text):
        return "hardware"
    return "software"
