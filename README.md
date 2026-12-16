# EDXSO LinkedIn School Influencer Discovery Tool

AI-powered 6-stage discovery application that accepts a topic phrase (e.g., `"K12 B2B Sales"`, `"School Leadership"`, `"K12 EdTech"`), discovers 5 recent LinkedIn posts or high-follower company job listings, extracts and deduplicates commenters with full post-to-commenter traceability, analyzes school-ecosystem relevance via **Groq Qwen** (`qwen/qwen3.8-27b` with automatic `openai/gpt-oss-20b` / `120b` fallback), and exports ranked outreach lists in **CSV** and **JSON**.

## Live Deployment

- **Live App (Vercel Services — Next.js + FastAPI):** https://edxso-linkedin-discovery-inky.vercel.app
- **API Health Check:** https://edxso-linkedin-discovery-inky.vercel.app/backend/health
- **GitHub Repository:** https://github.com/sahilrawat1415-cell/EDXSO-ASSIGNMENT_4
- **Walkthrough Video (9m 41s, 1080p MP4):** Built locally at `demo_video/edxso_walkthrough.mp4` via [scripts/generate_demo_video.mjs](scripts/generate_demo_video.mjs) (ElevenLabs `eleven_v4` narration + live Vercel UI captures + architecture slides; gitignored so you can upload and share externally)

---

## Project Structure

```text
assignment 4/
├── backend/
│   ├── app/
│   │   ├── main.py            # FastAPI REST API + CSV/JSON exports + retention cleanup
│   │   ├── cli.py             # Typer CLI running the exact same 6-stage pipeline
│   │   ├── schemas.py         # Pydantic v2 data & LLM structured-output contracts
│   │   ├── pipeline.py        # 6-stage orchestrator + URL normalization & deduplication
│   │   ├── ingestion.py       # Stage 2 (Tavily search & extract) + Stage 3 (extract/CSV/snapshot)
│   │   ├── ai.py              # Stages 4–5 (Groq Qwen structured analysis + anchored ranking)
│   │   └── db.py              # SQLite persistence + CSV/JSON traceable exporters
│   ├── data/
│   │   ├── k12_test_dataset.json        # Clearly labeled synthetic test fixture (5 posts, 14 comments, 10 sample profiles)
│   │   └── sample_supplied_comments.csv # Sample template CSV with clearly marked test rows
│   ├── tests/
│   │   └── test_pipeline.py   # pytest suite for dedup, traceability, ranking, recency, region, city, preferences
│   ├── schema.sql             # Relational SQLite schema
│   ├── pyproject.toml         # Python >=3.12 dependencies + Vercel entrypoint
│   ├── uv.lock                # Locked Python dependency graph
│   └── .env.example
├── frontend/                  # Next.js 15 App Router UI (Genesis design system)
│   ├── src/app/
│   │   ├── layout.tsx
│   │   ├── globals.css
│   │   └── page.tsx
│   ├── src/lib/api.ts
│   ├── next.config.ts         # Local /backend -> 127.0.0.1:8000 proxy rewrite
│   ├── package.json
│   └── .env.example
├── vercel.json                # Vercel Services routing (Next.js frontend + FastAPI backend)
├── scripts/
│   └── generate_demo_video.mjs # ElevenLabs TTS + Chrome + FFmpeg 1080p walkthrough generator
├── sample_output/             # Sample CSV & JSON exports generated from labeled test fixture
├── docs/
│   └── technical_note.md      # Architecture, compliance, AI ranking & limitations
└── genesis-DESIGN.md          # UI design system specification
```

---

## Quick Local Setup

### 1. Backend (FastAPI + CLI)

```powershell
cd backend
copy .env.example .env
# Edit .env and add your active GROQ_API_KEY and TAVILY_API_KEY

uv sync --extra dev
uv run uvicorn app.main:app --reload --port 8000
```

Verify backend readiness at `http://localhost:8000/health` (or `http://localhost:8000/docs`).

### 2. Frontend (Next.js UI)

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000` (if port `3000` is occupied on your machine, run `npm run dev -- -p 3001` and open `http://localhost:3001`).
The frontend proxies `/backend/*` to `http://127.0.0.1:8000/*` automatically during local development (no `frontend/.env.local` required unless deploying backend separately).

For a production build check:

```powershell
cd frontend
npm run build
```

### 3. Vercel Production Deployment

[vercel.json](vercel.json) configures **Vercel Services** (in Beta on all plans) to deploy `frontend/` (Next.js) and `backend/` (FastAPI `app.main:app`) together in one project:
- Add `GROQ_API_KEY`, `TAVILY_API_KEY`, and `GROQ_MODEL=qwen/qwen3.8-27b` in Vercel Project Environment Variables.
- On Vercel, SQLite automatically uses `/tmp/discovery.db` (unless `DATABASE_PATH` is explicitly configured).

---

## CLI Usage

Run the full 6-stage pipeline directly from the terminal (writes traceable CSV & JSON exports to `backend/exports/`):

```powershell
cd backend

# 1. Live Tavily Post Search & Public Comment Extract + Groq Qwen (requires TAVILY_API_KEY + GROQ_API_KEY)
uv run python -m app.cli run "K12 B2B Sales" --mode tavily_supplied --post-focus discussion --max-age-days 180 --ai-mode groq_qwen

# 2. Live Tavily Regional Discussion with Indian City + Persona & Priority Preferences
uv run python -m app.cli run "K12 EdTech" --mode tavily_supplied --post-focus discussion --region india_bengaluru --target-persona former_principal_or_leader --ranking-priority topic_fit --ai-mode groq_qwen

# 3. Live Tavily Regional Job Search ranked by LinkedIn Company Followers & Applicants
uv run python -m app.cli run "EdTech Sales" --mode tavily_supplied --post-focus job --region india_delhi_ncr --max-age-days 180 --ai-mode groq_qwen

# 4. Sample Format Check (uses offline synthetic template CSV — do NOT mix with live runs)
uv run python -m app.cli run "K12 B2B Sales" --mode supplied_only --comments-file data\sample_supplied_comments.csv --ai-mode deterministic_test

# 5. Labeled Synthetic Test Fixture (5 test posts, 10 sample profiles) + Groq Qwen
uv run python -m app.cli run "K12 B2B Sales" --mode labeled_test_dataset --ai-mode groq_qwen

# 6. Offline deterministic verification (no API keys required)
uv run python -m app.cli run "K12 B2B Sales" --mode labeled_test_dataset --ai-mode deterministic_test
```

Supported options:
- `--mode`: `tavily_supplied` | `labeled_test_dataset` | `supplied_only`
- `--post-focus`: `discussion` | `job` | `all`
- `--ai-mode`: `groq_qwen` | `deterministic_test`
- `--region`: `global`, `united_states`, `india`, `united_kingdom`, `canada`, `australia`, `uae`, `singapore`, plus Indian city presets (`india_bengaluru`, `india_delhi_ncr`, `india_mumbai`, `india_hyderabad`, `india_pune`, `india_chennai`, `india_kolkata`, `india_ahmedabad`, `india_jaipur`, `india_kochi`, `india_lucknow`, `india_chandigarh`)
- `--target-persona`: `all_ecosystem`, `former_principal_or_leader`, `school_consultant_advisor`, `school_director_owner_trustee`, `edu_entrepreneur_network_pro`, `multi_school_operator`, `school_decision_maker_connector`, `custom`
- `--ranking-priority`: `balanced`, `topic_fit`, `authority`, `engagement`
- `--custom-preference`: optional free-text audience focus string

---

## Running Tests

```powershell
cd backend
uv run pytest -v
```

---

## Compliance & Data Handling

- Uses only authorized access methods: **Tavily** search/extract on publicly indexed LinkedIn content (searching the last 60 days first before widening if fewer than 5 posts match), **user-supplied/exported** post comments (CSV/JSON upload or paste), and a **clearly labeled synthetic test fixture** (`k12_test_dataset.json`, 5 test posts and 10 unique sample profiles) with zero real people's data committed to GitHub.
- Does not bypass LinkedIn authentication, CAPTCHA, or rate limits. Missing fields stay explicitly marked `not available` (`unknown` for unknown post dates) and posts are honestly labeled `exact` vs `related` phrase match.
- Stores only outreach-necessary professional metadata in SQLite (`./data/discovery.db` locally with `DATA_RETENTION_DAYS=30` cleanup and instant run deletion; `/tmp/discovery.db` ephemeral storage on Vercel).
- Sample outputs from the offline test fixture live in [sample_output/](sample_output/); real reviewer exports should be shared privately rather than committed.
- See [docs/technical_note.md](docs/technical_note.md) for full architecture, compliance boundaries, AI ranking logic, and limitations.
