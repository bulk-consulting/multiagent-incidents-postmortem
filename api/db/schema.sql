-- Tables of the incidents of the chat. Create them with:  python -m api.db.init_db
-- (The tables of the RAG are in datasets/db/schema.sql; they are not touched here.)

-- One row per incident (one conversation of the chat)
CREATE TABLE IF NOT EXISTS incidents (
    incident_id      TEXT PRIMARY KEY,              -- INC-1a2b3c4d
    title            TEXT NOT NULL,                 -- shown in the list; the user can rename it
    status           TEXT NOT NULL,                 -- kind of the last answer: questions, diagnosis, inconclusive...
    affected_service TEXT,                          -- found by the Triage agent; empty when it could not tell
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per bubble of the chat
CREATE TABLE IF NOT EXISTS messages (
    message_id  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,   -- also gives the order of the conversation
    incident_id TEXT NOT NULL REFERENCES incidents (incident_id) ON DELETE CASCADE,
    role        TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content     TEXT NOT NULL,
    report      JSONB,                              -- only the answers of the system
    seconds     DOUBLE PRECISION,                   -- only the answers of the system
    agent_log   JSONB                               -- only the answers: what each agent did and what failed
);

-- For a database created before agent_log existed (CREATE TABLE IF NOT EXISTS does not add new columns).
ALTER TABLE messages ADD COLUMN IF NOT EXISTS agent_log JSONB;

CREATE INDEX IF NOT EXISTS messages_by_incident ON messages (incident_id);
