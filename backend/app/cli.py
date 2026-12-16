"""Typer CLI sharing the exact 6-stage discovery pipeline with FastAPI."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import get_args

import typer
from dotenv import load_dotenv
from rich.console import Console
from rich.table import Table

from .db import Database, export_run_csv, export_run_json
from .ingestion import parse_supplied_comments_csv
from .pipeline import execute_pipeline
from .schemas import (
    DataMode,
    PostFocus,
    RankingPriority,
    RegionCode,
    RunRequest,
    SuppliedCommentInput,
    SuppliedPostInput,
    TargetPersona,
)

load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=True)

app = typer.Typer(help="EDXSO LinkedIn School Influencer Discovery CLI")
console = Console()


@app.callback()
def main() -> None:
    """EDXSO LinkedIn School Influencer Discovery CLI."""


def _get_db() -> Database:
    db_path = Path(os.getenv("DATABASE_PATH", "./data/discovery.db"))
    if not db_path.is_absolute():
        db_path = Path(__file__).resolve().parent.parent / db_path
    return Database(db_path)


def _load_supplied_file(path: Path) -> tuple[list[SuppliedPostInput], list[SuppliedCommentInput]]:
    if not path.exists():
        raise typer.BadParameter(f"Supplied file not found: {path}")
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".csv":
        return [], parse_supplied_comments_csv(text)
    raw = json.loads(text)
    if isinstance(raw, list):
        return [], [SuppliedCommentInput.model_validate(item) for item in raw]
    posts = [SuppliedPostInput.model_validate(p) for p in raw.get("posts", [])]
    comments = [SuppliedCommentInput.model_validate(c) for c in raw.get("comments", [])]
    return posts, comments


@app.command()
def run(
    phrase: str = typer.Argument("K12 B2B Sales", help="Topic phrase to discover posts and influencers for."),
    mode: str = typer.Option(
        "labeled_test_dataset",
        "--mode",
        help="Data mode: labeled_test_dataset | tavily_supplied | supplied_only",
    ),
    ai_mode: str = typer.Option(
        "groq_qwen",
        "--ai-mode",
        help="AI mode: groq_qwen | deterministic_test",
    ),
    comments_file: Path | None = typer.Option(
        None,
        "--comments-file",
        help="Optional CSV/JSON file of supplied posts or exported comments.",
    ),
    max_age_days: int = typer.Option(
        180,
        "--max-age-days",
        help="Max age in days for Tavily post discovery (e.g. 30, 90, 180).",
    ),
    post_focus: str = typer.Option(
        "discussion",
        "--post-focus",
        help="Preferred LinkedIn content type for Tavily: discussion | job | all.",
    ),
    region: str = typer.Option(
        "global",
        "--region",
        help="Target region/country or Indian city (e.g. global, united_states, india, india_bengaluru, india_delhi_ncr, india_mumbai, ...).",
    ),
    target_persona: str = typer.Option(
        "all_ecosystem",
        "--target-persona",
        help="Preferred target persona: all_ecosystem | school_consultant_advisor | former_principal_or_leader | school_director_owner_trustee | edu_entrepreneur_network_pro | multi_school_operator | school_decision_maker_connector | custom.",
    ),
    ranking_priority: str = typer.Option(
        "balanced",
        "--ranking-priority",
        help="Ranking weight priority: balanced | topic_fit | authority | engagement.",
    ),
    custom_preference: str = typer.Option(
        "",
        "--custom-preference",
        help="Optional free-text target people preference (e.g. 'District STEM coordinators or CBSE principals').",
    ),
    out_dir: Path = typer.Option(
        Path("./exports"),
        "--out-dir",
        help="Directory where CSV and JSON exports are written.",
    ),
) -> None:
    """Run all 6 discovery stages from phrase input to ranked CSV/JSON results."""
    valid_modes: tuple[DataMode, ...] = get_args(DataMode)
    valid_focus: tuple[PostFocus, ...] = get_args(PostFocus)
    valid_regions: tuple[RegionCode, ...] = get_args(RegionCode)
    valid_personas: tuple[TargetPersona, ...] = get_args(TargetPersona)
    valid_priorities: tuple[RankingPriority, ...] = get_args(RankingPriority)
    if mode not in valid_modes:
        raise typer.BadParameter(f"mode must be one of {valid_modes}")
    if post_focus not in valid_focus:
        raise typer.BadParameter(f"post-focus must be one of {valid_focus}")
    if region not in valid_regions:
        raise typer.BadParameter(f"region must be one of {valid_regions}")
    if target_persona not in valid_personas:
        raise typer.BadParameter(f"target-persona must be one of {valid_personas}")
    if ranking_priority not in valid_priorities:
        raise typer.BadParameter(f"ranking-priority must be one of {valid_priorities}")
    if ai_mode not in ("groq_qwen", "deterministic_test"):
        raise typer.BadParameter("ai-mode must be groq_qwen or deterministic_test")

    supplied_posts: list[SuppliedPostInput] = []
    supplied_comments: list[SuppliedCommentInput] = []
    if comments_file:
        supplied_posts, supplied_comments = _load_supplied_file(comments_file)

    request = RunRequest(
        phrase=phrase,
        data_mode=mode,  # type: ignore[arg-type]
        supplied_posts=supplied_posts,
        supplied_comments=supplied_comments,
        max_age_days=max_age_days,
        post_focus=post_focus,  # type: ignore[arg-type]
        region=region,  # type: ignore[arg-type]
        target_persona=target_persona,  # type: ignore[arg-type]
        ranking_priority=ranking_priority,  # type: ignore[arg-type]
        custom_preference=custom_preference,
        ai_mode=ai_mode,  # type: ignore[arg-type]
    )

    try:
        result = execute_pipeline(request, _get_db())
    except ValueError as exc:
        console.print(f"[red]Configuration error:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    console.print(f"\n[bold]Run ID:[/bold] {result.run_id} | [bold]Source:[/bold] {result.data_label}")
    for stage in result.stages:
        console.print(f"  Stage {stage.stage_number} ({stage.name}): [{stage.status}] {stage.detail}")

    posts_table = Table(title=f"Discovered Posts ({len(result.posts)})")
    posts_table.add_column("#", style="cyan", width=3)
    posts_table.add_column("Author")
    posts_table.add_column("Date")
    posts_table.add_column("Match")
    posts_table.add_column("Captured", justify="right")
    posts_table.add_column("URL")
    for idx, p in enumerate(result.posts, start=1):
        captured = p.raw_comment_count or p.commenter_count
        cap_label = f"{captured}/{p.comments_count}" if p.comments_count is not None else str(captured)
        posts_table.add_row(str(idx), p.author, p.published_date or "unknown", p.phrase_match, cap_label, p.post_url)
    console.print(posts_table)

    rank_table = Table(title=f"Ranked School-Ecosystem Influencers ({len(result.ranked_influencers)})")
    rank_table.add_column("Rank", justify="right", style="bold")
    rank_table.add_column("Name")
    rank_table.add_column("Role / Organization")
    rank_table.add_column("Posts", justify="right")
    rank_table.add_column("Score", justify="right")
    rank_table.add_column("Indicators")
    for inf in result.ranked_influencers:
        role_org = f"{inf.current_role or 'not available'} · {inf.organization or 'not available'}"
        indicators = ", ".join(ind.value for ind in inf.ecosystem_indicators) or "none"
        rank_table.add_row(
            str(inf.rank),
            inf.name,
            role_org,
            str(len(inf.commented_posts)),
            f"{inf.relevance_score:.1f}",
            indicators,
        )
    console.print(rank_table)

    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / f"{result.run_id}_results.csv"
    json_path = out_dir / f"{result.run_id}_results.json"
    csv_path.write_text(export_run_csv(result), encoding="utf-8")
    json_path.write_text(export_run_json(result), encoding="utf-8")
    console.print(f"\nExported:\n  CSV:  {csv_path}\n  JSON: {json_path}")


if __name__ == "__main__":
    app()
