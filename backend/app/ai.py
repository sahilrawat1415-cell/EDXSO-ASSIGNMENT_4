"""Stage 4 (AI Analysis via Groq Qwen) and Stage 5 (Contextual Ranking)."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from groq import BadRequestError, Groq, NotFoundError, RateLimitError

from .ingestion import PERSONA_KEYWORDS, REGION_CONFIGS
from .schemas import (
    CommenterAnalysis,
    DeduplicatedCommenter,
    EcosystemIndicator,
    PostFocus,
    RankedInfluencer,
    RankingPriority,
    RegionCode,
    TargetPersona,
)

DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"

PERSONA_LABELS: dict[TargetPersona, str] = {
    "all_ecosystem": "All School-Ecosystem Decision-Makers",
    "school_consultant_advisor": "School & Education Consultants / Advisors",
    "former_principal_or_leader": "Former Principals & School Leaders",
    "school_director_owner_trustee": "School Directors, Owners & Trustees",
    "edu_entrepreneur_network_pro": "Edu-Entrepreneurs & Founders",
    "multi_school_operator": "Multi-School & District Operators",
    "school_decision_maker_connector": "Decision-Maker Connectors & Procurement Leads",
    "custom": "Custom Audience Preference",
}

PRIORITY_LABELS: dict[RankingPriority, str] = {
    "balanced": "Balanced (Fit 40 / Authority 30 / Intent 30)",
    "topic_fit": "Prioritize Topic & Target Persona Fit",
    "authority": "Prioritize Senior Authority & Decision Power",
    "engagement": "Prioritize Active Topic Engagement & Multi-Post Voice",
}

SYSTEM_PROMPT = """You are an expert B2B K-12 education ecosystem analyst supporting EDXSO's outreach.
Given a LinkedIn commenter's profile context, the user's searched topic phrase, and the user's target audience/region preferences, assess whether they are a high-value influencer for that exact search.

Target school-ecosystem personas include:
- School and education consultants or advisors
- Former Principals, School Directors, Owners, and Trustees
- Education entrepreneurs and school network professionals
- Professionals who work with multiple schools / districts
- People with credible relationships with school decision-makers

Rules:
1. Evaluate professional context AND alignment with the user's Search Phrase, Target People Preference, Custom Preference (if given), and Preferred Region semantically — not by superficial keyword matches alone (e.g., a generic SaaS SDR saying "Great tip" should score low on school_ecosystem_fit).
2. Differentiate scores sharply: profiles matching BOTH the searched topic/domain and the preferred audience/region should score much higher than generic profiles.
3. Never fabricate roles, organizations, or locations. Return null for fields not present in the provided context.
4. Score cleanly using the rubric:
   - school_ecosystem_fit (0-40): relevance to the searched topic, school leadership/consulting/governance, multi-school reach, and target preference alignment.
   - authority_and_reach (0-30): decision-making seniority or network influence across schools/organizations.
   - engagement_intent (0-30): depth and relevance of their comment(s) to the topic, operations, buying, or discussions.
5. Only include unique ecosystem_indicators with direct supporting evidence; return [] for unrelated/non-school profiles.
6. Keep match_explanation to 1 crisp sentence (under 25 words) citing evidence for their fit with the searched topic and audience preference."""


def _strict_analysis_json_schema() -> dict:
    """Explicit strict JSON Schema compatible with Groq Structured Outputs."""
    indicator_values = [item.value for item in EcosystemIndicator]
    return {
        "name": "commenter_analysis",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "current_role": {"type": ["string", "null"]},
                "organization": {"type": ["string", "null"]},
                "location": {"type": ["string", "null"]},
                "ecosystem_indicators": {
                    "type": "array",
                    "items": {"type": "string", "enum": indicator_values},
                },
                "school_ecosystem_fit": {"type": "integer", "minimum": 0, "maximum": 40},
                "authority_and_reach": {"type": "integer", "minimum": 0, "maximum": 30},
                "engagement_intent": {"type": "integer", "minimum": 0, "maximum": 30},
                "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                "match_explanation": {"type": "string"},
            },
            "required": [
                "current_role",
                "organization",
                "location",
                "ecosystem_indicators",
                "school_ecosystem_fit",
                "authority_and_reach",
                "engagement_intent",
                "confidence",
                "match_explanation",
            ],
            "additionalProperties": False,
        },
    }


def _build_user_prompt(
    phrase: str,
    commenter: DeduplicatedCommenter,
    *,
    target_persona: TargetPersona = "all_ecosystem",
    ranking_priority: RankingPriority = "balanced",
    custom_preference: str = "",
    region: RegionCode = "global",
    post_focus: PostFocus = "discussion",
) -> str:
    posts_block = "\n".join(
        f'- Post by {ref.author} ({ref.post_url}): Comment = "{ref.comment_text[:380]}"'
        for ref in commenter.matched_posts[:3]
    )
    pref_line = PERSONA_LABELS.get(target_persona, "All School-Ecosystem Decision-Makers")
    custom_line = f"\nCustom Audience Preference: {custom_preference.strip()}" if custom_preference.strip() else ""
    return (
        f'Search Topic Phrase: "{phrase}"\n'
        f"Target People Preference: {pref_line}{custom_line}\n"
        f"Ranking Priority: {PRIORITY_LABELS.get(ranking_priority, ranking_priority)}\n"
        f"Preferred Region: {region.replace('_', ' ')} | Content Focus: {post_focus}\n"
        f"Name: {commenter.name}\n"
        f"Profile URL: {commenter.profile_url}\n"
        f"Reported Role: {commenter.current_role or 'Not provided'}\n"
        f"Reported Organization: {commenter.organization or 'Not provided'}\n"
        f"Reported Location: {commenter.location or 'Not provided'}\n"
        f"Headline/Bio: {(commenter.headline_or_bio or 'Not provided')[:260]}\n"
        f"Matched Posts & Comments ({len(commenter.matched_posts)}):\n{posts_block}"
    )


def _request_groq_completion(
    *,
    client: Groq,
    model_name: str,
    user_prompt: str,
    schema_payload: dict,
):
    """Execute Groq chat completion with reasoning disabled to stay well under OTPM limits."""
    effort = "none" if "qwen" in model_name.lower() else "low"
    try:
        return client.chat.completions.create(
            model=model_name,
            temperature=0.1,
            reasoning_effort=effort,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            response_format={"type": "json_schema", "json_schema": schema_payload},
        )
    except BadRequestError:
        schema_hint = json.dumps(schema_payload["schema"])
        return client.chat.completions.create(
            model=model_name,
            temperature=0.1,
            reasoning_effort=effort,
            messages=[
                {
                    "role": "system",
                    "content": f"{SYSTEM_PROMPT}\n\nReturn ONLY valid JSON matching this schema:\n{schema_hint}",
                },
                {"role": "user", "content": user_prompt},
            ],
            response_format={"type": "json_object"},
        )


def _retry_delay_seconds(exc: RateLimitError) -> float:
    match = re.search(r"try again in ([\d.]+)s", str(exc), re.I)
    if match:
        return min(15.0, float(match.group(1)) + 0.5)
    return 5.0


def analyze_with_groq(
    *,
    phrase: str,
    commenter: DeduplicatedCommenter,
    client: Groq,
    model_name: str,
    target_persona: TargetPersona = "all_ecosystem",
    ranking_priority: RankingPriority = "balanced",
    custom_preference: str = "",
    region: RegionCode = "global",
    post_focus: PostFocus = "discussion",
) -> tuple[CommenterAnalysis, str]:
    """Call Groq LLM with strict structured output and rate-limit fallback."""
    user_prompt = _build_user_prompt(
        phrase,
        commenter,
        target_persona=target_persona,
        ranking_priority=ranking_priority,
        custom_preference=custom_preference,
        region=region,
        post_focus=post_focus,
    )
    schema_payload = _strict_analysis_json_schema()
    candidates = [model_name]
    for fb in ("openai/gpt-oss-20b", "openai/gpt-oss-120b", DEFAULT_GROQ_MODEL):
        if fb not in candidates:
            candidates.append(fb)

    rate_exc: RateLimitError | None = None
    last_exc: Exception | None = None
    for candidate_model in candidates:
        try:
            completion = _request_groq_completion(
                client=client,
                model_name=candidate_model,
                user_prompt=user_prompt,
                schema_payload=schema_payload,
            )
            raw_content = completion.choices[0].message.content or "{}"
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_content.strip())
            return CommenterAnalysis.model_validate_json(cleaned), candidate_model
        except RateLimitError as exc:
            rate_exc = exc
            last_exc = exc
            continue
        except (NotFoundError, ValueError) as exc:
            last_exc = exc
            continue

    if rate_exc is not None:
        raise rate_exc
    assert last_exc is not None
    raise last_exc


def _extract_meaningful_tokens(text: str) -> list[str]:
    stop = {"and", "the", "for", "with", "who", "from", "into", "people", "roles", "sales", "b2b", "post", "posts"}
    return [tok for tok in dict.fromkeys(re.findall(r"[a-z0-9-]+", text.lower())) if len(tok) >= 3 and tok not in stop]


def analyze_deterministic_test(
    commenter: DeduplicatedCommenter,
    *,
    phrase: str = "K12 B2B Sales",
    target_persona: TargetPersona = "all_ecosystem",
    custom_preference: str = "",
) -> CommenterAnalysis:
    """Offline heuristic scorer responsive to topic phrase and audience preferences for tests."""
    identity_text = " ".join(
        filter(None, [commenter.current_role, commenter.organization, commenter.headline_or_bio])
    ).lower()
    text = " ".join(
        filter(
            None,
            [
                identity_text,
                commenter.location,
                *(ref.comment_text for ref in commenter.matched_posts),
            ],
        )
    ).lower()

    indicators: list[EcosystemIndicator] = []
    if any(k in text for k in ["consultant", "advisor", "advising", "auditor"]):
        indicators.append(EcosystemIndicator.SCHOOL_CONSULTANT_ADVISOR)
    if any(k in identity_text for k in ["principal", "superintendent", "headmaster", "headmistress", "dean", "school leader"]) or any(
        k in text for k in ["former principal", "retired principal", "former cbse principal"]
    ):
        indicators.append(EcosystemIndicator.FORMER_PRINCIPAL_OR_LEADER)
    if any(k in identity_text for k in ["trustee", "director", "owner", "chairman"]) or any(
        k in text for k in ["managing trustee", "school owner"]
    ):
        indicators.append(EcosystemIndicator.SCHOOL_DIRECTOR_OWNER_TRUSTEE)
    if any(k in text for k in ["edu-entrepreneur", "edtech", "partner schools", "school labs", "founder"]):
        indicators.append(EcosystemIndicator.EDU_ENTREPRENEUR_NETWORK_PRO)
    if re.search(r"\b\d+\+?\s*(k-?12\s*)?(schools|campuses|institutions)\b", text) or "cluster" in text or "district" in text:
        indicators.append(EcosystemIndicator.MULTI_SCHOOL_OPERATOR)
    if any(k in text for k in ["principals", "superintendents", "decision-makers", "roundtables", "associations"]):
        indicators.append(EcosystemIndicator.SCHOOL_DECISION_MAKER_CONNECTOR)

    topic_tokens = _extract_meaningful_tokens(phrase)
    topic_hits = sum(1 for tok in topic_tokens if tok in text)
    pref_tokens = _extract_meaningful_tokens(custom_preference)
    pref_hits = sum(1 for tok in pref_tokens if tok in text)

    school_context = any(k in text for k in ["school", "k-12", "k12", "cbse", "icse", "principal", "trustee", "edtech", "district", "education"])
    persona_match = target_persona in [ind.value for ind in indicators] or (
        target_persona in PERSONA_KEYWORDS and any(kw in identity_text for kw in PERSONA_KEYWORDS[target_persona])
    )
    fit = min(40, (20 if school_context else 4) + len(indicators) * 4 + min(6, topic_hits * 3) + (4 if persona_match else 0) + min(4, pref_hits * 2))
    authority = min(30, 12 + (14 if any(k in identity_text for k in ["principal", "trustee", "director", "founder", "owner", "vp", "advisor", "superintendent", "ceo"]) else 2))
    intent = min(30, 10 + (12 if school_context else 3) + min(5, topic_hits * 2) + (5 if len(commenter.matched_posts) > 1 else 0))

    return CommenterAnalysis(
        current_role=commenter.current_role,
        organization=commenter.organization,
        location=commenter.location,
        ecosystem_indicators=indicators,
        school_ecosystem_fit=fit,
        authority_and_reach=authority,
        engagement_intent=intent,
        confidence="high" if commenter.headline_or_bio else "medium",
        match_explanation=(
            f'[Deterministic Test Mode] Topic "{phrase}" matched {len(indicators)} indicator(s) '
            f"across {len(commenter.matched_posts)} post(s)."
        ),
    )


def _preference_adjustment(
    *,
    commenter: DeduplicatedCommenter,
    analysis: CommenterAnalysis,
    unique_indicators: list[EcosystemIndicator],
    phrase: str,
    target_persona: TargetPersona,
    custom_preference: str,
    region: RegionCode,
) -> float:
    """Shift final ranking dynamically to reflect Target People, Custom Preference, Topic, and Region."""
    resolved_role = analysis.current_role or commenter.current_role or ""
    resolved_org = analysis.organization or commenter.organization or ""
    resolved_loc = analysis.location or commenter.location or ""
    identity_text = " ".join(
        filter(None, [resolved_role, resolved_org, resolved_loc, commenter.headline_or_bio])
    ).lower()
    combined = " ".join(
        filter(
            None,
            [
                resolved_role,
                resolved_org,
                resolved_loc,
                commenter.headline_or_bio,
                analysis.match_explanation,
                *(ref.comment_text for ref in commenter.matched_posts),
            ],
        )
    ).lower()

    delta = 0.0
    if target_persona not in ("all_ecosystem", "custom"):
        indicator_values = {ind.value for ind in unique_indicators}
        persona_kw_hit = target_persona in PERSONA_KEYWORDS and any(kw in identity_text for kw in PERSONA_KEYWORDS[target_persona])
        if target_persona in indicator_values or persona_kw_hit:
            delta += 10.0
        else:
            delta -= 8.0

    custom_tokens = _extract_meaningful_tokens(custom_preference)
    if custom_tokens:
        hits = sum(1 for tok in custom_tokens if tok in combined)
        delta += min(10.0, hits * 3.5) if hits > 0 else -4.0

    topic_tokens = _extract_meaningful_tokens(phrase)
    if topic_tokens:
        topic_hits = sum(1 for tok in topic_tokens if tok in combined)
        delta += min(5.0, topic_hits * 1.5)

    if region != "global":
        cfg = REGION_CONFIGS.get(region, REGION_CONFIGS["global"])
        pos_re = cfg.get("positive")
        for_re = cfg.get("foreign")
        region_sample = f"{resolved_loc} {combined[:800]}"
        if pos_re and pos_re.search(region_sample):
            delta += 10.0 if region.startswith("india_") else 8.0
        elif region.startswith("india_") and REGION_CONFIGS["india"]["positive"].search(region_sample):
            delta += 2.0
        elif for_re and for_re.search(region_sample):
            delta -= 8.0

    return delta


def _weighted_rubric_score(
    *,
    analysis: CommenterAnalysis,
    multi_post_bonus: int,
    ranking_priority: RankingPriority,
) -> float:
    fit_ratio = analysis.school_ecosystem_fit / 40.0
    auth_ratio = analysis.authority_and_reach / 30.0
    intent_ratio = analysis.engagement_intent / 30.0

    if ranking_priority == "topic_fit":
        weighted_total = fit_ratio * 56.0 + auth_ratio * 22.0 + intent_ratio * 22.0
    elif ranking_priority == "authority":
        weighted_total = fit_ratio * 30.0 + auth_ratio * 48.0 + intent_ratio * 22.0
    elif ranking_priority == "engagement":
        weighted_total = fit_ratio * 26.0 + auth_ratio * 22.0 + intent_ratio * 52.0
    else:
        weighted_total = float(analysis.school_ecosystem_fit + analysis.authority_and_reach + analysis.engagement_intent)

    return 0.90 * weighted_total + multi_post_bonus


def analyze_and_rank(
    *,
    phrase: str,
    commenters: list[DeduplicatedCommenter],
    ai_mode: str,
    target_persona: TargetPersona = "all_ecosystem",
    ranking_priority: RankingPriority = "balanced",
    custom_preference: str = "",
    region: RegionCode = "global",
    post_focus: PostFocus = "discussion",
) -> tuple[list[RankedInfluencer], str]:
    """Run Stage 4 analysis and Stage 5 contextual ranking tailored to topic and user preferences."""
    model_name = os.getenv("GROQ_MODEL", DEFAULT_GROQ_MODEL).strip() or DEFAULT_GROQ_MODEL
    client: Groq | None = None

    if ai_mode == "groq_qwen":
        api_key = os.getenv("GROQ_API_KEY", "").strip()
        if not api_key or api_key.startswith("gsk_your_"):
            raise ValueError(
                "GROQ_API_KEY is missing or still set to placeholder in backend/.env. "
                "Add your Groq API key to run Groq Qwen analysis."
            )
        client = Groq(api_key=api_key, max_retries=0, timeout=20.0)

    scored: list[RankedInfluencer] = []
    used_model = "deterministic-test-rubric" if ai_mode == "deterministic_test" else model_name

    def _analyze_one(commenter: DeduplicatedCommenter, active_model: str) -> tuple[CommenterAnalysis, str]:
        if ai_mode == "deterministic_test":
            return (
                analyze_deterministic_test(
                    commenter,
                    phrase=phrase,
                    target_persona=target_persona,
                    custom_preference=custom_preference,
                ),
                "deterministic-test-rubric",
            )
        assert client is not None
        try:
            return analyze_with_groq(
                phrase=phrase,
                commenter=commenter,
                client=client,
                model_name=active_model,
                target_persona=target_persona,
                ranking_priority=ranking_priority,
                custom_preference=custom_preference,
                region=region,
                post_focus=post_focus,
            )
        except RateLimitError as exc:
            time.sleep(min(5.0, _retry_delay_seconds(exc)))
            return analyze_with_groq(
                phrase=phrase,
                commenter=commenter,
                client=client,
                model_name=active_model,
                target_persona=target_persona,
                ranking_priority=ranking_priority,
                custom_preference=custom_preference,
                region=region,
                post_focus=post_focus,
            )

    model_lock = threading.Lock()
    current_model = used_model

    def _run_worker(c: DeduplicatedCommenter) -> tuple[CommenterAnalysis, str]:
        nonlocal current_model
        with model_lock:
            hint_model = current_model
        analysis, resolved_model = _analyze_one(c, hint_model)
        if resolved_model != hint_model:
            with model_lock:
                current_model = resolved_model
        return analysis, resolved_model

    if ai_mode == "groq_qwen" and len(commenters) > 1:
        max_workers = max(1, min(6, int(os.getenv("GROQ_MAX_CONCURRENCY", "4")), len(commenters)))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            analyzed_pairs = list(executor.map(_run_worker, commenters))
    else:
        analyzed_pairs = [_run_worker(c) for c in commenters]

    for commenter, (analysis, resolved_model) in zip(commenters, analyzed_pairs):
        used_model = resolved_model

        # Gate multi-post bonus so irrelevant spammers cannot outrank real school leaders.
        post_count = len(commenter.matched_posts)
        if post_count <= 1:
            raw_bonus = 0
        elif ranking_priority == "engagement":
            raw_bonus = 8 if post_count == 2 else 15
        else:
            raw_bonus = 5 if post_count == 2 else 10
        multi_post_bonus = raw_bonus if analysis.school_ecosystem_fit >= 15 else 0

        unique_indicators = list(dict.fromkeys(analysis.ecosystem_indicators))
        base_score = _weighted_rubric_score(
            analysis=analysis,
            multi_post_bonus=multi_post_bonus,
            ranking_priority=ranking_priority,
        )
        pref_delta = _preference_adjustment(
            commenter=commenter,
            analysis=analysis,
            unique_indicators=unique_indicators,
            phrase=phrase,
            target_persona=target_persona,
            custom_preference=custom_preference,
            region=region,
        )
        relevance_score = round(max(0.0, min(100.0, base_score + pref_delta)), 1)

        scored.append(
            RankedInfluencer(
                rank=0,
                commenter_id=commenter.id,
                name=commenter.name,
                profile_url=commenter.profile_url,
                current_role=analysis.current_role or commenter.current_role,
                organization=analysis.organization or commenter.organization,
                location=analysis.location or commenter.location,
                ecosystem_indicators=unique_indicators,
                school_ecosystem_fit=analysis.school_ecosystem_fit,
                authority_and_reach=analysis.authority_and_reach,
                engagement_intent=analysis.engagement_intent,
                multi_post_bonus=multi_post_bonus,
                relevance_score=relevance_score,
                confidence=analysis.confidence,
                match_explanation=analysis.match_explanation,
                commented_posts=commenter.matched_posts,
                data_origin=commenter.data_origin,
            )
        )

    scored.sort(
        key=lambda item: (
            -item.relevance_score,
            -item.school_ecosystem_fit,
            -item.authority_and_reach,
            -len(item.commented_posts),
            item.name.lower(),
        )
    )
    for idx, item in enumerate(scored, start=1):
        item.rank = idx

    return scored, used_model
