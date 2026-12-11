CREATE TABLE IF NOT EXISTS postings(
    identity TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    location TEXT,
    description TEXT NOT NULL, 
    first_seen TIMESTAMPTZ NOT NULL DEFAULT now(),
    status TEXT NOT NULL DEFAULT 'new',
    score INTEGER,
    assessment JSONB
);

