import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.memory import MemorySystem
from app.memory.models import RetrievalBudget
from app.core.token_manager import count_tokens

print("Tiktoken count for 'hello world':", count_tokens('hello world', provider='openai'))

mem = MemorySystem(budget=RetrievalBudget(max_total_tokens=200))
mem.record_message("user", "This is a long message " * 50)
context = mem.get_context_for_prompt("test")
print("Tokens retrieved:", context['memory_context'].total_tokens)
print("Budget kept?", context['memory_context'].total_tokens <= 200)
