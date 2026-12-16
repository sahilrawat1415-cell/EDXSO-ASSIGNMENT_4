"""SQLite persistence and CSV/JSON export with post-to-commenter traceability."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from .schemas import (
    DeduplicatedCommenter,
    EcosystemIndicator,
    MatchedPostRef,
    PostRecord,
    RankedInfluencer,
    RunListItem,
    RunResponse,
    StageSummary,
)

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schema.sql"
COMPLIANCE_NOTICE = (
    "Data minimization active: stores only outreach-relevant professional fields, "
    "source post traceability links, and explicit data provenance. "
    "Use only authorized sources; do not bypass LinkedIn auth, CAPTCHA, or rate limits."
)


class Database:
    """Thin SQLite wrapper matching schema.sql."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
        with self._connect() as conn:
            conn.executescript(schema_sql)
            existing_run_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(runs)").fetchall()
            }
            run_migrations = {
                "post_focus": "TEXT NOT NULL DEFAULT 'discussion'",
                "region": "TEXT NOT NULL DEFAULT 'global'",
                "max_age_days": "INTEGER NOT NULL DEFAULT 180",
                "target_persona": "TEXT NOT NULL DEFAULT 'all_ecosystem'",
                "ranking_priority": "TEXT NOT NULL DEFAULT 'balanced'",
                "custom_preference": "TEXT NOT NULL DEFAULT ''",
                "search_window_used": "TEXT NOT NULL DEFAULT ''",
                "stages_json": "TEXT NOT NULL DEFAULT '[]'",
            }
            for col_name, col_def in run_migrations.items():
                if col_name not in existing_run_cols:
                    conn.execute(f"ALTER TABLE runs ADD COLUMN {col_name} {col_def}")

            existing_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(posts)").fetchall()
            }
            migrations = {
                "raw_comment_count": "INTEGER NOT NULL DEFAULT 0",
                "phrase_match": "TEXT NOT NULL DEFAULT 'related'",
                "reactions_count": "INTEGER",
                "comments_count": "INTEGER",
                "followers_count": "INTEGER",
                "applicants_count": "INTEGER",
                "company_name": "TEXT",
                "location": "TEXT",
                "credibility_score": "REAL",
            }
            for col_name, col_type in migrations.items():
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE posts ADD COLUMN {col_name} {col_type}")

    def save_run(
        self,
        *,
        run_id: str,
        phrase: str,
        data_mode: str,
        data_label: str,
        ai_mode: str,
        model_name: str,
        created_at: str,
        posts: list[PostRecord],
        commenters: list[DeduplicatedCommenter],
        ranked: list[RankedInfluencer],
        post_focus: str = "discussion",
        region: str = "global",
        max_age_days: int = 180,
        target_persona: str = "all_ecosystem",
        ranking_priority: str = "balanced",
        custom_preference: str = "",
        search_window_used: str = "",
        stages: list[StageSummary] | None = None,
    ) -> None:
        """Persist a completed 6-stage run inside one atomic transaction."""
        stages_payload = json.dumps([s.model_dump() for s in (stages or [])])
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (
                    id, phrase, data_mode, data_label, ai_mode, model_name,
                    post_focus, region, max_age_days, target_persona, ranking_priority, custom_preference,
                    search_window_used, stages_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    phrase,
                    data_mode,
                    data_label,
                    ai_mode,
                    model_name,
                    post_focus,
                    region,
                    max_age_days,
                    target_persona,
                    ranking_priority,
                    custom_preference,
                    search_window_used,
                    stages_payload,
                    created_at,
                ),
            )

            for post in posts:
                conn.execute(
                    """
                    INSERT INTO posts (
                        id, run_id, post_url, author, published_date, snippet,
                        raw_comment_count, phrase_match,
                        reactions_count, comments_count, followers_count,
                        applicants_count, company_name, location, credibility_score
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        post.id,
                        run_id,
                        post.post_url,
                        post.author,
                        post.published_date,
                        post.snippet,
                        post.raw_comment_count,
                        post.phrase_match,
                        post.reactions_count,
                        post.comments_count,
                        post.followers_count,
                        post.applicants_count,
                        post.company_name,
                        post.location,
                        post.credibility_score,
                    ),
                )

            ranked_by_id = {r.commenter_id: r for r in ranked}
            for commenter in commenters:
                analysis = ranked_by_id.get(commenter.id)
                role = analysis.current_role if analysis else commenter.current_role
                org = analysis.organization if analysis else commenter.organization
                loc = analysis.location if analysis else commenter.location

                conn.execute(
                    """
                    INSERT INTO commenters (
                        id, normalized_profile_url, profile_url, name,
                        current_role, organization, location, headline_or_bio, data_origin
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(normalized_profile_url) DO UPDATE SET
                        name = excluded.name,
                        current_role = COALESCE(excluded.current_role, commenters.current_role),
                        organization = COALESCE(excluded.organization, commenters.organization),
                        location = COALESCE(excluded.location, commenters.location),
                        headline_or_bio = COALESCE(excluded.headline_or_bio, commenters.headline_or_bio),
                        data_origin = excluded.data_origin
                    """,
                    (
                        commenter.id,
                        commenter.normalized_profile_url,
                        commenter.profile_url,
                        commenter.name,
                        role,
                        org,
                        loc,
                        commenter.headline_or_bio,
                        commenter.data_origin,
                    ),
                )

                # Resolve canonical commenter_id if profile existed from an earlier run.
                row = conn.execute(
                    "SELECT id FROM commenters WHERE normalized_profile_url = ?",
                    (commenter.normalized_profile_url,),
                ).fetchone()
                canonical_id = row["id"] if row else commenter.id

                for ref in commenter.matched_posts:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO post_commenters (post_id, commenter_id, comment_text, comment_date)
                        VALUES (?, ?, ?, ?)
                        """,
                        (ref.post_id, canonical_id, ref.comment_text, ref.comment_date),
                    )

                if analysis:
                    indicators_json = json.dumps([ind.value for ind in analysis.ecosystem_indicators])
                    conn.execute(
                        """
                        INSERT INTO analyses (
                            run_id, commenter_id, ecosystem_indicators_json,
                            school_ecosystem_fit, authority_and_reach, engagement_intent,
                            multi_post_bonus, relevance_score, rank, confidence, match_explanation
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            canonical_id,
                            indicators_json,
                            analysis.school_ecosystem_fit,
                            analysis.authority_and_reach,
                            analysis.engagement_intent,
                            analysis.multi_post_bonus,
                            analysis.relevance_score,
                            analysis.rank,
                            analysis.confidence,
                            analysis.match_explanation,
                        ),
                    )

    def get_run(self, run_id: str) -> RunResponse | None:
        """Rehydrate a full RunResponse with posts and traceable ranked commenters."""
        with self._connect() as conn:
            run_row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if not run_row:
                return None

            post_rows = conn.execute(
                """
                SELECT p.*, COUNT(pc.commenter_id) AS commenter_count
                FROM posts p
                LEFT JOIN post_commenters pc ON pc.post_id = p.id
                WHERE p.run_id = ?
                GROUP BY p.id
                ORDER BY p.rowid ASC
                """,
                (run_id,),
            ).fetchall()

            posts = [
                PostRecord(
                    id=r["id"],
                    post_url=r["post_url"],
                    author=r["author"],
                    published_date=r["published_date"],
                    snippet=r["snippet"],
                    commenter_count=r["commenter_count"],
                    raw_comment_count=r["raw_comment_count"] or r["commenter_count"],
                    phrase_match=r["phrase_match"] or "related",
                    reactions_count=r["reactions_count"],
                    comments_count=r["comments_count"],
                    followers_count=r["followers_count"],
                    applicants_count=r["applicants_count"],
                    company_name=r["company_name"],
                    location=r["location"],
                    credibility_score=r["credibility_score"],
                )
                for r in post_rows
            ]

            analysis_rows = conn.execute(
                """
                SELECT a.*, c.profile_url, c.name, c.current_role, c.organization, c.location, c.data_origin
                FROM analyses a
                JOIN commenters c ON c.id = a.commenter_id
                WHERE a.run_id = ?
                ORDER BY a.rank ASC
                """,
                (run_id,),
            ).fetchall()

            ranked: list[RankedInfluencer] = []
            for r in analysis_rows:
                ref_rows = conn.execute(
                    """
                    SELECT p.id AS post_id, p.post_url, p.author, pc.comment_text, pc.comment_date
                    FROM post_commenters pc
                    JOIN posts p ON p.id = pc.post_id
                    WHERE p.run_id = ? AND pc.commenter_id = ?
                    ORDER BY p.rowid ASC
                    """,
                    (run_id, r["commenter_id"]),
                ).fetchall()

                commented_posts = [
                    MatchedPostRef(
                        post_id=ref["post_id"],
                        post_url=ref["post_url"],
                        author=ref["author"],
                        comment_text=ref["comment_text"],
                        comment_date=ref["comment_date"],
                    )
                    for ref in ref_rows
                ]

                indicators = list(
                    dict.fromkeys(EcosystemIndicator(item) for item in json.loads(r["ecosystem_indicators_json"]))
                )
                ranked.append(
                    RankedInfluencer(
                        rank=r["rank"],
                        commenter_id=r["commenter_id"],
                        name=r["name"],
                        profile_url=r["profile_url"],
                        current_role=r["current_role"],
                        organization=r["organization"],
                        location=r["location"],
                        ecosystem_indicators=indicators,
                        school_ecosystem_fit=r["school_ecosystem_fit"],
                        authority_and_reach=r["authority_and_reach"],
                        engagement_intent=r["engagement_intent"],
                        multi_post_bonus=r["multi_post_bonus"],
                        relevance_score=r["relevance_score"],
                        confidence=r["confidence"],
                        match_explanation=r["match_explanation"],
                        commented_posts=commented_posts,
                        data_origin=r["data_origin"],
                    )
                )

            raw_stages = json.loads(run_row["stages_json"] or "[]")
            if raw_stages:
                stages = [StageSummary(**item) for item in raw_stages]
            else:
                stages = [
                    StageSummary(stage_number=1, name="Phrase Input", status="completed", detail=f'Phrase: "{run_row["phrase"]}"'),
                    StageSummary(stage_number=2, name="Post Discovery", status="completed" if posts else "warning", detail=f"{len(posts)} posts loaded ({run_row['data_label']})"),
                    StageSummary(stage_number=3, name="Commenter Extraction", status="completed" if ranked else "warning", detail=f"{len(ranked)} unique commenters deduplicated" if ranked else "No commenters extracted"),
                    StageSummary(stage_number=4, name="AI Analysis", status="completed" if ranked else "skipped", detail=f"Analyzed with {run_row['model_name']}" if ranked else "No commenters to analyze"),
                    StageSummary(stage_number=5, name="Ranking", status="completed" if ranked else "skipped", detail="Ranked by contextual fit, authority, engagement, and multi-post bonus"),
                    StageSummary(stage_number=6, name="Results", status="completed", detail="Persisted and ready for CSV/JSON export"),
                ]

            return RunResponse(
                run_id=run_row["id"],
                phrase=run_row["phrase"],
                data_mode=run_row["data_mode"],
                data_label=run_row["data_label"],
                ai_mode=run_row["ai_mode"],
                model_name=run_row["model_name"],
                post_focus=run_row["post_focus"],
                region=run_row["region"],
                max_age_days=run_row["max_age_days"],
                target_persona=run_row["target_persona"],
                ranking_priority=run_row["ranking_priority"],
                custom_preference=run_row["custom_preference"],
                search_window_used=run_row["search_window_used"] or "",
                created_at=run_row["created_at"],
                stages=stages,
                posts=posts,
                ranked_influencers=ranked,
                compliance_notice=COMPLIANCE_NOTICE,
            )

    def list_runs(self, limit: int = 20) -> list[RunListItem]:
        """List recent discovery runs."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT r.*,
                    (SELECT COUNT(*) FROM posts p WHERE p.run_id = r.id) AS post_count,
                    (SELECT COUNT(*) FROM analyses a WHERE a.run_id = r.id) AS influencer_count
                FROM runs r
                ORDER BY r.created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [
                RunListItem(
                    run_id=r["id"],
                    phrase=r["phrase"],
                    data_mode=r["data_mode"],
                    data_label=r["data_label"],
                    ai_mode=r["ai_mode"],
                    post_focus=r["post_focus"],
                    region=r["region"],
                    max_age_days=r["max_age_days"],
                    target_persona=r["target_persona"],
                    ranking_priority=r["ranking_priority"],
                    custom_preference=r["custom_preference"],
                    search_window_used=r["search_window_used"] or "",
                    created_at=r["created_at"],
                    post_count=r["post_count"],
                    influencer_count=r["influencer_count"],
                )
                for r in rows
            ]

    def delete_run(self, run_id: str) -> bool:
        """Delete a run and remove orphaned commenters not referenced by any remaining run."""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM runs WHERE id = ?", (run_id,))
            conn.execute(
                """
                DELETE FROM commenters
                WHERE id NOT IN (SELECT DISTINCT commenter_id FROM post_commenters)
                """
            )
            return cur.rowcount > 0

    def purge_expired_runs(self, retention_days: int) -> int:
        """Delete runs older than retention_days to honor data retention policy."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM runs WHERE created_at < ?", (cutoff,))
            conn.execute(
                """
                DELETE FROM commenters
                WHERE id NOT IN (SELECT DISTINCT commenter_id FROM post_commenters)
                """
            )
            return cur.rowcount


def _csv_safe(value: object) -> object:
    """Neutralize spreadsheet formula prefixes to prevent CSV formula injection."""
    if isinstance(value, str) and value and value.lstrip()[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{value}"
    return value


def export_run_csv(run: RunResponse) -> str:
    """Serialize ranked commenters + post-to-commenter traceability to CSV."""
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "rank",
            "name",
            "profile_url",
            "current_role",
            "organization",
            "location",
            "school_ecosystem_indicators",
            "relevance_score",
            "school_ecosystem_fit",
            "authority_and_reach",
            "engagement_intent",
            "multi_post_bonus",
            "confidence",
            "match_explanation",
            "commented_post_count",
            "commented_post_urls",
            "comment_snippets",
            "data_origin",
            "search_phrase",
            "ai_mode",
            "model_name",
        ]
    )
    for item in run.ranked_influencers:
        row = [
            item.rank,
            item.name,
            item.profile_url,
            item.current_role or "not available",
            item.organization or "not available",
            item.location or "not available",
            "; ".join(ind.value for ind in item.ecosystem_indicators),
            item.relevance_score,
            item.school_ecosystem_fit,
            item.authority_and_reach,
            item.engagement_intent,
            item.multi_post_bonus,
            item.confidence,
            item.match_explanation,
            len(item.commented_posts),
            "; ".join(p.post_url for p in item.commented_posts),
            " | ".join(f"[{p.author}] {p.comment_text}" for p in item.commented_posts),
            item.data_origin,
            run.phrase,
            run.ai_mode,
            run.model_name,
        ]
        writer.writerow([_csv_safe(col) for col in row])
    return output.getvalue()


def export_run_json(run: RunResponse) -> str:
    """Serialize the full RunResponse including 5 posts and traceable ranked commenters."""
    return run.model_dump_json(indent=2)
