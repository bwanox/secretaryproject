#!/usr/bin/env python3
"""
Test script for the memory category/preference-detection config used by
the live (Postgres-backed) memory system.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.memory_config import (
    is_preference_request,
    should_skip_fact_extraction,
    get_categories_for_text,
    CATEGORY_KEYWORDS,
)


def test_preference_detection():
    print("=== Testing Preference Detection ===")
    test_cases = [
        ("talk with me in english from now on", True),
        ("can you please speak in spanish", True),
        ("i prefer to talk in french", True),
        ("what's the weather like today", False),
        ("open the browser", False),
        ("my favorite color is blue", True),
        ("i never drink coffee", True),
    ]
    
    all_passed = True
    for prompt, expected in test_cases:
        result = is_preference_request(prompt)
        passed = result == expected
        all_passed &= passed
        status = "✓" if passed else "✗"
        print(f"{status} '{prompt}' -> is_preference_request: {result} (expected {expected})")
    return all_passed


def test_should_skip():
    print("\n=== Testing Fact Extraction Skip Logic ===")
    test_cases = [
        ("talk with me in english from now on", False),  # preference, don't skip
        ("can you please speak in spanish", False),      # preference, don't skip
        ("what's the weather today", True),               # not preference, skip
        ("hello how are you", True),                      # too short
        ("hi", True),                                     # too short
        ("i prefer dark mode", False),                    # preference
    ]
    
    all_passed = True
    for prompt, expected in test_cases:
        result = should_skip_fact_extraction(prompt)
        passed = result == expected
        all_passed &= passed
        status = "✓" if passed else "✗"
        print(f"{status} '{prompt}' -> should_skip: {result} (expected {expected})")
    return all_passed


def test_category_extraction():
    print("\n=== Testing Category Extraction ===")
    test_cases = [
        ("talk with me in english from now on", ["preferences"]),
        ("my name is John", ["identity"]),
        ("i prefer dark mode", ["preferences"]),
        ("i work at a startup", ["work"]),
        ("my favorite color is blue and i live in new york", ["preferences", "location"]),
    ]
    
    all_passed = True
    for prompt, expected in test_cases:
        result = get_categories_for_text(prompt)
        passed = set(result) == set(expected)
        all_passed &= passed
        status = "✓" if passed else "✗"
        print(f"{status} '{prompt}' -> categories: {result} (expected {expected})")
    return all_passed


if __name__ == "__main__":
    passed1 = test_preference_detection()
    passed2 = test_should_skip()
    passed3 = test_category_extraction()
    
    overall_passed = passed1 and passed2 and passed3
    print("\n" + "="*40)
    if overall_passed:
        print("✅ ALL TESTS PASSED!")
    else:
        print("❌ SOME TESTS FAILED!")
    print("="*40)
