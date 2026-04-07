"""System health checks for the secretary stack.

Historical filename is kept for backward compatibility.
"""

import sys

from sqlalchemy import text

from app.database import create_db_engine
from app.llm_client import AssistantLLM


def check_llm() -> bool:
    client = AssistantLLM()
    chunks = []
    for chunk in client.generate_response("ping", "You are a health check probe. Reply briefly."):
        chunks.append(chunk)
        if len("".join(chunks)) > 0:
            break
    return bool(chunks)


def check_database() -> bool:
    engine = create_db_engine()
    with engine.connect() as connection:
        result = connection.execute(text("SELECT 1"))
        value = result.scalar()
    return value == 1


def check_vector_store() -> bool:
    try:
        import importlib
        vector_store = importlib.import_module("app.vector_store")
        client = vector_store.get_qdrant_client()
        vector_store.ensure_user_memory_collection(client=client)
        collections = client.get_collections().collections
        return any(c.name == "User_Memory" for c in collections)
    except Exception:
        return False


def main() -> int:
    llm_ok = check_llm()
    db_ok = check_database()
    vs_ok = check_vector_store()

    if llm_ok:
        print("LLM: OK")
    else:
        print("LLM: FAILED")

    if db_ok:
        print("PostgreSQL: OK")
    else:
        print("PostgreSQL: FAILED")

    if vs_ok:
        print("Vector store (Qdrant): OK")
    else:
        print("Vector store (Qdrant): FAILED")

    all_ok = llm_ok and db_ok and vs_ok
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
