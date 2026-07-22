#!/usr/bin/env python3
"""
Debug script to investigate why the language preference wasn't remembered.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.gui.secretary_service import SecretaryService


def main():
    print("=== Secretary Project Memory Debug ===")
    print()

    # Test prompt
    user_prompt = "talk with me in english from now on no matter the language i use"
    print(f"User prompt: {user_prompt!r}")
    print()

    # 1. Test the pre-filter
    service = SecretaryService()
    print("=== Step 1: Testing fact extraction pre-filter ===")
    lowered = user_prompt.lower()
    starts_with_filter = lowered.startswith(("can you", "could you", "would you", "please ", "what ", "when ", "where", "why ", "how ", "do you"))
    print(f"Prompt starts with filtered prefix: {starts_with_filter}")
    print()

    # 2. Check category keywords
    print("=== Step 2: Checking category keywords for language preference ===")
    print("Current MEMORY_CATEGORY_KEYWORDS for 'preferences':")
    print(service.MEMORY_CATEGORY_KEYWORDS["preferences"])
    print()

    # 3. Check if any keyword matches our prompt
    print("=== Step 3: Checking if prompt matches any category keywords ===")
    has_preference_keyword = any(keyword in lowered for keyword in service.MEMORY_CATEGORY_KEYWORDS["preferences"])
    print(f"Prompt has preference keyword: {has_preference_keyword}")
    print()

    print("=== CONCLUSION ===")
    print("Two main issues:")
    print("1. The pre-filter skips requests (but our prompt doesn't start with a filtered prefix, but other similar prompts might!)")
    print("2. There are no language-related keywords in the category keywords, so even if extracted, it might not be categorized!")


if __name__ == "__main__":
    main()
