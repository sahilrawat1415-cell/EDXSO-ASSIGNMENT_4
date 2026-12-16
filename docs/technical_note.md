# Technical Note: LinkedIn School Influencer Discovery Tool

## 1. Architecture Overview

The application implements the 6-stage discovery workflow (`Phrase Input -> Post Discovery -> Commenter Extraction -> AI Analysis -> Ranking -> Results`) across a lean Python backend (`FastAPI` + `Typer` CLI) and a `Next.js 15` frontend styled with the Genesis design system (`genesis-DESIGN.md`), deployed cleanly together via **Vercel Services** (`vercel.json`).

- **Backend (`backend/app/`):**
  - `main.py`: FastAPI REST API + CSV/JSON export endpoints + startup retention cleanup + automatic `/tmp/discovery.db` fallback on Vercel read-only filesystems.
  - `pipeline.py`: Orchestrates all 6 stages and performs canonical LinkedIn profile URL deduplication across posts while preserving every `(post, commenter, comment_text)` reference.
  - `ingestion.py`: Handles compliant post discovery and commenter ingestion across `tavily_supplied`, `supplied_only`, and `labeled_test_dataset`.
  - `ai.py`: Executes Stage 4 structured contextual extraction/classification via **Groq Qwen** (`qwen/qwen3.8-27b` with automatic `openai/gpt-oss-20b` / `openai/gpt-oss-120b` fallback) and Stage 5 preference-aware ranking.
  - `db.py` & `schema.sql`: Stores minimal, outreach-relevant fields in SQLite (`runs`, `posts`, `commenters`, `post_commenters`, `analyses`) and produces traceable CSV and JSON exports.
- **Frontend (`frontend/src/`):** Single-screen editorial workspace featuring a `⌘K` phrase input bar, quick Topic Presets, Target People & Ranking Priority controls, Custom Audience focus input, Post Recency / Content Focus / Country & Indian Cities selectors (`<optgroup>`), 6-stage telemetry cards, 5 post cards with engagement/follower badges, CSV/JSON upload for supplied comments, filterable ranked influencer rows with inline `Post 01..05` traceability pills and expandable comment drawers, and one-click CSV/JSON exports.

---

## 2. Data Retrieval Approach, Limitations & Compliant Path to Production

### Why Direct LinkedIn Scraping Is Not Used
LinkedIn does not offer an open public API for arbitrary phrase-based post search or full comment-thread extraction, and bypassing authentication walls, CAPTCHAs, rate limits, or session cookies violates both LinkedIn's terms and the assignment's compliance constraints.

### Implemented Compliant Access Paths
1. **`tavily_supplied` (Live Post Discovery, Public Extract & User-Supplied Comments):**
   - **Stage 2:** Queries the **Tavily Search API** (`include_domains=["linkedin.com"]`, `start_date` filtered to the selected 1–6 month window, optional `country` and city query aliases across `8` country/global presets and `12` Indian cities with a `City -> India -> Global` fallback chain). Candidate pages are batch-extracted via **Tavily Extract** (`extract_depth="advanced"`) and scored by real engagement (`reactions_count`, `comments_count`, extractable public commenters), content substance (penalizing shallow posts), author/company follower counts & applicants in `job` mode, regional alignment, preference hints, and recency (`post_focus`: **Post Discussion**, **Job / Hiring**, or **Both**), returning the top 5 posts. Post publication dates are resolved from Tavily metadata, LinkedIn's 64-bit Snowflake `activity-` ID timestamp, or relative page timestamps.
   - **Stage 3:** Automatically extracts publicly rendered commenters (`public_post_comment_actor-name` above `"More Relevant Posts"`) from advanced Tavily Extract (merging multiple comments left by the same person on a post) and enriches their visible `Headline`, `Current role`, `Organization`, and `Location` via Tavily Extract, while merging any user-exported CSV/JSON comments matched by normalized URL or activity ID. If LinkedIn hides all comments behind sign-in on low-engagement posts or pure `/jobs/view/` listings, Stage 3 reports a transparent warning rather than bypassing authentication or fabricating profiles.
2. **`supplied_only` (Manual Post URLs & Exported Comments):**
   - Allows operators to supply both post URLs and legitimately exported commenter data directly via CSV/JSON.
3. **`labeled_test_dataset` (Verified Real K12 Snapshot):**
   - Ships [backend/data/k12_test_dataset.json](../backend/data/k12_test_dataset.json) containing a real Tavily-retrieved & enriched snapshot of **5 public K-12 LinkedIn posts and 24 comments across 23 unique real `/in/...` profiles** (`data_origin="real_tavily_snapshot"`), including cross-post commenter overlap and lower-context comparison profiles, with **zero fabricated or placeholder profiles**.

### Limitations & Production Path
- **LinkedIn Comment Visibility:** Unauthenticated public LinkedIn previews expose only public preview comments visible before `See more comments -> sign in`, and `/jobs/view/` job pages do not host comment threads. Complete comment coverage on every post still benefits from user-exported comments or a licensed provider.
- **Ephemeral Storage on Serverless Deployments:** On Vercel (`vercel.json`), SQLite writes to `/tmp/discovery.db`, which persists across warm Fluid Compute invocations but resets on cold starts/redeploys.
- **Compliant Production Path:** Integrate an approved **LinkedIn Community Management / Marketing Developer Partner API** or **licensed B2B social data provider** (without user session cookies) behind `ingestion.py`, paired with OAuth/consent tracking and a managed **Postgres** database (e.g., Neon via Vercel Marketplace) for permanent cloud run history.

---

## 3. AI/ML Method & Contextual Ranking Logic

Instead of brittle keyword matching, Stage 4 uses **Groq Qwen (`qwen/qwen3.8-27b`)** with strict JSON Schema structured output (`reasoning_effort="none"`, `response_format={"type": "json_schema", "strict": true}`), automatically falling back on rate-limit or availability errors to `openai/gpt-oss-20b` and `openai/gpt-oss-120b` (`reasoning_effort="low"`). An offline `deterministic_test` rubric mirrors the preference-aware scoring logic for automated tests without external API calls.

Each call receives the commenter's resolved profile context, matched comments, **Search Topic Phrase**, **Target People Preference**, **Custom Audience Preference**, **Ranking Priority**, **Preferred Region**, and **Content Focus** so relevance adapts dynamically to the active search.

### Stage 4 Structured Extraction & Classification
For each deduplicated commenter, the LLM returns:
- Normalized `current_role`, `organization`, `location` (`null` if absent—never hallucinated)
- Deduplicated multi-label `ecosystem_indicators`:
  - `school_consultant_advisor`
  - `former_principal_or_leader`
  - `school_director_owner_trustee`
  - `edu_entrepreneur_network_pro`
  - `multi_school_operator`
  - `school_decision_maker_connector`
- Anchored rubric subscores:
  - **School Ecosystem Fit (`0–40`):** Direct K-12 leadership, school advisory, trust/board governance, multi-school reach, and alignment with the searched topic and audience preference.
  - **Authority & Reach (`0–30`):** Decision-making seniority or network influence across schools/organizations.
  - **Engagement Intent (`0–30`):** Depth and relevance of their comment(s) to school operations, buying, or topic discussions.
- `confidence` (`high` | `medium` | `low`) and 1 crisp `match_explanation` sentence (under 25 words) citing concrete profile/comment evidence.

*Example why semantic analysis beats keyword matching:* An Enterprise SaaS SDR who comments *"Great B2B sales advice!"* on a `"K12 B2B Sales"` post contains `"B2B sales"` in their comment, yet scores very low on `school_ecosystem_fit` because their role sits in horizontal SaaS rather than K-12 education.

### Stage 5 Contextual & Preference Ranking Formula
1. **Priority-Weighted Base Score (`ranking_priority`):**
   - `balanced`: $0.90 \times (\text{fit} + \text{authority} + \text{intent})$ (40 / 30 / 30 weights)
   - `topic_fit`: $0.90 \times (56 \cdot \frac{\text{fit}}{40} + 22 \cdot \frac{\text{authority}}{30} + 22 \cdot \frac{\text{intent}}{30})$
   - `authority`: $0.90 \times (30 \cdot \frac{\text{fit}}{40} + 48 \cdot \frac{\text{authority}}{30} + 22 \cdot \frac{\text{intent}}{30})$
   - `engagement`: $0.90 \times (26 \cdot \frac{\text{fit}}{40} + 22 \cdot \frac{\text{authority}}{30} + 52 \cdot \frac{\text{intent}}{30})$
2. **Gated Multi-Post Bonus (`school_ecosystem_fit >= 15`):** `+5` (2 posts) or `+10` (3+ posts), boosted to `+8` / `+15` when `ranking_priority == "engagement"`.
3. **Preference & Region Adjustment (`pref_delta`):** Rewards explicit `target_persona` matches (`+10` / `-8`), `custom_preference` token overlap (up to `+10` / `-4`), searched topic token overlap (up to `+5`), and regional alignment (`+10` exact Indian city match, `+8` matched country, `+2` broader India when targeting an Indian city, `-8` foreign country mismatch).
4. **Final Score & Tie-Breakers:** Clamped to `[0.0, 100.0]` and rounded to 1 decimal place. Ties break deterministically by `(-relevance_score, -school_ecosystem_fit, -authority_and_reach, -len(commented_posts), name.lower())`.

---

## 4. Data Minimization, Privacy & Retention

- Only outreach-relevant professional fields (`name`, `profile_url`, `current_role`, `organization`, `location`, ecosystem tags, scores, rationale, and source post references) are persisted in SQLite (`backend/schema.sql`).
- No personal emails, phone numbers, or private messages are collected or stored.
- Operators can delete any run immediately (`DELETE /api/runs/{run_id}` or the UI **Delete Run** button), which cascades and purges orphaned commenter rows; expired runs older than `DATA_RETENTION_DAYS` (default `30`) are purged on backend startup.
- Groq's standard API does not retain payloads or train on API inputs by default.

---

## 5. Setup Instructions

See [README.md](../README.md) for Vercel deployment, local backend, CLI, and Next.js startup commands.
