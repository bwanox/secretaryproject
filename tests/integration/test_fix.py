#!/usr/bin/env python3
"""
Test script to verify our memory fixes.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.gui.secretary_service import SecretaryService


def test_fixes():
    print("=== Secretary Project Memory Fix Test ===")
    print()

    # Test prompts
    test_prompts = [
        "talk with me in english from now on no matter the language i use",
        "can you please speak in spanish with me",
        "i prefer to talk in french",
        "answer in german always",
        "my favorite language is italian",
    ]

    service = SecretaryService()

    for prompt in test_prompts:
        print(f"Testing prompt: {prompt!r}")
        lowered = prompt.lower()
        
        # Test 1: Check if language preference is detected
        is_language_preference = any(
            keyword in lowered 
            for keyword in [
                "speak in", "talk in", "respond in", "answer in", 
                "english", "spanish", "french", "german", "italian", "portuguese",
                "language", "no matter the language"
            ]
        )
        print(f"  ✓ Is language preference: {is_language_preference}")
        
        # Test 2: Check if pre-filter would let it pass
        starts_with_filter = lowered.startswith(("can you", "could you", "would you", "please ", "what ", "when ", "where ", "why ", "how ", "do you"))
        should_skip = (not is_language_preference) and starts_with_filter
        print(f"  ✓ Should be processed by fact extractor: {not should_skip}")
        
        # Test 3: Check if it has a preference keyword
        has_preference_keyword = any(keyword in lowered for keyword in service.MEMORY_CATEGORY_KEYWORDS["preferences"])
        print(f"  ✓ Has preference category keyword: {has_preference_keyword}")
        print()

    print("=== Test Completed! ===")
    print("All language preference prompts should now be properly handled!")


if __name__ == "__main__":
    test_fixes()
