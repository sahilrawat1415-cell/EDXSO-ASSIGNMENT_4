"""Automated tests for URL deduplication, traceability, ranking, DB lifecycle, and FastAPI."""

from __future__ import annotations

import csv
import io
import json
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import ai as ai_mod
from app import ingestion
from app import main as api_main
from app.db import Database, export_run_csv, export_run_json
from app.ingestion import (
    discover_posts_via_tavily,
    extract_linkedin_post_date,
    normalize_linkedin_url,
    parse_supplied_comments_csv,
)
from app.pipeline import execute_pipeline
from app.schemas import RunRequest


def test_normalize_linkedin_url_handles_variants() -> None:
    expected = "https://www.linkedin.com/in/test-profile-01-meera-nair"
    assert normalize_linkedin_url("https://www.linkedin.com/in/test-profile-01-meera-nair/?utm_source=demo") == expected
    assert normalize_linkedin_url("https://in.linkedin.com/in/test-profile-01-meera-nair/") == expected
    assert normalize_linkedin_url("https://linkedin.com/in/test-profile-01-meera-nair") == expected


def test_pipeline_dedup_traceability_and_ranking(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    res = execute_pipeline(
        RunRequest(
            phrase="K12 B2B Sales",
            data_mode="labeled_test_dataset",
            ai_mode="deterministic_test",
        ),
        db,
    )

    assert len(res.posts) == 5
    # Labeled offline test fixture has 14 raw comments across 10 unique sample profiles.
    assert len(res.ranked_influencers) == 10
    assert res.posts[0].phrase_match == "exact"
    assert res.posts[1].phrase_match == "related"
    assert res.posts[0].raw_comment_count == 4

    by_name = {item.name: item for item in res.ranked_influencers}
    advisor = by_name["Sample Profile 01 (School Advisor)"]
    assert len(advisor.commented_posts) == 3
    assert advisor.multi_post_bonus == 10

    # High-context K-12 profiles must outrank generic SaaS SDR & minimal noise comments.
    trustee = by_name["Sample Profile 02 (Managing Trustee)"]
    noise = by_name["Sample Profile 06 (Noise Commenter)"]
    assert advisor.rank < trustee.rank < noise.rank

    # Verify CSV and JSON exports preserve post-to-commenter traceability and "not available" defaults.
    csv_text = export_run_csv(res)
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 10
    advisor_row = next(r for r in rows if r["name"] == "Sample Profile 01 (School Advisor)")
    assert int(advisor_row["commented_post_count"]) == 3
    assert len(advisor_row["commented_post_urls"].split("; ")) == 3
    assert advisor_row["ai_mode"] == "deterministic_test"
    assert advisor_row["model_name"] == "deterministic-test-rubric"
    noise_row = next(r for r in rows if r["name"] == "Sample Profile 06 (Noise Commenter)")
    assert noise_row["current_role"] == "not available"
    assert noise_row["organization"] == "not available"
    assert noise_row["location"] == "not available"

    parsed_json = json.loads(export_run_json(res))
    assert len(parsed_json["posts"]) == 5
    assert len(parsed_json["ranked_influencers"]) == 10

    # Verify DB reload & deletion cleanup.
    reloaded = db.get_run(res.run_id)
    assert reloaded is not None
    assert len(reloaded.ranked_influencers) == 10
    assert db.delete_run(res.run_id) is True
    assert db.get_run(res.run_id) is None


def test_parse_supplied_csv_and_fastapi_routes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "api_test.db"))
    client = TestClient(api_main.app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    csv_sample = (
        "post_url,commenter_name,profile_url,comment_text,current_role,organization,location\n"
        "https://www.linkedin.com/posts/demo-post-1,Asha Rao,https://www.linkedin.com/in/asha-rao/,Advising 12 CBSE schools,School Consultant,EduServe,Pune\n"
    )
    parsed = parse_supplied_comments_csv(csv_sample)
    assert len(parsed) == 1
    assert parsed[0].commenter_name == "Asha Rao"

    create_resp = client.post(
        "/api/runs",
        json={
            "phrase": "K12 B2B Sales",
            "data_mode": "supplied_only",
            "supplied_comments": [item.model_dump() for item in parsed],
            "ai_mode": "deterministic_test",
        },
    )
    assert create_resp.status_code == 200
    run_data = create_resp.json()
    run_id = run_data["run_id"]
    assert len(run_data["posts"]) == 1
    assert len(run_data["ranked_influencers"]) == 1

    export_csv_resp = client.get(f"/api/runs/{run_id}/export?format=csv")
    assert export_csv_resp.status_code == 200
    assert "Asha Rao" in export_csv_resp.text

    export_json_resp = client.get(f"/api/runs/{run_id}/export?format=json")
    assert export_json_resp.status_code == 200
    assert export_json_resp.json()["run_id"] == run_id

    del_resp = client.delete(f"/api/runs/{run_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True


def test_tavily_recency_filter_and_date_decoding(monkeypatch) -> None:
    # Activity ID 7530705106363932672 encodes a late-2026 timestamp.
    decoded = extract_linkedin_post_date(
        "https://www.linkedin.com/posts/cari-warnock-m-ed_channelsales-activity-7530705106363932672-abcd"
    )
    assert decoded == "2026-11-23"

    recent_day = (date.today() - timedelta(days=10)).isoformat()
    older_recent_day = (date.today() - timedelta(days=75)).isoformat()
    too_old_day = (date.today() - timedelta(days=400)).isoformat()

    seen_start_dates: list[str] = []

    class FakeTavilyClient:
        def __init__(self, api_key: str) -> None:
            self.api_key = api_key

        def search(self, **kwargs):
            seen_start_dates.append(kwargs["start_date"])
            return {
                "results": [
                    {
                        "url": "https://www.linkedin.com/posts/old_post-activity-7000000000000000000",
                        "title": "Old Author on LinkedIn: old post",
                        "published_date": too_old_day,
                        "content": "Old post from over a year ago",
                    },
                    {
                        "url": "https://www.linkedin.com/posts/user-two_recent-b-activity-7530705106363932672",
                        "title": "User Two on LinkedIn: mid recent",
                        "published_date": older_recent_day,
                        "content": "Mid recent post",
                    },
                    {
                        "url": "https://www.linkedin.com/posts/user-one_newest-a-activity-7535000000000000000",
                        "title": "User One on LinkedIn: newest",
                        "published_date": recent_day,
                        "content": "Newest post under 1 month",
                    },
                    {
                        "url": "https://www.linkedin.com/jobs/view/ignored-job",
                        "title": "Ignored Job",
                        "published_date": recent_day,
                        "content": "Should be ignored because not a post",
                    },
                ]
            }

    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")
    monkeypatch.setattr(ingestion, "TavilyClient", FakeTavilyClient)

    posts, window_used = ingestion.discover_posts_with_window("K12 B2B Sales", max_posts=5, max_age_days=180)
    assert seen_start_dates[0] == (date.today() - timedelta(days=60)).isoformat()
    assert (date.today() - timedelta(days=180)).isoformat() in seen_start_dates
    assert "widened to 180 days" in window_used
    assert len(posts) == 2
    assert posts[0].published_date == recent_day
    assert posts[1].published_date == older_recent_day


def test_tavily_post_focus_discussion_vs_job(monkeypatch) -> None:
    recent_day = (date.today() - timedelta(days=5)).isoformat()

    class FakeFocusTavilyClient:
        def __init__(self, api_key: str) -> None:
            self.api_key = api_key

        def search(self, **kwargs):
            return {
                "results": [
                    {
                        "url": "https://www.linkedin.com/posts/hr-team_hiring-b2b-k12-salesjobs-activity-7535000000000000000",
                        "title": "Regional Growth Manager - K12 Sales #hiring #salesjobs",
                        "published_date": recent_day,
                        "content": "We are hiring a B2B sales manager for K12 schools. Apply now.",
                    },
                    {
                        "url": "https://www.linkedin.com/jobs/view/k12-sales-manager-12345",
                        "title": "K12 Sales Manager at EdTech Corp",
                        "published_date": recent_day,
                        "content": "Full-time job opening for K12 B2B Sales.",
                    },
                    {
                        "url": "https://www.linkedin.com/posts/amrit-sharma_k-12-b2b-sales-timeline-activity-7534000000000000000",
                        "title": "K-12 B2B Buying Cycle Heat Chart | Amrit Sharma",
                        "published_date": recent_day,
                        "content": "How principals and school trustees evaluate EdTech budgets across quarters.",
                    },
                ]
            }

    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")
    monkeypatch.setattr(ingestion, "TavilyClient", FakeFocusTavilyClient)

    discussion_posts = discover_posts_via_tavily("K12 B2B Sales", max_posts=5, post_focus="discussion")
    assert len(discussion_posts) == 2
    assert "Buying Cycle" in discussion_posts[0].snippet or "Amrit Sharma" in discussion_posts[0].author

    job_posts = discover_posts_via_tavily("K12 B2B Sales", max_posts=5, post_focus="job")
    assert len(job_posts) == 3
    assert "hiring" in job_posts[0].snippet.lower() or "/jobs/" in job_posts[1].post_url


def test_supplied_comments_match_by_activity_id(tmp_path: Path) -> None:
    db = Database(tmp_path / "activity_match.db")
    res = execute_pipeline(
        RunRequest(
            phrase="K12 B2B Sales",
            data_mode="supplied_only",
            supplied_posts=[
                {
                    "post_url": "https://www.linkedin.com/posts/author_k12-post-activity-7530705106363932672-abcd",
                    "author": "Test Author",
                    "snippet": "K12 school procurement",
                }
            ],
            supplied_comments=[
                {
                    "post_url": "https://www.linkedin.com/feed/update/urn:li:activity:7530705106363932672/",
                    "commenter_name": "School Advisor",
                    "profile_url": "https://www.linkedin.com/in/school-advisor/",
                    "comment_text": "Advising 10 K-12 schools.",
                }
            ],
            ai_mode="deterministic_test",
        ),
        db,
    )
    assert len(res.ranked_influencers) == 1
    assert res.ranked_influencers[0].name == "School Advisor"


def test_tavily_credibility_ranking_and_public_comment_extraction(monkeypatch) -> None:
    recent_day = (date.today() - timedelta(days=5)).isoformat()

    high_eng_url = "https://www.linkedin.com/posts/leader_deep-k12-strategy-activity-7534000000000000000-abcd"
    fluff_url = "https://www.linkedin.com/posts/random_short-line-activity-7535000000000000000-efgh"
    big_job_url = "https://www.linkedin.com/jobs/view/k12-director-at-bigcorp-111"
    small_job_url = "https://www.linkedin.com/jobs/view/sales-rep-at-tinyco-222"

    high_eng_markdown = (
        "# Deep K12 Strategy\n"
        "[Dr. Principal](https://www.linkedin.com/in/dr-principal?trk=public_post_feed-actor-name)\n"
        + ("Substantive K12 budget insight for multi-school leaders. " * 12)
        + "\n[![]() 114](https://www.linkedin.com/signup/cold-join?trk=public_post_social-actions-reactions) "
        + "[25 Comments](https://www.linkedin.com/signup/cold-join?trk=public_post_social-actions-comments)\n"
        + "[Jane Advisor](https://www.linkedin.com/in/jane-advisor?trk=public_post_comment_actor-name) 2d \n"
        + "* [Report this comment](/uas/login)\n"
        + "We evaluate vendors across 12 CBSE schools every spring.\n"
        + "[Like](https://www.linkedin.com/signup/cold-join)\n"
        + "## More Relevant Posts\n"
        + "[Sidebar Person](https://www.linkedin.com/in/sidebar-person?trk=public_post_comment_actor-name) 1w \n"
        + "Should not be extracted from sidebar.\n"
        + "[Like](https://www.linkedin.com/signup/cold-join)\n"
    )
    fluff_markdown = "Short 3 line post without engagement.\nTo view or add a comment, [sign in](https://www.linkedin.com/signup/cold-join)"

    class RichFakeTavilyClient:
        def __init__(self, api_key: str) -> None:
            self.api_key = api_key

        def search(self, **kwargs):
            if "site:linkedin.com/jobs" in kwargs["query"]:
                return {
                    "results": [
                        {"url": small_job_url, "title": "Sales Rep at TinyCo", "content": "Hiring sales rep"},
                        {"url": big_job_url, "title": "K12 Director at BigCorp", "content": "Hiring K12 director"},
                    ]
                }
            return {
                "results": [
                    {"url": fluff_url, "title": "Short post", "published_date": recent_day, "content": "Short 3 line post."},
                    {"url": high_eng_url, "title": "Dr. Principal | Deep K12 Strategy", "published_date": recent_day, "content": "Deep K12 Strategy"},
                ]
            }

        def extract(self, urls: list[str]):
            out = []
            for u in urls:
                if "short-line" in u:
                    out.append({"url": u, "raw_content": fluff_markdown})
                elif "deep-k12-strategy" in u:
                    out.append({"url": u, "raw_content": high_eng_markdown})
                elif "jane-advisor" in u:
                    out.append({
                        "url": u,
                        "raw_content": "# Jane Advisor\n**Headline:** School Consultant at EduBridge\n**Current role:** Advisor\n**Location:** Pune, India",
                    })
                elif "bigcorp-111" in u:
                    out.append({
                        "url": u,
                        "raw_content": "# K12 Director\n#### [BigCorp](https://www.linkedin.com/company/bigcorp) Pune 2 days ago 48 applicants",
                    })
                elif "tinyco-222" in u:
                    out.append({
                        "url": u,
                        "raw_content": "# Sales Rep\n#### [TinyCo](https://www.linkedin.com/company/tinyco) Mumbai 10 days ago 3 applicants",
                    })
                elif u.endswith("/company/bigcorp"):
                    out.append({"url": u, "raw_content": "# BigCorp\n2,500,000 followers"})
                elif u.endswith("/company/tinyco"):
                    out.append({"url": u, "raw_content": "# TinyCo\n45 followers"})
            return {"results": out, "failed_results": []}

    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")
    monkeypatch.setattr(ingestion, "TavilyClient", RichFakeTavilyClient)

    disc = discover_posts_via_tavily("K12 B2B Sales", max_posts=5, post_focus="discussion")
    assert disc[0].post_url == high_eng_url
    assert disc[0].reactions_count == 114
    assert disc[0].comments_count == 25
    # Only the primary post comment is extracted (sidebar comment is ignored) and enriched.
    assert len(disc[0].comments) == 1
    assert disc[0].comments[0].commenter_name == "Jane Advisor"
    assert disc[0].comments[0].location == "Pune, India"
    assert disc[0].comments[0].organization == "EduBridge"

    jobs = discover_posts_via_tavily("K12 B2B Sales", max_posts=5, post_focus="job")
    assert jobs[0].post_url == big_job_url
    assert jobs[0].followers_count == 2_500_000
    assert jobs[0].applicants_count == 48


def test_tavily_region_filtering_usa_vs_india(monkeypatch) -> None:
    us_job_url = "https://www.linkedin.com/jobs/view/k12-sales-at-uscorp-100"
    in_job_url = "https://in.linkedin.com/jobs/view/k12-sales-at-indcorp-200"

    class RegionFakeTavilyClient:
        def __init__(self, api_key: str) -> None:
            self.api_key = api_key
            self.last_country = None

        def search(self, **kwargs):
            self.last_country = kwargs.get("country")
            return {
                "results": [
                    {"url": in_job_url, "title": "K12 Sales at IndCorp — Bengaluru, India | LinkedIn", "content": "Hiring in India"},
                    {"url": us_job_url, "title": "K12 Sales at USCorp — Austin, TX | LinkedIn", "content": "Hiring in United States"},
                ]
            }

        def extract(self, urls: list[str]):
            out = []
            for u in urls:
                if "uscorp" in u:
                    out.append({"url": u, "raw_content": "# K12 Sales\n#### [USCorp](https://www.linkedin.com/company/uscorp) Austin, TX 2 days ago 30 applicants"})
                elif "indcorp" in u:
                    out.append({"url": u, "raw_content": "# K12 Sales\n#### [IndCorp](https://www.linkedin.com/company/indcorp) Bengaluru, India 2 days ago 40 applicants"})
                elif u.endswith("/company/uscorp"):
                    out.append({"url": u, "raw_content": "# USCorp\n500,000 followers"})
                elif u.endswith("/company/indcorp"):
                    out.append({"url": u, "raw_content": "# IndCorp\n500,000 followers"})
            return {"results": out, "failed_results": []}

    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")
    monkeypatch.setattr(ingestion, "TavilyClient", RegionFakeTavilyClient)

    us_jobs = discover_posts_via_tavily("K12 B2B Sales", max_posts=5, post_focus="job", region="united_states")
    assert us_jobs[0].post_url == us_job_url
    assert us_jobs[0].location == "Austin, TX"

    in_jobs = discover_posts_via_tavily("K12 B2B Sales", max_posts=5, post_focus="job", region="india")
    assert in_jobs[0].post_url == "https://www.linkedin.com/jobs/view/k12-sales-at-indcorp-200"
    assert in_jobs[0].location == "Bengaluru, India"


def test_job_title_fallback_and_404_demotion(monkeypatch) -> None:
    dead_url = "https://in.linkedin.com/jobs/view/old-intern-at-expiredco-100?refId=abc"
    live_url = "https://in.linkedin.com/jobs/view/data-science-intern-at-thinknovaa-200?refId=xyz"

    class JobMetaFakeTavilyClient:
        def __init__(self, api_key: str) -> None:
            self.api_key = api_key

        def search(self, **kwargs):
            return {
                "results": [
                    {"url": dead_url, "title": "Old Intern at ExpiredCo — India", "content": "Expired job"},
                    {"url": live_url, "title": "Data Science Intern at ThinkNovaa — India", "content": "Live remote intern"},
                ]
            }

        def extract(self, urls: list[str]):
            return {
                "results": [],
                "failed_results": [
                    {"url": dead_url, "error": "404 page not found"},
                    {"url": live_url, "error": "Failed to fetch url"},
                ],
            }

    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")
    monkeypatch.setattr(ingestion, "TavilyClient", JobMetaFakeTavilyClient)

    jobs = discover_posts_via_tavily("Data Science Intern remote", max_posts=5, post_focus="job", region="india")
    assert len(jobs) == 2
    assert jobs[0].post_url == "https://www.linkedin.com/jobs/view/data-science-intern-at-thinknovaa-200"
    assert jobs[0].author == "ThinkNovaa"
    assert jobs[0].location == "India"


def test_stacked_comment_format_without_like_links() -> None:
    stacked_md = (
        "# AI Breakdown\n"
        "Post body explaining LLMs vs RAG vs Agents in detail for production systems.\n"
        "[97 Comments](https://www.linkedin.com/signup/cold-join?trk=public_post_social-actions-comments)\n"
        "[Alice Dev](https://www.linkedin.com/in/alice-dev?trk=public_post_comment_actor-name)45m\n\n"
        "Great summary of RAG vs agents.\n\n"
        "[Career Page](https://www.linkedin.com/company/career-co?trk=public_post_comment_actor-name)1h\n\n"
        "Company comment that should be skipped.\n\n"
        "[Bob Leader](https://in.linkedin.com/in/bob-leader?trk=public_post_comment_actor-name)2h\n\n"
        "We rolled this out across 5 K-12 schools.\n\n"
        "[See more comments](https://www.linkedin.com/signup/cold-join)\n"
    )
    parsed = ingestion._parse_extracted_post(
        post_url="https://www.linkedin.com/posts/author_ai-activity-7531351191658864640-aZYx",
        raw_content=stacked_md,
        title="AI Breakdown",
        fallback_snippet="AI Breakdown",
    )
    assert parsed["comments_count"] == 97
    assert [c.commenter_name for c in parsed["comments"]] == ["Alice Dev", "Bob Leader"]
    assert parsed["comments"][0].comment_text == "Great summary of RAG vs agents."
    assert parsed["comments"][1].comment_text == "We rolled this out across 5 K-12 schools."


def test_author_inference_handles_hyphenated_handles_and_activity_urls() -> None:
    assert (
        ingestion._infer_author_from_result(
            "K12 Sales Strategy: Connect Value to School Priorities | K-12 CO-OP Vendors posted on the topic | LinkedIn",
            "https://www.linkedin.com/posts/k-12-co-op-vendor_k12vendors-k12sales-activity-7511399812513148928-eern",
        )
        == "K-12 CO-OP Vendors"
    )
    assert (
        ingestion._infer_author_from_result(
            "K12 Sales Strategy | LinkedIn",
            "https://www.linkedin.com/posts/k-12-co-op-vendor_k12vendors-activity-7511399812513148928-eern",
        )
        == "K 12 Co Op Vendor"
    )
    parsed = ingestion._parse_extracted_post(
        post_url="https://www.linkedin.com/posts/activity-7531351191658864640-WGc6",
        raw_content="AI breakdown for engineers.\nFollow [Harish kumar](https://in.linkedin.com/in/harishkumar-sh?trk=public_post-text)",
        title="Post | LinkedIn",
        fallback_snippet="AI breakdown",
    )
    assert parsed["post_author"] == "Harish kumar"


def test_preferences_and_region_dynamically_rerank_influencers(tmp_path: Path) -> None:
    db = Database(tmp_path / "pref_rank.db")
    posts = [
        {
            "post_url": "https://www.linkedin.com/posts/k12-chat_activity-7534000000000000001-aa",
            "author": "Moderator",
            "snippet": "STEM curriculum and school procurement",
        },
        {
            "post_url": "https://www.linkedin.com/posts/k12-chat_activity-7534000000000000002-bb",
            "author": "Moderator Two",
            "snippet": "K-12 school leadership and STEM",
        },
    ]
    comments = [
        {
            "post_url": posts[0]["post_url"],
            "commenter_name": "Priya Nair",
            "profile_url": "https://www.linkedin.com/in/priya-nair-principal/",
            "current_role": "Former Principal",
            "organization": "Deccan CBSE High School",
            "location": "Bengaluru, India",
            "comment_text": "Leading CBSE school procurement across our campus.",
        },
        {
            "post_url": posts[0]["post_url"],
            "commenter_name": "Dan Cox",
            "profile_url": "https://www.linkedin.com/in/dan-cox-advisor/",
            "current_role": "School Consultant & Advisor",
            "organization": "Midwest K12 Advisory",
            "location": "Chicago, Illinois, United States",
            "comment_text": "Advising multiple K-12 schools on STEM curriculum budgets.",
        },
        {
            "post_url": posts[1]["post_url"],
            "commenter_name": "Dan Cox",
            "profile_url": "https://www.linkedin.com/in/dan-cox-advisor/",
            "current_role": "School Consultant & Advisor",
            "organization": "Midwest K12 Advisory",
            "location": "Chicago, Illinois, United States",
            "comment_text": "Connecting superintendents on STEM pilots.",
        },
    ]

    principal_pref = execute_pipeline(
        RunRequest(
            phrase="CBSE school procurement",
            data_mode="supplied_only",
            supplied_posts=posts,
            supplied_comments=comments,
            target_persona="former_principal_or_leader",
            region="india",
            ranking_priority="topic_fit",
            ai_mode="deterministic_test",
        ),
        db,
    )
    assert principal_pref.ranked_influencers[0].name == "Priya Nair"
    assert principal_pref.target_persona == "former_principal_or_leader"
    assert principal_pref.region == "india"

    advisor_pref = execute_pipeline(
        RunRequest(
            phrase="STEM curriculum",
            data_mode="supplied_only",
            supplied_posts=posts,
            supplied_comments=comments,
            target_persona="school_consultant_advisor",
            region="united_states",
            ranking_priority="engagement",
            custom_preference="Midwest K12 Advisory STEM",
            ai_mode="deterministic_test",
        ),
        db,
    )
    assert advisor_pref.ranked_influencers[0].name == "Dan Cox"
    reloaded = db.get_run(advisor_pref.run_id)
    assert reloaded is not None
    assert reloaded.custom_preference == "Midwest K12 Advisory STEM"
    assert reloaded.ranking_priority == "engagement"


def test_advanced_extract_depth_and_discussion_region_query(monkeypatch) -> None:
    captured: dict = {"queries": [], "depths": []}
    post_url = "https://www.linkedin.com/posts/sarah-holbrook_leadership-activity-7535312234579886080-ghUS"
    advanced_md = (
        "# Leadership Structures\n"
        + ("Substantive instructional leadership post for K-12 districts in USA. " * 6)
        + "\n[![Image 3](https://example.com/i.png) 12](https://www.linkedin.com/signup/cold-join?trk=public_post_social-actions-reactions)"
        + "[2 Comments](https://www.linkedin.com/signup/cold-join?trk=public_post_social-actions-comments)\n"
        + "[Dr. Wallace Ting](https://www.linkedin.com/in/dr-wallace-ting?trk=public_post_comment_actor-name) 1w \n\n"
        + "*   [Report this comment](https://www.linkedin.com/uas/login)\n\n"
        + "First comment on district leadership coherence.\n\n"
        + "[Like](https://www.linkedin.com/signup/cold-join)\n"
        + "[Dr. Wallace Ting](https://www.linkedin.com/in/dr-wallace-ting?trk=public_post_comment_actor-name) 1w \n\n"
        + "Follow-up comment adding district non-negotiables.\n\n"
        + "[Like](https://in.linkedin.com/signup/cold-join)\n"
    )

    class AdvancedFakeTavilyClient:
        def __init__(self, api_key: str) -> None:
            self.api_key = api_key

        def search(self, **kwargs):
            captured["queries"].append((kwargs.get("query"), kwargs.get("country")))
            return {
                "results": [
                    {
                        "url": post_url,
                        "title": "Sarah Holbrook | Leadership Structures | LinkedIn",
                        "content": "United States school leadership post.",
                    }
                ]
            }

        def extract(self, urls: list[str], extract_depth: str = "basic"):
            captured["depths"].append(extract_depth)
            return {
                "results": [
                    {"url": post_url, "raw_content": advanced_md},
                ],
                "failed_results": [],
            }

    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")
    monkeypatch.setattr(ingestion, "TavilyClient", AdvancedFakeTavilyClient)

    posts = discover_posts_via_tavily("School Leadership", max_posts=5, post_focus="discussion", region="united_states")
    assert any("United States" in q for q, _ in captured["queries"])
    assert captured["depths"][0] == "advanced"
    assert len(posts) == 1
    assert len(posts[0].comments) == 1
    assert posts[0].comments[0].commenter_name == "Dr. Wallace Ting"
    assert "First comment" in posts[0].comments[0].comment_text
    assert "Follow-up comment" in posts[0].comments[0].comment_text


def test_indian_city_filtering_and_influencer_ranking(tmp_path: Path, monkeypatch) -> None:
    blr_job_url = "https://in.linkedin.com/jobs/view/k12-growth-at-blred-101"
    mum_job_url = "https://in.linkedin.com/jobs/view/k12-growth-at-mumed-202"

    class CityFakeTavilyClient:
        def __init__(self, api_key: str) -> None:
            self.api_key = api_key
            self.countries: list[str | None] = []

        def search(self, **kwargs):
            self.countries.append(kwargs.get("country"))
            return {
                "results": [
                    {"url": mum_job_url, "title": "K12 Growth at MumEd — Mumbai, India | LinkedIn", "content": "Mumbai hiring"},
                    {"url": blr_job_url, "title": "K12 Growth at BlrEd — Bengaluru, India | LinkedIn", "content": "Bengaluru hiring"},
                ]
            }

        def extract(self, urls: list[str], extract_depth: str = "basic"):
            out = []
            for u in urls:
                if "blred" in u:
                    out.append({"url": u, "raw_content": "# K12 Growth\n#### [BlrEd](https://www.linkedin.com/company/blred) Bengaluru, Karnataka 2 days ago 20 applicants"})
                elif "mumed" in u:
                    out.append({"url": u, "raw_content": "# K12 Growth\n#### [MumEd](https://www.linkedin.com/company/mumed) Mumbai, India 2 days ago 20 applicants"})
                elif u.endswith("/company/blred"):
                    out.append({"url": u, "raw_content": "# BlrEd\n100,000 followers"})
                elif u.endswith("/company/mumed"):
                    out.append({"url": u, "raw_content": "# MumEd\n100,000 followers"})
            return {"results": out, "failed_results": []}

    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")
    monkeypatch.setattr(ingestion, "TavilyClient", CityFakeTavilyClient)

    blr_jobs = discover_posts_via_tavily("K12 Growth", max_posts=5, post_focus="job", region="india_bengaluru")
    assert blr_jobs[0].post_url == "https://www.linkedin.com/jobs/view/k12-growth-at-blred-101"
    assert "Bengaluru" in (blr_jobs[0].location or "")

    db = Database(tmp_path / "city_rank.db")
    post_url = "https://www.linkedin.com/posts/k12-india_activity-7534000000000000099-xx"
    res = execute_pipeline(
        RunRequest(
            phrase="K12 EdTech",
            data_mode="supplied_only",
            supplied_posts=[{"post_url": post_url, "author": "Host", "snippet": "Indian K-12 EdTech adoption"}],
            supplied_comments=[
                {
                    "post_url": post_url,
                    "commenter_name": "Rohan Pune",
                    "profile_url": "https://www.linkedin.com/in/rohan-pune/",
                    "current_role": "School Consultant",
                    "organization": "Deccan Ed Advisory",
                    "location": "Pune, Maharashtra, India",
                    "comment_text": "Advising CBSE schools on K12 EdTech adoption.",
                },
                {
                    "post_url": post_url,
                    "commenter_name": "Ananya BLR",
                    "profile_url": "https://www.linkedin.com/in/ananya-blr/",
                    "current_role": "School Consultant",
                    "organization": "Bengaluru Ed Advisory",
                    "location": "Bengaluru, Karnataka, India",
                    "comment_text": "Advising CBSE schools on K12 EdTech adoption.",
                },
            ],
            region="india_bengaluru",
            ai_mode="deterministic_test",
        ),
        db,
    )
    assert res.ranked_influencers[0].name == "Ananya BLR"
    assert res.region == "india_bengaluru"


def test_phrase_match_classification_and_raw_comment_count(tmp_path: Path) -> None:
    db = Database(tmp_path / "phrase_coverage.db")
    exact_post_url = "https://www.linkedin.com/posts/host_exact-activity-7535000000000000101-aa"
    related_post_url = "https://www.linkedin.com/posts/host_related-activity-7535000000000000102-bb"

    res = execute_pipeline(
        RunRequest(
            phrase="K12 B2B Sales",
            data_mode="supplied_only",
            supplied_posts=[
                {
                    "post_url": exact_post_url,
                    "author": "Exact Host",
                    "snippet": "Practical lessons from K-12 B2B Sales teams across schools.",
                    "comments_count": 5,
                },
                {
                    "post_url": related_post_url,
                    "author": "Related Host",
                    "snippet": "EdTech partnerships and teacher onboarding strategies.",
                    "comments_count": 2,
                },
            ],
            supplied_comments=[
                {
                    "post_url": exact_post_url,
                    "commenter_name": "Repeat Commenter",
                    "profile_url": "https://www.linkedin.com/in/repeat-commenter/",
                    "comment_text": "First comment on budget timing.",
                },
                {
                    "post_url": exact_post_url,
                    "commenter_name": "Repeat Commenter",
                    "profile_url": "https://www.linkedin.com/in/repeat-commenter/",
                    "comment_text": "Second reply clarifying district review.",
                },
                {
                    "post_url": related_post_url,
                    "commenter_name": "Second Person",
                    "profile_url": "https://www.linkedin.com/in/second-person/",
                    "comment_text": "Teacher onboarding is critical.",
                },
            ],
            ai_mode="deterministic_test",
        ),
        db,
    )

    assert res.posts[0].phrase_match == "exact"
    assert res.posts[1].phrase_match == "related"
    # Before deduplication, exact_post_url had 2 raw comments from 1 unique commenter.
    assert res.posts[0].raw_comment_count == 2
    assert res.posts[0].commenter_count == 1
    assert res.posts[1].raw_comment_count == 1
    assert res.posts[1].commenter_count == 1


def test_united_states_region_regex_ignores_lowercase_two_letter_words() -> None:
    status_false = ingestion._region_match_status(
        url="https://www.linkedin.com/posts/host_sample",
        title="EdTech discussion",
        job_location=None,
        body_text="Yes, it works well, at school events, in general.",
        region="united_states",
    )
    status_true = ingestion._region_match_status(
        url="https://www.linkedin.com/posts/host_sample",
        title="EdTech discussion",
        job_location="Austin, TX",
        body_text="School district update.",
        region="united_states",
    )
    assert status_false == "neutral"
    assert status_true == "match"
    assert ingestion.REGION_CONFIGS["united_states"]["positive"].search("Yes, it works, at home, in class.") is None


def test_persisted_stages_sqlite_closing_and_csv_formula_escaping(tmp_path: Path) -> None:
    db_file = tmp_path / "stages_sanitize.db"
    db = Database(db_file)
    empty_post_url = "https://www.linkedin.com/posts/host_empty-activity-7535000000000000201-xx"
    res = execute_pipeline(
        RunRequest(
            phrase="K12 B2B Sales",
            data_mode="supplied_only",
            supplied_posts=[
                {
                    "post_url": empty_post_url,
                    "author": "Empty Host",
                    "snippet": "No comments attached yet.",
                }
            ],
            ai_mode="deterministic_test",
        ),
        db,
    )
    assert res.stages[2].status == "warning"
    assert res.stages[3].status == "skipped"

    reloaded = db.get_run(res.run_id)
    assert reloaded is not None
    assert reloaded.stages[2].status == "warning"
    assert reloaded.stages[3].status == "skipped"

    runs = db.list_runs()
    assert runs[0].search_window_used == "User-supplied posts"

    inj_res = execute_pipeline(
        RunRequest(
            phrase="=SUM(1,2)",
            data_mode="supplied_only",
            supplied_posts=[
                {
                    "post_url": empty_post_url,
                    "author": "Host",
                    "snippet": "K12 B2B Sales discussion.",
                }
            ],
            supplied_comments=[
                {
                    "post_url": empty_post_url,
                    "commenter_name": "@EvilUser",
                    "profile_url": "https://www.linkedin.com/in/evil-user/",
                    "current_role": "+CMD",
                    "organization": "-Org",
                    "comment_text": "=HYPERLINK(\"http://example.com\")",
                }
            ],
            ai_mode="deterministic_test",
        ),
        db,
    )
    csv_rows = list(csv.DictReader(io.StringIO(export_run_csv(inj_res))))
    assert csv_rows[0]["name"] == "'@EvilUser"
    assert csv_rows[0]["current_role"] == "'+CMD"
    assert csv_rows[0]["organization"] == "'-Org"
    assert csv_rows[0]["search_phrase"] == "'=SUM(1,2)"

    # Because _connect closes handles on exit, deleting the DB file immediately succeeds on Windows.
    db_file.unlink()
    assert not db_file.exists()


def test_api_token_rate_limit_and_cors(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "api_guard.db"))
    monkeypatch.setenv("API_ACCESS_TOKEN", "secret-demo-token")
    monkeypatch.setenv("API_RATE_LIMIT_PER_MIN", "2")
    monkeypatch.setenv("ENABLE_RATE_LIMIT_IN_TESTS", "1")
    api_main._RATE_BUCKETS.clear()

    client = TestClient(api_main.app)
    assert client.get("/health").json()["auth_required"] is True

    # Missing token rejected on mutating endpoints
    payload = {"phrase": "K12 B2B Sales", "data_mode": "labeled_test_dataset", "ai_mode": "deterministic_test"}
    assert client.post("/api/runs", json=payload).status_code == 401
    assert client.post("/api/parse-comments-csv", json={"csv_text": "a,b\n1,2"}).status_code == 401

    # Valid token works and rate limits after 2 requests/min
    headers = {"X-Operator-Token": "secret-demo-token"}
    r1 = client.post("/api/runs", json=payload, headers=headers)
    assert r1.status_code == 200
    assert client.post("/api/runs", json=payload, headers={"Authorization": "Bearer secret-demo-token"}).status_code == 200
    assert client.post("/api/runs", json=payload, headers=headers).status_code == 429

    # DELETE requires token too
    run_id = r1.json()["run_id"]
    assert client.delete(f"/api/runs/{run_id}").status_code == 401
    assert client.delete(f"/api/runs/{run_id}", headers=headers).status_code == 200

    # Narrowed CORS rejects unrelated vercel subdomains
    bad_cors = client.get("/health", headers={"Origin": "https://attacker-site.vercel.app"})
    assert "access-control-allow-origin" not in bad_cors.headers
    good_cors = client.get("/health", headers={"Origin": "https://edxso-linkedin-discovery-inky.vercel.app"})
    assert good_cors.headers.get("access-control-allow-origin") == "https://edxso-linkedin-discovery-inky.vercel.app"


def test_parallel_groq_analysis_preserves_order(monkeypatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "gsk_fake_test_key_123456")
    monkeypatch.setenv("GROQ_MAX_CONCURRENCY", "4")

    active_threads: set[int] = set()
    lock = threading.Lock()

    class _FakeCompletions:
        def create(self, **kwargs):
            with lock:
                active_threads.add(threading.get_ident())
            time.sleep(0.05)
            user_msg = kwargs["messages"][1]["content"]
            name_line = next(line for line in user_msg.splitlines() if line.startswith("Name: "))
            person_name = name_line.removeprefix("Name: ").strip()
            payload = {
                "current_role": "School Advisor",
                "organization": "Test Org",
                "location": "Bengaluru, India",
                "ecosystem_indicators": ["school_consultant_advisor"],
                "school_ecosystem_fit": 35,
                "authority_and_reach": 24,
                "engagement_intent": 22,
                "confidence": "high",
                "match_explanation": f"Verified {person_name} fit.",
            }
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))]
            )

    class _FakeGroq:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=_FakeCompletions())

    monkeypatch.setattr(ai_mod, "Groq", _FakeGroq)

    from app.schemas import DeduplicatedCommenter, MatchedPostRef

    commenters = [
        DeduplicatedCommenter(
            id=f"c_{i}",
            normalized_profile_url=f"https://www.linkedin.com/in/user-{i}",
            profile_url=f"https://www.linkedin.com/in/user-{i}",
            name=f"User {i:02d}",
            data_origin="supplied",
            matched_posts=[
                MatchedPostRef(
                    post_id=f"p_{i}",
                    post_url=f"https://www.linkedin.com/posts/host_{i}",
                    author="Host",
                    comment_text="Advising 10 K-12 schools on curriculum.",
                )
            ],
        )
        for i in range(4)
    ]

    ranked, used_model = ai_mod.analyze_and_rank(
        phrase="K12 B2B Sales",
        commenters=commenters,
        ai_mode="groq_qwen",
    )
    assert used_model == ai_mod.DEFAULT_GROQ_MODEL
    assert [r.name for r in ranked] == ["User 00", "User 01", "User 02", "User 03"]
    assert len(active_threads) >= 2
