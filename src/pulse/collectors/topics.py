"""Shared keyword filter for the background collectors (news, Polymarket):
gold / Fed / dollar / inflation / geopolitics / oil-OPEC / US tech (the
last two for WTI and Nasdaq-100). Deliberately simple word-boundary
matching -- good enough for a background collector that never influences a
signal, not a claim of NLP sophistication.
"""

import re

TOPIC_KEYWORDS: dict[str, list[str]] = {
    "gold": ["gold", "xau", "bullion"],
    "fed": [
        "federal reserve",
        "fomc",
        "powell",
        "rate hike",
        "rate cut",
        "interest rate",
        "fed",
    ],
    "dollar": ["dollar", "usd", "dxy", "greenback"],
    "inflation": ["inflation", "cpi", "pce", "consumer price"],
    "geopolitics": [
        "war",
        "sanctions",
        "conflict",
        "ceasefire",
        "invasion",
        "geopolitical",
        "military strike",
    ],
    "oil": ["oil", "opec", "crude", "wti", "brent", "barrel"],
    "us_tech": [
        "nasdaq",
        "big tech",
        "apple",
        "microsoft",
        "nvidia",
        "amazon",
        "alphabet",
        "google",
        "meta",
        "tech stocks",
        "tech selloff",
    ],
}

# Word-boundary matching (not a plain substring check) so short keywords
# like "fed" or "war" don't fire on "confederate" or "warranty".
_TOPIC_PATTERNS: dict[str, re.Pattern[str]] = {
    topic: re.compile("|".join(rf"\b{re.escape(w)}\b" for w in words), re.IGNORECASE)
    for topic, words in TOPIC_KEYWORDS.items()
}


def matched_topics(text: str) -> list[str]:
    return [topic for topic, pattern in _TOPIC_PATTERNS.items() if pattern.search(text)]
