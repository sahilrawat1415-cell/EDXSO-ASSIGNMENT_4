"""6-stage pipeline orchestrator and cross-post commenter deduplication."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from .ai import analyze_and_rank
from .db import COMPLIANCE_NOTICE, Database
from .ingestion import load_ingestion_data, normalize_linkedin_url
from .schemas import (
    DeduplicatedCommenter,
    MatchedPostRef,
    PostRecord,
    RawCommenterProfile,
    RunRequest,
    RunResponse,
    StageSummary,
)


def deduplicate_commenters(
    posts: list[PostRecord],
    raw_comments: list[RawCommenterProfile],
) -> list[DeduplicatedCommenter]:
    """
    Collapse repeated commenters across posts using canonical LinkedIn profile URLs
    while preserving every matched post reference.
    """
    post_by_norm_url = {normalize_linkedin_url(p.post_url): p for p in posts}
    grouped: dict[str, DeduplicatedCommenter] = {}
    seen_pairs: set[tuple[str, str]] = set()

    for raw in raw_comments:
        norm_profile = normalize_linkedin_url(raw.profile_url)
        norm_post = normalize_linkedin_url(raw.post_url)
        post = post_by_norm_url.get(norm_post)
        if not norm_profile or not post:
            continue

        pair_key = (norm_profile, post.id)
        if pair_key in seen_pairs:
            continue
        seen_pairs.add(pair_key)

        ref = MatchedPostRef(
            post_id=post.id,
            post_url=post.post_url,
            author=post.author,
            comment_text=raw.comment_text,
            comment_date=raw.comment_date,
        )

        if norm_profile not in grouped:
            grouped[norm_profile] = DeduplicatedCommenter(
                id=f"c_{uuid.uuid4().hex[:12]}",
                normalized_profile_url=norm_profile,
                profile_url=norm_profile,
                name=raw.commenter_name.strip(),
                current_role=raw.current_role,
                organization=raw.organization,
                location=raw.location,
                headline_or_bio=raw.headline_or_bio,
                data_origin=raw.data_origin,
                matched_posts=[ref],
            )
        else:
            existing = grouped[norm_profile]
            existing.matched_posts.append(ref)
            existing.current_role = existing.current_role or raw.current_role
            existing.organization = existing.organization or raw.organization
            existing.location = existing.location or raw.location
            existing.headline_or_bio = existing.headline_or_bio or raw.headline_or_bio

    return list(grouped.values())


def execute_pipeline(request: RunRequest, db: Database) -> RunResponse:
    """Execute stages 1 through 6 synchronously and persist results to SQLite."""
    run_id = f"run_{uuid.uuid4().hex[:10]}"
    created_at = datetime.now(timezone.utc).isoformat()

    raw_posts, raw_comments, data_label, stage3_warning, search_window_used = load_ingestion_data(
        phrase=request.phrase.strip(),
        data_mode=request.data_mode,
        max_posts=request.max_posts,
        max_age_days=request.max_age_days,
        post_focus=request.post_focus,
        region=request.region,
        target_persona=request.target_persona,
        ranking_priority=request.ranking_priority,
        custom_preference=request.custom_preference,
        supplied_posts=request.supplied_posts,
        supplied_comments=request.supplied_comments,
    )

    raw_by_post_url: dict[str, int] = {}
    for rc in raw_comments:
        key = normalize_linkedin_url(rc.post_url)
        raw_by_post_url[key] = raw_by_post_url.get(key, 0) + 1

    posts = [
        PostRecord(
            id=f"p_{uuid.uuid4().hex[:10]}",
            post_url=p.post_url,
            author=p.author,
            published_date=p.published_date,
            snippet=p.snippet,
            commenter_count=0,
            raw_comment_count=max(p.raw_comment_count, raw_by_post_url.get(normalize_linkedin_url(p.post_url), 0)),
            phrase_match=p.phrase_match,
            reactions_count=p.reactions_count,
            comments_count=p.comments_count,
            followers_count=p.followers_count,
            applicants_count=p.applicants_count,
            company_name=p.company_name,
            location=p.location,
            credibility_score=p.credibility_score,
        )
        for p in raw_posts
    ]

    commenters = deduplicate_commenters(posts, raw_comments)

    # Update per-post unique commenter counts for Stage 2 summary visibility.
    counts_by_post: dict[str, int] = {}
    for c in commenters:
        for ref in c.matched_posts:
            counts_by_post[ref.post_id] = counts_by_post.get(ref.post_id, 0) + 1
    for post in posts:
        post.commenter_count = counts_by_post.get(post.id, 0)

    ranked, used_model = analyze_and_rank(
        phrase=request.phrase.strip(),
        commenters=commenters,
        ai_mode=request.ai_mode,
        target_persona=request.target_persona,
        ranking_priority=request.ranking_priority,
        custom_preference=request.custom_preference,
        region=request.region,
        post_focus=request.post_focus,
    )

    stages = [
        StageSummary(
            stage_number=1,
            name="Phrase Input",
            status="completed",
            detail=f'Search phrase: "{request.phrase.strip()}" ({request.data_mode} · {request.region})',
        ),
        StageSummary(
            stage_number=2,
            name="Post Discovery",
            status="completed" if posts else "warning",
            detail=f"{len(posts)} posts resolved ({search_window_used}) via {data_label}",
        ),
        StageSummary(
            stage_number=3,
            name="Commenter Extraction",
            status="warning" if stage3_warning else "completed",
            detail=stage3_warning
            or f"Captured {sum(p.raw_comment_count for p in posts)} comment(s); {len(commenters)} unique commenters across {len(posts)} posts",
        ),
        StageSummary(
            stage_number=4,
            name="AI Analysis",
            status="completed" if commenters else "skipped",
            detail=f"Analyzed {len(ranked)} profile(s) with {used_model}" if commenters else "No commenters to analyze",
        ),
        StageSummary(
            stage_number=5,
            name="Ranking",
            status="completed" if ranked else "skipped",
            detail=f"Ranked by {request.ranking_priority.replace('_', ' ')} ({request.target_persona.replace('_', ' ')})",
        ),
        StageSummary(
            stage_number=6,
            name="Results",
            status="completed",
            detail=f"Saved run {run_id} with CSV/JSON export traceability",
        ),
    ]

    db.save_run(
        run_id=run_id,
        phrase=request.phrase.strip(),
        data_mode=request.data_mode,
        data_label=data_label,
        ai_mode=request.ai_mode,
        model_name=used_model,
        created_at=created_at,
        posts=posts,
        commenters=commenters,
        ranked=ranked,
        post_focus=request.post_focus,
        region=request.region,
        max_age_days=request.max_age_days,
        target_persona=request.target_persona,
        ranking_priority=request.ranking_priority,
        custom_preference=request.custom_preference,
        search_window_used=search_window_used,
        stages=stages,
    )

    return RunResponse(
        run_id=run_id,
        phrase=request.phrase.strip(),
        data_mode=request.data_mode,
        data_label=data_label,
        ai_mode=request.ai_mode,
        model_name=used_model,
        post_focus=request.post_focus,
        region=request.region,
        max_age_days=request.max_age_days,
        target_persona=request.target_persona,
        ranking_priority=request.ranking_priority,
        custom_preference=request.custom_preference,
        search_window_used=search_window_used,
        created_at=created_at,
        stages=stages,
        posts=posts,
        ranked_influencers=ranked,
        compliance_notice=COMPLIANCE_NOTICE,
    )
