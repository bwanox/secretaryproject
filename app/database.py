import os
from contextlib import contextmanager
from typing import Any, Dict, Iterator, Optional

from sqlalchemy import JSON, Column, DateTime, Index, Integer, String, Text, create_engine, func
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import Session, sessionmaker


Base = declarative_base()


class Log(Base):
    __tablename__ = "logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    level = Column(String(32), nullable=False)
    message = Column(Text, nullable=False)
    extra_metadata = Column("metadata", JSON, nullable=True)


class Task(Base):
    __tablename__ = "tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    title = Column(Text, nullable=False)
    status = Column(String(32), nullable=False)
    description = Column(Text, nullable=True)
    extra_metadata = Column("metadata", JSON, nullable=True)


class AssistantMemory(Base):
    __tablename__ = "assistant_memory"

    id = Column(Integer, primary_key=True, autoincrement=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    user_key = Column(String(128), nullable=False, default="default")
    role = Column(String(16), nullable=False)
    content = Column(Text, nullable=False)
    confidence = Column(JSON, nullable=True, default=0.5)
    importance = Column(Integer, nullable=True, default=0)
    is_outdated = Column(JSON, nullable=True, default=False)
    extra_metadata = Column("metadata", JSON, nullable=True)


class AssistantSetting(Base):
    __tablename__ = "assistant_settings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    user_key = Column(String(128), nullable=False, default="default")
    key = Column(String(128), nullable=False)
    value = Column(Text, nullable=False)
    extra_metadata = Column("metadata", JSON, nullable=True)

class AssistantBelief(Base):
    __tablename__ = "assistant_beliefs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    user_key = Column(String(128), nullable=False, default="default")
    statement = Column(Text, nullable=False)
    confidence = Column(JSON, nullable=False) # Store float confidence (0-1)
    volatility = Column(JSON, nullable=False) # Store float volatility (0-1)
    evidence_ids = Column(JSON, nullable=True) # List of AssistantMemory IDs
    extra_metadata = Column("metadata", JSON, nullable=True)

class TemporalPattern(Base):
    __tablename__ = "temporal_patterns"

    id = Column(Integer, primary_key=True, autoincrement=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    user_key = Column(String(128), nullable=False, default="default")
    pattern_name = Column(String(128), nullable=False) # e.g. "late-night overthinking"
    frequency = Column(Integer, nullable=False, default=1)
    last_seen = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    extra_metadata = Column("metadata", JSON, nullable=True)

class EpisodicEpisode(Base):
    __tablename__ = "episodic_episodes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    user_key = Column(String(128), nullable=False, default="default")
    category = Column(String(64), nullable=True)
    event_type = Column(String(64), nullable=True)
    summary = Column(Text, nullable=True)
    entries = Column(JSON, nullable=True)

Index("idx_assistant_memory_created_at", AssistantMemory.created_at)
Index("idx_assistant_memory_user_key", AssistantMemory.user_key)
Index("idx_assistant_settings_user_key", AssistantSetting.user_key)
Index("uq_assistant_settings_user_key_key", AssistantSetting.user_key, AssistantSetting.key, unique=True)
Index("idx_assistant_beliefs_user_key", AssistantBelief.user_key)
Index("idx_temporal_patterns_user_key", TemporalPattern.user_key)
Index("idx_episodic_created_at", EpisodicEpisode.created_at)
Index("idx_episodic_user_key", EpisodicEpisode.user_key)
Index("idx_episodic_category", EpisodicEpisode.category)
Index("idx_episodic_event_type", EpisodicEpisode.event_type)


def get_database_url() -> str:
    url = os.getenv("DATABASE_URL")
    if url:
        return url
    user = os.getenv("POSTGRES_USER", "ai_user")
    password = os.getenv("POSTGRES_PASSWORD", "ai_password")
    # Default to localhost for host-machine execution; Docker can override via env.
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    db = os.getenv("POSTGRES_DB", "ai_db")
    return f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{db}"


def create_db_engine(echo: bool = False):
    url = get_database_url()
    connect_timeout = int(os.getenv("POSTGRES_CONNECT_TIMEOUT_SECONDS", "5"))
    connect_args = {"connect_timeout": connect_timeout} if "postgres" in url else {}
    return create_engine(url, echo=echo, future=True, connect_args=connect_args)


def create_session_factory(echo: bool = False):
    engine = create_db_engine(echo=echo)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, class_=Session)


def get_sync_session(echo: bool = False) -> Session:
    factory = create_session_factory(echo=echo)
    return factory()


@contextmanager
def session_scope(echo: bool = False) -> Iterator[Session]:
    factory = create_session_factory(echo=echo)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def log_event(level: str, message: str, extra_metadata: Optional[Dict[str, Any]] = None) -> None:
    text = f"[{level.upper()}] {message}"
    print(text)
    try:
        with session_scope() as session:
            log = Log(level=level, message=message, extra_metadata=extra_metadata)
            session.add(log)
    except Exception:
        pass
