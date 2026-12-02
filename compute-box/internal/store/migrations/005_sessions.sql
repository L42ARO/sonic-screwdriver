ALTER TABLE jobs ADD COLUMN batch TEXT NOT NULL DEFAULT 'null';
ALTER TABLE jobs ADD COLUMN agent_state TEXT NOT NULL DEFAULT '{}';
ALTER TABLE jobs ADD COLUMN session_id TEXT NOT NULL DEFAULT '';
CREATE TABLE execution_sessions (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    document TEXT NOT NULL,
    pending_job TEXT NOT NULL DEFAULT '',
    sequence INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active'
);
