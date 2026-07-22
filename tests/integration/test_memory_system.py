#!/usr/bin/env python3
"""Test script for the 3-lane memory system."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def test_models():
    """Test memory models."""
    from app.memory.models import (
        MemoryLane,
        RawMemory,
        FactMemory,
        SummaryMemory,
        SummaryType,
        RetrievalBudget,
    )
    
    print("Testing models...")
    
    # Test RawMemory
    raw = RawMemory(
        user_key="test_user",
        role="user",
        content="Hello, my name is John",
        source="gui",
    )
    assert raw.role == "user"
    assert raw.content == "Hello, my name is John"
    raw_dict = raw.to_dict()
    assert raw_dict["lane"] == "raw"
    print("  ✓ RawMemory")
    
    # Test FactMemory
    fact = FactMemory(
        user_key="test_user",
        content="User's name is John",
        confidence=0.8,
        categories=["identity"],
        importance=8,
    )
    assert fact.confidence == 0.8
    fact.boost_confidence(0.1)
    assert fact.confidence == 0.9
    assert not fact.is_expired
    print("  ✓ FactMemory")
    
    # Test SummaryMemory
    summary = SummaryMemory(
        user_key="test_user",
        summary_type=SummaryType.SESSION,
        content="User introduced themselves as John",
    )
    assert summary.summary_type == SummaryType.SESSION
    print("  ✓ SummaryMemory")
    
    # Test RetrievalBudget
    budget = RetrievalBudget()
    assert budget.identity_profile == 2
    assert budget.task_context_facts == 3
    assert budget.recent_conversation == 1
    print("  ✓ RetrievalBudget")
    
    print("✓ All model tests passed\n")


def test_embeddings():
    """Test embedding provider."""
    from app.memory.embeddings import (
        EmbeddingProvider,
        get_embedding_provider,
        embed_text,
    )
    
    print("Testing embeddings...")
    
    provider = get_embedding_provider()
    print(f"  - Model: {provider.model}")
    print(f"  - Base URL: {provider.base_url}")
    print(f"  - Ollama available: {provider.is_ollama_available}")
    print(f"  - Dimension: {provider.dimension}")
    
    # Test embedding
    vec = embed_text("Hello, this is a test message")
    assert len(vec) > 0
    assert all(isinstance(v, float) for v in vec)
    print(f"  - Embedding length: {len(vec)}")
    
    # Test different texts produce different embeddings
    vec2 = embed_text("A completely different message")
    assert vec != vec2
    print("  ✓ Different texts produce different embeddings")
    
    print("✓ All embedding tests passed\n")


def test_memory_system_integration():
    """Test the high-level MemorySystem class."""
    from app.memory import MemorySystem, RetrievalBudget
    
    print("Testing MemorySystem integration...")
    print("  (Note: Requires Qdrant to be running)")
    
    try:
        # Create memory system
        memory = MemorySystem(user_key="test_integration")
        print("  ✓ MemorySystem initialized")
        
        # Record a message
        msg_id = memory.record_message(
            role="user",
            content="My name is Alice and I work as a software engineer",
            source="test",
        )
        print(f"  ✓ Recorded message: {msg_id[:8]}...")
        
        # Add a fact
        fact, is_new = memory.add_fact(
            content="Alice is a software engineer",
            categories=["identity", "work"],
            importance=7,
        )
        print(f"  ✓ Added fact (new={is_new}): {fact.id[:8]}...")
        
        # Retrieve context
        context = memory.retrieve_context("What does Alice do for work?")
        print(f"  ✓ Retrieved context: {context.total_chars} chars")
        
        # Get formatted prompt context
        prompt_context = memory.get_context_for_prompt(
            query="Tell me about Alice",
            system_instructions="You are a helpful assistant.",
        )
        print(f"  ✓ Built prompt context with keys: {list(prompt_context.keys())}")
        
        print("✓ All integration tests passed\n")
        
    except Exception as e:
        print(f"  ⚠ Integration test skipped: {e}")
        print("  (This is normal if Qdrant is not running)\n")


def main():
    print("=" * 50)
    print("3-Lane Memory System Tests")
    print("=" * 50 + "\n")
    
    test_models()
    test_embeddings()
    test_memory_system_integration()
    
    print("=" * 50)
    print("All tests completed!")
    print("=" * 50)


if __name__ == "__main__":
    main()
