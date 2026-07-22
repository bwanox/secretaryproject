#!/usr/bin/env python3
"""Simple check for memory components."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

OUTPUT = "/tmp/memory_quick_test.txt"

def log(msg):
    print(msg)
    with open(OUTPUT, "a") as f:
        f.write(msg + "\n")

with open(OUTPUT, "w") as f:
    f.write("")

log("Testing memory components...")

# Test models
try:
    from app.memory.models import RawMemory, FactMemory, SummaryMemory, SummaryType
    raw = RawMemory(user_key='test', role='user', content='Hello')
    fact = FactMemory(user_key='test', content='Test fact', confidence=0.8)
    summary = SummaryMemory(user_key='test', summary_type=SummaryType.SESSION, content='Test')
    log(f"✓ Models: RawMemory={raw.lane.value}, FactMemory conf={fact.confidence}, SummaryType={summary.summary_type.value}")
except Exception as e:
    log(f"✗ Models: {e}")

# Test embeddings  
try:
    from app.memory.embeddings import get_embedding_provider, embed_text
    provider = get_embedding_provider()
    vec = embed_text('Test message')
    log(f"✓ Embeddings: provider={provider.model}, dim={len(vec)}")
except Exception as e:
    log(f"✗ Embeddings: {e}")

# Test retrieval
try:
    from app.memory.retrieval import BudgetedRetriever, ContextBuilder
    log("✓ Retrieval: BudgetedRetriever and ContextBuilder imported")
except Exception as e:
    log(f"✗ Retrieval: {e}")

# Test high-level interface
try:
    from app.memory import MemorySystem
    log("✓ MemorySystem: interface available")
except Exception as e:
    log(f"✗ MemorySystem: {e}")

log("Done!")
