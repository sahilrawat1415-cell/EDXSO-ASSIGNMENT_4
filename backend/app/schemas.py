"""Pydantic schemas defining the 6-stage discovery pipeline contracts."""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class EcosystemIndicator(str, Enum):
    """Target school-ecosystem roles defined in the assignment brief."""

    SCHOOL_CONSULTANT_ADVISOR = "school_consultant_advisor"
    FORMER_PRINCIPAL_OR_LEADER = "former_principal_or_leader"
    SCHOOL_DIRECTOR_OWNER_TRUSTEE = "school_director_owner_trustee"
    EDU_ENTREPRENEUR_NETWORK_PRO = "edu_entrepreneur_network_pro"
    MULTI_SCHOOL_OPERATOR = "multi_school_operator"
    SCHOOL_DECISION_MAKER_CONNECTOR = "school_decision_maker_connector"


DataMode = Literal["tavily_supplied", "supplied_only", "labeled_test_dataset"]
PostFocus = Literal["discussion", "job", "all"]
RegionCode = Literal[
    "global",
    "united_states",
    "india",
    "india_bengaluru",
    "india_delhi_ncr",
    "india_mumbai",
    "india_hyderabad",
    "india_pune",
    "india_chennai",
    "india_kolkata",
    "india_ahmedabad",
    "india_jaipur",
    "india_kochi",
    "india_lucknow",
    "india_chandigarh",
    "united_kingdom",
    "canada",
    "australia",
    "uae",
    "singapore",
]
TargetPersona = Literal[
    "all_ecosystem",
    "school_consultant_advisor",
    "former_principal_or_leader",
    "school_director_owner_trustee",
    "edu_entrepreneur_network_pro",
    "multi_school_operator",
    "school_decision_maker_connector",
    "custom",
]
RankingPriority = Literal["balanced", "topic_fit", "authority", "engagement"]
PhraseMatchType = Literal["exact", "related"]
ConfidenceLevel = Literal["high", "medium", "low"]


class SuppliedCommentInput(BaseModel):
    """One user-supplied or exported comment tied to a LinkedIn post."""

    post_url: str
    commenter_name: str
    profile_url: str
    comment_text: str
    current_role: str | None = None
    organization: str | None = None
    location: str | None = None
    headline_or_bio: str | None = None
    comment_date: str | None = None


class SuppliedPostInput(BaseModel):
    """One manually supplied LinkedIn post with optional attached comments."""

    post_url: str
    author: str = "Unknown Author"
    published_date: str | None = None
    snippet: str = ""
    reactions_count: int | None = None
    comments_count: int | None = None
    followers_count: int | None = None
    applicants_count: int | None = None
    company_name: str | None = None
    location: str | None = None
    credibility_score: float | None = None
    phrase_match: PhraseMatchType = "related"
    raw_comment_count: int = 0
    comments: list[SuppliedCommentInput] = Field(default_factory=list)


class RunRequest(BaseModel):
    """Input payload for executing stages 1 through 6."""

    phrase: str = Field(default="K12 B2B Sales", min_length=2, max_length=200)
    data_mode: DataMode = "labeled_test_dataset"
    supplied_posts: list[SuppliedPostInput] = Field(default_factory=list)
    supplied_comments: list[SuppliedCommentInput] = Field(default_factory=list)
    max_posts: int = Field(default=5, ge=1, le=5)
    max_age_days: int = Field(default=180, ge=7, le=365)
    post_focus: PostFocus = "discussion"
    region: RegionCode = "global"
    target_persona: TargetPersona = "all_ecosystem"
    ranking_priority: RankingPriority = "balanced"
    custom_preference: str = Field(default="", max_length=160)
    ai_mode: Literal["groq_qwen", "deterministic_test"] = "groq_qwen"


class RawCommenterProfile(BaseModel):
    """Internal raw profile + comment record before cross-post deduplication."""

    post_url: str
    commenter_name: str
    profile_url: str
    comment_text: str
    current_role: str | None = None
    organization: str | None = None
    location: str | None = None
    headline_or_bio: str | None = None
    comment_date: str | None = None
    data_origin: str = "labeled_test_dataset"


class PostRecord(BaseModel):
    """One discovered LinkedIn post (Stage 2)."""

    id: str
    post_url: str
    author: str
    published_date: str | None = None
    snippet: str
    commenter_count: int = 0
    raw_comment_count: int = 0
    phrase_match: PhraseMatchType = "related"
    reactions_count: int | None = None
    comments_count: int | None = None
    followers_count: int | None = None
    applicants_count: int | None = None
    company_name: str | None = None
    location: str | None = None
    credibility_score: float | None = None


class MatchedPostRef(BaseModel):
    """Post-to-commenter traceability link (Stage 3 & Stage 6)."""

    post_id: str
    post_url: str
    author: str
    comment_text: str
    comment_date: str | None = None


class DeduplicatedCommenter(BaseModel):
    """Unique commenter aggregated across all matched posts."""

    id: str
    normalized_profile_url: str
    profile_url: str
    name: str
    current_role: str | None = None
    organization: str | None = None
    location: str | None = None
    headline_or_bio: str | None = None
    data_origin: str
    matched_posts: list[MatchedPostRef]


class CommenterAnalysis(BaseModel):
    """Structured LLM classification & rubric output (Stage 4)."""

    current_role: str | None = Field(
        default=None,
        description="Normalized current role if explicitly present; null otherwise.",
    )
    organization: str | None = Field(
        default=None,
        description="Current organization/school/network if explicitly present; null otherwise.",
    )
    location: str | None = Field(
        default=None,
        description="City/region/country if explicitly present; null otherwise.",
    )
    ecosystem_indicators: list[EcosystemIndicator] = Field(
        default_factory=list,
        description="Matched target school-ecosystem persona categories.",
    )
    school_ecosystem_fit: int = Field(
        default=0,
        ge=0,
        le=40,
        description="0-40 score for direct K-12/school governance, consulting, or multi-school reach.",
    )
    authority_and_reach: int = Field(
        default=0,
        ge=0,
        le=30,
        description="0-30 score for decision-making seniority or network influence.",
    )
    engagement_intent: int = Field(
        default=0,
        ge=0,
        le=30,
        description="0-30 score for contextual relevance of their comment(s) to school ecosystems.",
    )
    confidence: ConfidenceLevel = Field(
        default="medium",
        description="Confidence based on completeness of profile and comment context.",
    )
    match_explanation: str = Field(
        default="Evaluated from public profile and LinkedIn comment context.",
        description="1-2 concise sentences citing concrete profile and comment evidence for EDXSO outreach.",
    )


class RankedInfluencer(BaseModel):
    """Final ranked output record (Stages 5 & 6)."""

    rank: int
    commenter_id: str
    name: str
    profile_url: str
    current_role: str | None = None
    organization: str | None = None
    location: str | None = None
    ecosystem_indicators: list[EcosystemIndicator]
    school_ecosystem_fit: int
    authority_and_reach: int
    engagement_intent: int
    multi_post_bonus: int
    relevance_score: float
    confidence: ConfidenceLevel
    match_explanation: str
    commented_posts: list[MatchedPostRef]
    data_origin: str


class StageSummary(BaseModel):
    """Execution telemetry for each of the 6 workflow stages."""

    stage_number: int
    name: str
    status: Literal["completed", "warning", "skipped"]
    detail: str


class RunResponse(BaseModel):
    """Complete API & CLI result payload."""

    run_id: str
    phrase: str
    data_mode: DataMode
    data_label: str
    ai_mode: str
    model_name: str
    post_focus: PostFocus = "discussion"
    region: RegionCode = "global"
    max_age_days: int = 180
    target_persona: TargetPersona = "all_ecosystem"
    ranking_priority: RankingPriority = "balanced"
    custom_preference: str = ""
    search_window_used: str = ""
    created_at: str
    stages: list[StageSummary]
    posts: list[PostRecord]
    ranked_influencers: list[RankedInfluencer]
    compliance_notice: str


class RunListItem(BaseModel):
    """Lightweight run history summary."""

    run_id: str
    phrase: str
    data_mode: DataMode
    data_label: str
    ai_mode: str
    post_focus: PostFocus = "discussion"
    region: RegionCode = "global"
    max_age_days: int = 180
    target_persona: TargetPersona = "all_ecosystem"
    ranking_priority: RankingPriority = "balanced"
    custom_preference: str = ""
    search_window_used: str = ""
    created_at: str
    post_count: int
    influencer_count: int
