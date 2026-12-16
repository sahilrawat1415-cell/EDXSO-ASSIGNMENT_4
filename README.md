# EDXSO LinkedIn School Influencer Discovery Tool

AI-powered 6-stage discovery application that accepts a topic phrase (demo phrase: `"K12 B2B Sales"`), discovers 5 recent LinkedIn posts, extracts and deduplicates commenters with full post-to-commenter traceability, analyzes school-ecosystem relevance via **Groq Qwen** (`qwen/qwen3.8-27b`), and exports ranked outreach lists in **CSV** and **JSON**.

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
│   │   ├── k12_test_dataset.json        # Clearly labeled offline test dataset
│   │   └── sample_supplied_comments.csv # CSV template for user-exported comments
│   ├── tests/
│   │   └── test_pipeline.py   # pytest suite for dedup, traceability, ranking, recency, region
│   ├── schema.sql             # Relational SQLite schema
│   ├── pyproject.toml
│   └── .env.example
├── frontend/                  # Next.js 15 App Router UI (Genesis design system)
│   ├── src/app/
│   │   ├── layout.tsx
│   │   ├── globals.css
│   │   └── page.tsx
│   ├── src/lib/api.ts
│   ├── next.config.ts         # Local /backend -> 127.0.0.1:8000 proxy rewrite
│   └── .env.example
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

---

## CLI Usage

Run the full 6-stage pipeline directly from the terminal (writes traceable CSV & JSON exports to `backend/exports/`):

```powershell
cd backend

# 1. Live Tavily Post Search & Public Comment Extract + Groq Qwen (requires TAVILY_API_KEY + GROQ_API_KEY)
uv run python -m app.cli run "K12 B2B Sales" --mode tavily_supplied --post-focus discussion --max-age-days 180 --ai-mode groq_qwen

# 2. Live Tavily Regional Job Search ranked by LinkedIn Company Followers & Applicants
uv run python -m app.cli run "K12 B2B Sales" --mode tavily_supplied --post-focus job --region united_states --max-age-days 180 --ai-mode groq_qwen

# 3. Live Tavily Posts + User-Exported Comments CSV
uv run python -m app.cli run "K12 B2B Sales" --mode tavily_supplied --comments-file data\sample_supplied_comments.csv --ai-mode groq_qwen

# 4. Clearly Labeled Test Dataset + Groq Qwen
uv run python -m app.cli run "K12 B2B Sales" --mode labeled_test_dataset --ai-mode groq_qwen

# 5. Offline deterministic verification (no API keys required)
uv run python -m app.cli run "K12 B2B Sales" --mode labeled_test_dataset --ai-mode deterministic_test
```

Supported `--region` values: `global`, `united_states`, `india`, `united_kingdom`, `canada`, `australia`, `uae`, `singapore`.

---

## Running Tests

```powershell
cd backend
uv run pytest -v
```

---

## Compliance & Data Handling

- Uses only authorized access methods: **Tavily** search/extract on publicly indexed LinkedIn content, **user-supplied/exported** post comments (CSV/JSON upload or paste), and a **clearly labeled test dataset** (`k12_test_dataset.json`) with no fabricated profiles.
- Does not bypass LinkedIn authentication, CAPTCHA, or rate limits.
- Stores only outreach-necessary professional metadata in SQLite with configurable retention cleanup (`DATA_RETENTION_DAYS=30`) and instant run deletion.
- See [docs/technical_note.md](docs/technical_note.md) for full architecture, compliance boundaries, AI ranking logic, and production path.
