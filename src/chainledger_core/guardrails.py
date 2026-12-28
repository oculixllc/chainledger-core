"""
chainledger_core.guardrails
=============================

Operationalizes the non-negotiable rule stated in Business Plan v3.1 §6
and repeated in the Terms of Service, GCP Foundation Maximization Plan,
and Brand & Domain Strategy: ChainLedgerAI is neutral on-chain data,
never an AML/sanctions/compliance/risk-scoring tool -- in the product,
the docs, or the domain.

Until now that rule lived only in prose. This module is the code-level
check: anything ChainLedgerAI generates as natural-language text (e.g.
an AI-written summary) gets checked against it before it's returned.
"""

from __future__ import annotations

import re

# Deliberately conservative: false positives (blocking a borderline-fine
# sentence) are cheap to work around by rephrasing; false negatives (letting
# compliance-framing or risk-scoring language through) are the actual risk
# this guards against. Word separators are normalized (spaces, hyphens,
# underscores) to prevent evasion.
BANNED_TERMS = [
    r"\bAML\b",
    r"anti[\s\-_]*money[\s\-_]*laundering",
    r"\bK\.?Y\.?C\.?\b",
    r"know[\s\-_]*your[\s\-_]*customer",
    r"sanctions?(?:[\s\-_]*(?:list|screening|check|address))?",
    r"\bOFAC\b",
    r"risk[\s\-_]*(?:score|rating|level)",
    r"high[\s\-_]*risk",
    r"low[\s\-_]*risk",
    r"fraud[\s\-_]*(?:score|risk|detection)",
    r"compliance[\s\-_]*(?:check|flag|status|risk)",
    r"money[\s\-_]*laundering",
    r"suspicious[\s\-_]*activity",
    r"watch[\s\-_]*list(?:ed|ing)?",
    r"black[\s\-_]*list(?:ed|ing)?",
    r"block[\s\-_]*list(?:ed|ing)?",
    r"illicit[\s\-_]*funds?",
    r"terrorist[\s\-_]*financing",
    r"flagged[\s\-_]*(?:wallet|address|tx|transaction|counterparty|entity)",
    r"pep[\s\-_]*check",
]

_PATTERN = re.compile("|".join(BANNED_TERMS), re.IGNORECASE)


class NeutralLanguageViolation(Exception):
    """Raised when text fails the neutral-language check. Callers should
    treat this as a hard stop, not a warning -- see assert_neutral_language."""

    def __init__(self, text: str, matched_terms: list[str]):
        self.text = text
        self.matched_terms = matched_terms
        super().__init__(
            f"Neutral language violation: prohibited terms detected: {', '.join(matched_terms)}. "
            "ChainLedger returns objective metrics only, never compliance or risk judgments."
        )

    def __str__(self) -> str:
        return (
            f"Neutral language violation: prohibited terms detected: {', '.join(self.matched_terms)}. "
            "ChainLedger returns objective metrics only, never compliance or risk judgments."
        )

    def __repr__(self) -> str:
        return f"NeutralLanguageViolation(matched_terms={self.matched_terms!r})"


def find_violations(text: str) -> list[str]:
    """Returns the list of matched banned terms/phrases, empty if clean.
    Deduplicates case-insensitively while preserving matched casing."""
    seen: set[str] = set()
    deduped: list[str] = []
    for m in _PATTERN.finditer(text):
        term = m.group(0)
        norm = term.lower()
        if norm not in seen:
            seen.add(norm)
            deduped.append(term)
    return sorted(deduped, key=lambda s: s.lower())


def assert_neutral_language(text: str) -> str:
    """Raises NeutralLanguageViolation if text contains any banned
    compliance/risk-framing language; returns the text unchanged if
    clean. Call this on every piece of AI-generated or templated text
    before returning it to users or downstream callers."""
    violations = find_violations(text)
    if violations:
        raise NeutralLanguageViolation(text, violations)
    return text
