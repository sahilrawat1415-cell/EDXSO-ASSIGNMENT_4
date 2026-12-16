-- EDXSO LinkedIn School Influencer Discovery Tool
-- Minimal, outreach-scoped relational schema with post-to-commenter traceability.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    phrase TEXT NOT NULL,
    data_mode TEXT NOT NULL, -- 'tavily_supplied' | 'supplied_only' | 'labeled_test_dataset'
    data_label TEXT NOT NULL,
    ai_mode TEXT NOT NULL,   -- 'groq_qwen' | 'deterministic_test'
    model_name TEXT NOT NULL,
    post_focus TEXT NOT NULL DEFAULT 'discussion',
    region TEXT NOT NULL DEFAULT 'global',
    max_age_days INTEGER NOT NULL DEFAULT 180,
    target_persona TEXT NOT NULL DEFAULT 'all_ecosystem',
    ranking_priority TEXT NOT NULL DEFAULT 'balanced',
    custom_preference TEXT NOT NULL DEFAULT '',
    search_window_used TEXT NOT NULL DEFAULT '',
    stages_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS posts (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    post_url TEXT NOT NULL,
    author TEXT NOT NULL,
    published_date TEXT,
    snippet TEXT NOT NULL,
    raw_comment_count INTEGER NOT NULL DEFAULT 0,
    phrase_match TEXT NOT NULL DEFAULT 'related',
    reactions_count INTEGER,
    comments_count INTEGER,
    followers_count INTEGER,
    applicants_count INTEGER,
    company_name TEXT,
    location TEXT,
    credibility_score REAL
);

-- Stores only professional fields required for school-ecosystem outreach.
CREATE TABLE IF NOT EXISTS commenters (
    id TEXT PRIMARY KEY,
    normalized_profile_url TEXT NOT NULL UNIQUE,
    profile_url TEXT NOT NULL,
    name TEXT NOT NULL,
    current_role TEXT,
    organization TEXT,
    location TEXT,
    headline_or_bio TEXT,
    data_origin TEXT NOT NULL
);

-- Preserves exact many-to-many traceability between posts and deduplicated commenters.
CREATE TABLE IF NOT EXISTS post_commenters (
    post_id TEXT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    commenter_id TEXT NOT NULL REFERENCES commenters(id) ON DELETE CASCADE,
    comment_text TEXT NOT NULL,
    comment_date TEXT,
    PRIMARY KEY (post_id, commenter_id)
);

CREATE TABLE IF NOT EXISTS analyses (
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    commenter_id TEXT NOT NULL REFERENCES commenters(id) ON DELETE CASCADE,
    ecosystem_indicators_json TEXT NOT NULL,
    school_ecosystem_fit INTEGER NOT NULL,
    authority_and_reach INTEGER NOT NULL,
    engagement_intent INTEGER NOT NULL,
    multi_post_bonus INTEGER NOT NULL,
    relevance_score REAL NOT NULL,
    rank INTEGER NOT NULL,
    confidence TEXT NOT NULL,
    match_explanation TEXT NOT NULL,
    PRIMARY KEY (run_id, commenter_id)
);

CREATE INDEX IF NOT EXISTS idx_posts_run_id ON posts(run_id);
CREATE INDEX IF NOT EXISTS idx_analyses_run_rank ON analyses(run_id, rank);
