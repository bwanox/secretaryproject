"""
Centralized configuration for memory system categories, keywords, and related logic.
"""
from typing import Dict, List, Tuple


# Category order - used for consistent ordering
MEMORY_CATEGORY_ORDER: Tuple[str, ...] = (
    "identity",
    "preferences",
    "goals",
    "work",
    "projects",
    "schedule",
    "relationships",
    "location",
    "health",
    "finance",
    "habits",
    "profile",
)

# Category keywords - used for detecting categories in text
CATEGORY_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "identity": ("my name is", "call me", "i am ", "i'm ", "years old", "age "),
    "preferences": (
        "i like", "i love", "i prefer", "favorite", "favourite", 
        "i dislike", "i hate", "speak in", "talk in", "respond in", 
        "answer in", "language", "english", "spanish", "french", 
        "german", "italian", "portuguese", "tone", "verbosity"
    ),
    "goals": ("i want", "my goal", "i plan", "i'm trying", "i am trying", "i need to"),
    "work": ("i work", "my job", "my role", "my company", "client", "startup", "team"),
    "projects": ("project", "repository", "repo", "codebase", "build", "shipping", "feature"),
    "schedule": ("today", "tomorrow", "this week", "deadline", "meeting", "calendar", "schedule"),
    "relationships": (
        "my wife",
        "my husband",
        "my girlfriend",
        "my boyfriend",
        "my friend",
        "my family",
        "my mom",
        "my dad",
    ),
    "location": ("i live", "based in", "i am from", "i'm from", "located in"),
    "health": ("allergy", "medical", "diet", "sleep", "exercise", "medication", "health"),
    "finance": ("budget", "salary", "income", "expenses", "spend", "cost"),
    "habits": ("i usually", "i often", "i always", "i never", "routine", "habit"),
}

# Keywords that indicate a preference-style request we want to remember
PREFERENCE_REQUEST_KEYWORDS: Tuple[str, ...] = (
    "speak in", "talk in", "respond in", "answer in", 
    "language", "english", "spanish", "french", "german", 
    "italian", "portuguese", "prefer", "favorite", 
    "always", "never", "from now on", "no matter"
)

# Prefixes that are usually questions/requests we might want to skip
# but not if they contain preference keywords
FILTERED_REQUEST_PREFIXES: Tuple[str, ...] = (
    "can you", "could you", "would you", "please ", 
    "what ", "when ", "where ", "why ", "how ", "do you"
)


def is_preference_request(text: str) -> bool:
    """
    Check if a text contains a preference-style request that we want to remember.
    """
    if not text:
        return False
    lowered = text.lower()
    return any(keyword in lowered for keyword in PREFERENCE_REQUEST_KEYWORDS)


def should_skip_fact_extraction(text: str) -> bool:
    """
    Determine if we should skip fact extraction for a given text.
    Returns False for preference-style requests (we want to remember those!).
    """
    if not text or len(text.split()) < 4:
        return True
    lowered = text.lower()
    if is_preference_request(lowered):
        return False
    return lowered.startswith(FILTERED_REQUEST_PREFIXES)


def get_categories_for_text(text: str) -> List[str]:
    """
    Get relevant categories for a given text based on keyword matching.
    """
    if not text:
        return []
    categories: List[str] = []
    lowered = text.lower()
    for category in MEMORY_CATEGORY_ORDER:
        keywords = CATEGORY_KEYWORDS.get(category, ())
        if keywords and any(keyword in lowered for keyword in keywords):
            categories.append(category)
    if not categories:
        # Fallback for personal statements without specific category keywords
        import re
        if re.search(r"\b(i|i'm|i am|my|me)\b", lowered):
            categories.append("profile")
    return categories[:4]
