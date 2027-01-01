"""Transparent complexity rules: simple work to a cheap model, hard work
to a strong model. Rules are deliberately explainable so every routing
decision can be logged with a human-readable reason.

The thresholds and keyword lists are editable at runtime through
GET/PATCH /settings/routing and persisted in the routing_settings table.
The defaults below reproduce the original built-in rules. The loaded
config is cached in memory and refreshed whenever it is updated through
the API, so routing itself never queries the database per request.
"""
import re
import threading

# Built-in code signals stay fixed; the editable keyword lists below
# cover the word-based signals.
CODE_SIGNALS = [
    (r"```", "code block"),
    (r"\b(def |class |function|SELECT .+ FROM|import )\b", "code content"),
]

DEFAULT_ROUTING_CONFIG = {
    "long_prompt_chars": 600,
    "medium_prompt_chars": 240,
    "multi_question_count": 3,
    "strong_score_threshold": 2,
    "strong_keywords": [
        "prove", "derive", "optimize", "optimise", "architect", "debug",
        "refactor", "algorithm", "complexity", "step by step", "multi-step",
        "trade-off", "trade-offs", "tradeoff", "tradeoffs",
        "compare and contrast", "integral", "derivative", "probability",
        "equation",
    ],
    # No cheap keywords by default: a short prompt with no strong signal
    # already routes cheap. Add words here to pull borderline prompts
    # back to the cheap tier.
    "cheap_keywords": [],
}

_cache_lock = threading.Lock()
_cached_config = None


def clear_routing_cache():
    global _cached_config
    with _cache_lock:
        _cached_config = None


def set_routing_cache(config):
    global _cached_config
    with _cache_lock:
        _cached_config = dict(config)


def get_routing_config(db):
    """Return the persisted routing config, creating defaults if needed.

    Cached after the first load; PATCH /settings/routing refreshes the
    cache, so edits take effect on the next request in this process.
    """
    global _cached_config
    with _cache_lock:
        if _cached_config is not None:
            return dict(_cached_config)
    from .models import RoutingSettings  # avoid a circular import

    row = db.query(RoutingSettings).filter_by(id=1).first()
    if row is None:
        row = RoutingSettings(id=1, **_row_values(DEFAULT_ROUTING_CONFIG))
        db.add(row)
        db.commit()
        db.refresh(row)
    config = _config_from_row(row)
    set_routing_cache(config)
    return dict(config)


def _row_values(config):
    import json

    return {
        "long_prompt_chars": config["long_prompt_chars"],
        "medium_prompt_chars": config["medium_prompt_chars"],
        "multi_question_count": config["multi_question_count"],
        "strong_score_threshold": config["strong_score_threshold"],
        "strong_keywords": json.dumps(config["strong_keywords"]),
        "cheap_keywords": json.dumps(config["cheap_keywords"]),
    }


def _config_from_row(row):
    import json

    def keywords(raw):
        try:
            value = json.loads(raw or "[]")
        except (ValueError, TypeError):
            return []
        return [str(item) for item in value] if isinstance(value, list) else []

    return {
        "long_prompt_chars": row.long_prompt_chars,
        "medium_prompt_chars": row.medium_prompt_chars,
        "multi_question_count": row.multi_question_count,
        "strong_score_threshold": row.strong_score_threshold,
        "strong_keywords": keywords(row.strong_keywords),
        "cheap_keywords": keywords(row.cheap_keywords),
    }


def save_routing_config(db, config):
    """Persist a full routing config and refresh the in-memory cache."""
    from .models import RoutingSettings

    row = db.query(RoutingSettings).filter_by(id=1).first()
    if row is None:
        row = RoutingSettings(id=1)
        db.add(row)
    for field, value in _row_values(config).items():
        setattr(row, field, value)
    db.commit()
    set_routing_cache(config)
    return dict(config)


def _keyword_matches(prompt, keywords):
    lowered = prompt.lower()
    return [keyword for keyword in keywords
            if keyword and keyword.lower() in lowered]


def classify(prompt, config=None):
    """Return (tier, reason) using the given or default routing config."""
    config = {**DEFAULT_ROUTING_CONFIG, **(config or {})}
    reasons = []
    score = 0
    if len(prompt) > config["long_prompt_chars"]:
        score += 2
        reasons.append("long prompt")
    elif len(prompt) > config["medium_prompt_chars"]:
        score += 1
        reasons.append("medium-length prompt")
    if prompt.count("?") >= config["multi_question_count"]:
        score += 1
        reasons.append("multiple questions")
    for keyword in _keyword_matches(prompt, config["strong_keywords"]):
        score += 2
        reasons.append(f"strong keyword '{keyword}'")
    for pattern, label in CODE_SIGNALS:
        if re.search(pattern, prompt, re.IGNORECASE):
            score += 2
            reasons.append(label)
    for keyword in _keyword_matches(prompt, config["cheap_keywords"]):
        score -= 2
        reasons.append(f"cheap keyword '{keyword}'")
    if score >= config["strong_score_threshold"]:
        return "strong", "strong model: " + ", ".join(reasons)
    return "cheap", "cheap model: short, single-step request" + (
        " (" + ", ".join(reasons) + ")" if reasons else "")


def estimate_tokens(text):
    return max(1, (len(text) + 3) // 4)
