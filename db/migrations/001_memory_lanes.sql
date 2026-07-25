-- Adds the confidence/importance/is_outdated lanes to assistant_memory that
-- app/database.py's AssistantMemory model expects, and creates the
-- assistant_settings/assistant_beliefs/temporal_patterns/episodic_episodes
-- tables that other models in app/database.py define but were never
-- reflected into db/init.sql. All statements are idempotent.

ALTER TABLE assistant_memory
    ADD COLUMN IF NOT EXISTS confidence JSONB DEFAULT '0.5'::jsonb,
    ADD COLUMN IF NOT EXISTS importance INTEGER DEFAULT 0,
    ADD COLUMN IF NOT EXISTS is_outdated JSONB DEFAULT 'false'::jsonb;

CREATE TABLE IF NOT EXISTS assistant_settings (
    id SERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    user_key VARCHAR(128) NOT NULL DEFAULT 'default',
    key VARCHAR(128) NOT NULL,
    value TEXT NOT NULL,
    metadata JSONB
);

CREATE INDEX IF NOT EXISTS idx_assistant_settings_user_key ON assistant_settings (user_key);
CREATE UNIQUE INDEX IF NOT EXISTS uq_assistant_settings_user_key_key ON assistant_settings (user_key, key);

CREATE TABLE IF NOT EXISTS assistant_beliefs (
    id SERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    user_key VARCHAR(128) NOT NULL DEFAULT 'default',
    statement TEXT NOT NULL,
    confidence JSONB NOT NULL,
    volatility JSONB NOT NULL,
    evidence_ids JSONB,
    metadata JSONB
);

CREATE INDEX IF NOT EXISTS idx_assistant_beliefs_user_key ON assistant_beliefs (user_key);

CREATE TABLE IF NOT EXISTS temporal_patterns (
    id SERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    user_key VARCHAR(128) NOT NULL DEFAULT 'default',
    pattern_name VARCHAR(128) NOT NULL,
    frequency INTEGER NOT NULL DEFAULT 1,
    last_seen TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    metadata JSONB
);

CREATE INDEX IF NOT EXISTS idx_temporal_patterns_user_key ON temporal_patterns (user_key);

CREATE TABLE IF NOT EXISTS episodic_episodes (
    id SERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    user_key VARCHAR(128) NOT NULL DEFAULT 'default',
    category VARCHAR(64),
    event_type VARCHAR(64),
    summary TEXT,
    entries JSONB
);

CREATE INDEX IF NOT EXISTS idx_episodic_created_at ON episodic_episodes (created_at);
CREATE INDEX IF NOT EXISTS idx_episodic_user_key ON episodic_episodes (user_key);
CREATE INDEX IF NOT EXISTS idx_episodic_category ON episodic_episodes (category);
CREATE INDEX IF NOT EXISTS idx_episodic_event_type ON episodic_episodes (event_type);
