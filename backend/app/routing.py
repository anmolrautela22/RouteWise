"""Transparent complexity rules: simple work to a cheap model, hard work
to a strong model. Rules are deliberately explainable so every routing
decision can be logged with a human-readable reason.
"""
import re

HARD_SIGNALS = [
    (r"\b(prove|derive|optimi[sz]e|architect|debug|refactor|algorithm|complexity)\b", "reasoning keyword"),
    (r"\b(step by step|multi-step|trade-?offs?|compare and contrast)\b", "multi-step request"),
    (r"```", "code block"),
    (r"\b(def |class |function|SELECT .+ FROM|import )\b", "code content"),
    (r"\b(integral|derivative|probability|equation)\b", "maths content"),
]


def classify(prompt):
    """Return (tier, reason)."""
    reasons = []
    score = 0
    if len(prompt) > 600:
        score += 2
        reasons.append("long prompt")
    elif len(prompt) > 240:
        score += 1
        reasons.append("medium-length prompt")
    if prompt.count("?") >= 3:
        score += 1
        reasons.append("multiple questions")
    for pattern, label in HARD_SIGNALS:
        if re.search(pattern, prompt, re.IGNORECASE):
            score += 2
            reasons.append(label)
    if score >= 2:
        return "strong", "strong model: " + ", ".join(reasons)
    return "cheap", "cheap model: short, single-step request" + (
        " (" + ", ".join(reasons) + ")" if reasons else "")


def estimate_tokens(text):
    return max(1, (len(text) + 3) // 4)
