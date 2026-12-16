# Technical Note: LinkedIn School Influencer Discovery Tool

## 1. Architecture Overview

The application implements the 6-stage discovery workflow (`Phrase Input -> Post Discovery -> Commenter Extraction -> AI Analysis -> Ranking -> Results`) across a lean Python backend (`FastAPI` + `Typer` CLI) and a `Next.js` frontend styled strictly with the Genesis design system (`genesis-DESIGN.md`).

- **Backend (`backend/app/`):**
  - `pipeline.py`: Orchestrates all 6 stages and performs canonical LinkedIn profile URL deduplication across posts while preserving every `(post, commenter, comment_text)` reference.
  - `ingestion.py`: Handles compliant post discovery and commenter ingestion across three explicit modes.
  - `ai.py`: Executes Stage 4 structured contextual extraction/classification via **Groq Qwen** (`qwen/qwen3.8-27b`) and Stage 5 anchored rubric ranking.
  - `db.py` & `schema.sql`: Stores minimal, outreach-relevant fields in SQLite and produces traceable CSV and JSON exports.
- **Frontend (`frontend/src/`):** Single-screen editorial workspace featuring a `⌘K` phrase input bar, 6-stage telemetry cards, 5 post cards with observed engagement/follower badges, CSV/JSON file upload for supplied comments, filterable ranked influencer rows with inline `Post 01..05` traceability pills and expandable comment drawers, and one-click CSV/JSON exports.

---

## 2. Data Retrieval Approach, Limitations & Compliant Path to Production

### Why Direct LinkedIn Scraping Is Not Used
LinkedIn does not offer an open public API for arbitrary phrase-based post search or full comment-thread extraction, and bypassing authentication walls, CAPTCHAs, rate limits, or session cookies violates both LinkedIn's terms and the assignment's compliance constraints.

### Implemented Compliant Access Paths
1. **`tavily_supplied` (Live Post Discovery, Public Extract & User-Supplied Comments):**
   - **Stage 2:** Queries the **Tavily Search API** (`include_domains=["linkedin.com"]`, `start_date` filtered to the selected 1–6 month window, optional `country` region boost/filter) and batch-extracts candidate pages via **Tavily Extract** to score posts by real engagement (`reactions_count`, `comments_count`), content substance (penalizing shallow 1–3 line posts), author/company follower counts (including LinkedIn company followers + applicants in `job` mode), regional subdomain/location alignment (`region`), and recency (`post_focus`: **Post Discussion**, **Job / Hiring**, or **Both**), returning the top 5 posts.
   - **Stage 3:** Automatically extracts any publicly rendered commenters (`public_post_comment_actor-name` above `"More Relevant Posts"`) from Tavily Extract and enriches their visible `Headline`, `Current role`, and `Location` via Tavily Extract, while merging any user-exported CSV/JSON comments. If LinkedIn hides all comments behind sign-in on low-engagement posts, Stage 3 reports a warning rather than bypassing authentication or fabricating profiles.
2. **`supplied_only` (Manual Post URLs & Exported Comments):**
   - Allows operators to supply both post URLs and legitimately exported commenter data directly via CSV/JSON.
3. **`labeled_test_dataset` (Clearly Labeled Offline Test Dataset):**
   - Ships `backend/data/k12_test_dataset.json` containing 5 posts and 14 comments (11 unique placeholder commenters, including cross-post overlap and non-K12 noise profiles) explicitly tagged `labeled_test_dataset` for deterministic verification and demos.

### Limitations & Production Path
- **Current Limitation:** Unauthenticated public LinkedIn previews typically expose only top preview comments on higher-engagement posts (and gate deeper comment threads behind `See more comments -> sign in`), so complete comment retrieval on every post still benefits from user-exported comments or a licensed provider.
- **Compliant Production Path:** Integrate an approved **LinkedIn Community Management / Marketing Developer Partner API** (for organization-owned or partner-authorized content) or a **licensed, ToS-compliant B2B social data provider** (operating without user session cookies) behind `ingestion.py`, paired with OAuth/consent tracking.

---

## 3. AI/ML Method & Contextual Ranking Logic

Instead of brittle keyword matching, Stage 4 uses **Groq Qwen (`qwen/qwen3.8-27b`)** with strict JSON Schema structured output (`reasoning_effort="none"`, `response_format={"type": "json_schema", "strict": true}`) to evaluate each commenter's **full context**—profile role, organization, headline/bio, and the exact comment(s) they wrote on the discovered posts.

### Stage 4 Structured Extraction & Classification
For each deduplicated commenter, the LLM returns:
- Normalized `current_role`, `organization`, `location` (`null` if absent—never hallucinated)
- Multi-label `ecosystem_indicators`:
  - `school_consultant_advisor`
  - `former_principal_or_leader`
  - `school_director_owner_trustee`
  - `edu_entrepreneur_network_pro`
  - `multi_school_operator`
  - `school_decision_maker_connector`
- Anchored rubric subscores:
  - **School Ecosystem Fit (`0–40`):** Direct K-12 leadership, school advisory, trust/board governance, or multi-school reach.
  - **Authority & Reach (`0–30`):** Decision-making seniority or network influence across school leaders.
  - **Engagement Intent (`0–30`):** Substantive K-12 relevance of the comment(s) left.
- `confidence` (`high` | `medium` | `low`) and a 1–2 sentence `match_explanation` citing concrete profile/comment evidence.

*Example why semantic analysis beats keyword matching:* An Enterprise SaaS SDR who comments *"Great B2B sales advice!"* on a `"K12 B2B Sales"` post contains the phrase `"B2B sales"` in their comment, yet Qwen assigns a very low `school_ecosystem_fit` because their professional context is horizontal HR SaaS rather than K-12 education.

### Stage 5 Composite Ranking Formula
$$\text{RelevanceScore} = \min\Big(100.0,\; 0.90 \times (\text{fit} + \text{authority} + \text{intent}) + \text{MultiPostBonus}\Big)$$

- `MultiPostBonus`: `0` for 1 post, `+5` for 2 posts, `+10` for 3+ posts—**gated** so `MultiPostBonus` is granted only when `school_ecosystem_fit >= 15` (preventing off-topic spammers from outranking school trustees or former principals).
- Ties break deterministically by `school_ecosystem_fit`, `len(commented_posts)`, and name.

---

## 4. Data Minimization, Privacy & Retention

- Only outreach-relevant professional fields (`name`, `profile_url`, `current_role`, `organization`, `location`, ecosystem tags, scores, rationale, and source post references) are persisted in SQLite (`backend/schema.sql`).
- No personal emails, phone numbers, or private messages are collected or stored.
- Operators can delete any run immediately (`DELETE /api/runs/{run_id}` or the UI **Delete Run** button), which cascades and purges orphaned commenter rows; expired runs older than `DATA_RETENTION_DAYS` (default 30) are purged on backend startup.
- Groq's API does not retain standard inference payloads or train on API inputs by default.

---

## 5. Setup Instructions

See [README.md](../README.md) for local backend, CLI, and Next.js startup commands.
