CREATE TABLE IF NOT EXISTS logs (
    id SERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    level VARCHAR(32) NOT NULL,
    message TEXT NOT NULL,
    metadata JSONB
);

CREATE INDEX IF NOT EXISTS idx_logs_created_at ON logs (created_at);
CREATE INDEX IF NOT EXISTS idx_logs_level ON logs (level);

CREATE TABLE IF NOT EXISTS tasks (
    id SERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    title TEXT NOT NULL,
    status VARCHAR(32) NOT NULL,
    description TEXT,
    metadata JSONB
);

CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks (status);
CREATE INDEX IF NOT EXISTS idx_tasks_created_at ON tasks (created_at);

CREATE TABLE IF NOT EXISTS assistant_memory (
    id SERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    user_key VARCHAR(128) NOT NULL DEFAULT 'default',
    role VARCHAR(16) NOT NULL,
    content TEXT NOT NULL,
    confidence JSONB DEFAULT '0.5'::jsonb,
    importance INTEGER DEFAULT 0,
    is_outdated JSONB DEFAULT 'false'::jsonb,
    metadata JSONB
);

CREATE INDEX IF NOT EXISTS idx_assistant_memory_created_at ON assistant_memory (created_at);
CREATE INDEX IF NOT EXISTS idx_assistant_memory_user_key ON assistant_memory (user_key);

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

CREATE TABLE IF NOT EXISTS user_profile (
    id SERIAL PRIMARY KEY,
    username VARCHAR(64) UNIQUE NOT NULL,
    openness DOUBLE PRECISION NOT NULL DEFAULT 0.5 CHECK (openness >= 0.0 AND openness <= 1.0),
    conscientiousness DOUBLE PRECISION NOT NULL DEFAULT 0.5 CHECK (conscientiousness >= 0.0 AND conscientiousness <= 1.0),
    extraversion DOUBLE PRECISION NOT NULL DEFAULT 0.5 CHECK (extraversion >= 0.0 AND extraversion <= 1.0),
    agreeableness DOUBLE PRECISION NOT NULL DEFAULT 0.5 CHECK (agreeableness >= 0.0 AND agreeableness <= 1.0),
    neuroticism DOUBLE PRECISION NOT NULL DEFAULT 0.5 CHECK (neuroticism >= 0.0 AND neuroticism <= 1.0),
    verbosity DOUBLE PRECISION NOT NULL DEFAULT 0.5 CHECK (verbosity >= 0.0 AND verbosity <= 1.0),
    tone DOUBLE PRECISION NOT NULL DEFAULT 0.5 CHECK (tone >= 0.0 AND tone <= 1.0),
    risk_tolerance DOUBLE PRECISION NOT NULL DEFAULT 0.5 CHECK (risk_tolerance >= 0.0 AND risk_tolerance <= 1.0)
);
