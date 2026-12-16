"""FastAPI entrypoint for the EDXSO LinkedIn School Influencer Discovery Tool."""

from __future__ import annotations

import hmac
import os
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from groq import AuthenticationError as GroqAuthenticationError
from groq import RateLimitError as GroqRateLimitError
from pydantic import BaseModel

from .db import Database, export_run_csv, export_run_json
from .ingestion import parse_supplied_comments_csv
from .pipeline import execute_pipeline
from .schemas import RunListItem, RunRequest, RunResponse, SuppliedCommentInput

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
if "PYTEST_CURRENT_TEST" not in os.environ:
    load_dotenv(ENV_PATH, override=True)


def _reload_env_keys() -> None:
    """Reload .env outside pytest so updated API keys take effect without server restart."""
    if "PYTEST_CURRENT_TEST" not in os.environ:
        load_dotenv(ENV_PATH, override=True)


def _get_db() -> Database:
    raw_path = os.getenv("DATABASE_PATH", "").strip()
    if raw_path:
        db_path = Path(raw_path)
    elif os.getenv("VERCEL"):
        db_path = Path("/tmp/discovery.db")
    else:
        db_path = Path("./data/discovery.db")
    if not db_path.is_absolute():
        db_path = Path(__file__).resolve().parent.parent / db_path
    return Database(db_path)


@asynccontextmanager
async def lifespan(_: FastAPI):
    db = _get_db()
    retention_days = int(os.getenv("DATA_RETENTION_DAYS", "30"))
    if retention_days > 0:
        db.purge_expired_runs(retention_days)
    yield


app = FastAPI(
    title="EDXSO LinkedIn School Influencer Discovery API",
    version="0.1.0",
    lifespan=lifespan,
)

cors_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "http://localhost:3000,http://localhost:3001").split(",")
    if origin.strip()
]
cors_origin_regex = (
    os.getenv(
        "CORS_ORIGIN_REGEX",
        r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$|^https://edxso-linkedin-discovery(?:-[a-z0-9-]+)*\.vercel\.app$",
    ).strip()
    or None
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_origin_regex=cors_origin_regex,
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Operator-Token"],
)

_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(deque)


def _require_operator_token(request: Request) -> None:
    """Enforce optional operator bearer/header token when API_ACCESS_TOKEN is configured."""
    expected = os.getenv("API_ACCESS_TOKEN", "").strip()
    if not expected:
        return
    auth = request.headers.get("authorization", "")
    bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    candidate = request.headers.get("x-operator-token", "").strip() or bearer
    if not candidate or not hmac.compare_digest(candidate, expected):
        raise HTTPException(
            status_code=401,
            detail="Unauthorized: provide a valid operator token (X-Operator-Token or Bearer).",
        )


def _enforce_rate_limit(request: Request) -> None:
    """Fixed 60-second sliding-window rate limit per IP to guard paid LLM/search quotas."""
    if "PYTEST_CURRENT_TEST" in os.environ and os.getenv("ENABLE_RATE_LIMIT_IN_TESTS") != "1":
        return
    limit = int(os.getenv("API_RATE_LIMIT_PER_MIN", "12"))
    if limit <= 0:
        return
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    client_ip = forwarded or (request.client.host if request.client else "unknown")
    now = time.monotonic()
    with _RATE_LOCK:
        bucket = _RATE_BUCKETS[client_ip]
        while bucket and now - bucket[0] >= 60.0:
            bucket.popleft()
        if len(bucket) >= limit:
            raise HTTPException(
                status_code=429,
                detail=f"Rate limit reached ({limit} runs/min). Wait a moment before retrying.",
            )
        bucket.append(now)


class CsvParseRequest(BaseModel):
    csv_text: str


@app.get("/health")
def health_check() -> dict:
    """Report service readiness and whether API keys are configured (without exposing secrets)."""
    _reload_env_keys()
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    tavily_key = os.getenv("TAVILY_API_KEY", "").strip()
    return {
        "status": "ok",
        "groq_configured": bool(groq_key and not groq_key.startswith("gsk_your_")),
        "tavily_configured": bool(tavily_key and not tavily_key.startswith("tvly_your_")),
        "groq_model": os.getenv("GROQ_MODEL", "qwen/qwen3.8-27b"),
        "auth_required": bool(os.getenv("API_ACCESS_TOKEN", "").strip()),
    }


@app.get("/api/runs", response_model=list[RunListItem])
def list_runs() -> list[RunListItem]:
    """List recent discovery runs stored in SQLite."""
    return _get_db().list_runs()


@app.post("/api/runs", response_model=RunResponse)
def create_run(payload: RunRequest, request: Request) -> RunResponse:
    """Execute stages 1 through 6 and return full traceable results."""
    _reload_env_keys()
    _require_operator_token(request)
    _enforce_rate_limit(request)
    db = _get_db()
    try:
        return execute_pipeline(payload, db)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GroqAuthenticationError as exc:
        raise HTTPException(
            status_code=401,
            detail=(
                "Groq rejected GROQ_API_KEY (401 Invalid API Key). "
                "Update GROQ_API_KEY in backend/.env or switch Scoring Engine to 'Offline Test Rubric'."
            ),
        ) from exc
    except GroqRateLimitError as exc:
        raise HTTPException(
            status_code=429,
            detail=(
                "Groq free-tier token rate limit reached. Wait 10–15 seconds and click Run Discovery again, "
                "or switch Scoring Engine to 'Offline Test Rubric'."
            ),
        ) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Pipeline execution error: {exc}") from exc


@app.post("/api/parse-comments-csv", response_model=list[SuppliedCommentInput])
def parse_comments_csv(payload: CsvParseRequest, request: Request) -> list[SuppliedCommentInput]:
    """Parse user-exported CSV comments into structured SuppliedCommentInput rows."""
    _reload_env_keys()
    _require_operator_token(request)
    parsed = parse_supplied_comments_csv(payload.csv_text)
    if not parsed:
        raise HTTPException(
            status_code=400,
            detail="No valid rows found. Ensure CSV headers include post_url, commenter_name, profile_url, comment_text.",
        )
    return parsed


@app.get("/api/runs/{run_id}", response_model=RunResponse)
def get_run(run_id: str) -> RunResponse:
    """Fetch a stored discovery run by ID."""
    run = _get_db().get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
    return run


@app.get("/api/runs/{run_id}/export")
def export_run(run_id: str, format: str = Query(default="csv", pattern="^(csv|json)$")) -> Response:
    """Download run results as CSV or JSON with full post-to-commenter traceability."""
    run = _get_db().get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")

    if format == "json":
        return Response(
            content=export_run_json(run),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{run_id}_results.json"'},
        )

    return Response(
        content=export_run_csv(run),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{run_id}_results.csv"'},
    )


@app.delete("/api/runs/{run_id}")
def delete_run(run_id: str, request: Request) -> dict:
    """Delete a run and purge orphaned commenter records."""
    _reload_env_keys()
    _require_operator_token(request)
    deleted = _get_db().delete_run(run_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
    return {"deleted": True, "run_id": run_id}
