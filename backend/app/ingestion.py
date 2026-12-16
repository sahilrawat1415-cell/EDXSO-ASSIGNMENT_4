"""Compliant data ingestion for Stage 2 (Post Discovery) and Stage 3 (Commenter Extraction)."""

from __future__ import annotations

import csv
import io
import json
import math
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from tavily import TavilyClient

from .schemas import (
    DataMode,
    PhraseMatchType,
    PostFocus,
    RankingPriority,
    RawCommenterProfile,
    RegionCode,
    SuppliedCommentInput,
    SuppliedPostInput,
    TargetPersona,
)

DEFAULT_SNAPSHOT_PATH = Path(__file__).resolve().parent.parent / "data" / "k12_test_dataset.json"


def normalize_linkedin_url(url: str) -> str:
    """Canonicalize a LinkedIn URL for reliable deduplication and post matching."""
    cleaned = url.strip()
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    scheme = "https"
    netloc = parsed.netloc.lower().replace("in.linkedin.com", "www.linkedin.com")
    if netloc == "linkedin.com":
        netloc = "www.linkedin.com"
    path = parsed.path.rstrip("/")
    return f"{scheme}://{netloc}{path}" if netloc else cleaned.rstrip("/")


def _extract_activity_id(url: str) -> str | None:
    """Extract LinkedIn's 18-20 digit activity/ugcPost/share ID from a post URL."""
    match = re.search(r"(?:activity[-:]|ugcPost[-:]|share[-:])(\d{18,20})", url)
    return match.group(1) if match else None


def extract_linkedin_post_date(url: str) -> str | None:
    """Decode creation date (YYYY-MM-DD) from LinkedIn's 64-bit Snowflake activity/ugcPost ID."""
    activity_id = _extract_activity_id(url)
    if not activity_id:
        return None
    ts_ms = int(activity_id) >> 22
    try:
        dt = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
    except (OSError, OverflowError, ValueError):
        return None
    if not (2015 <= dt.year <= date.today().year + 1):
        return None
    return dt.strftime("%Y-%m-%d")


def _infer_author_from_result(title: str, url: str) -> str:
    """Best-effort author extraction from search result title or LinkedIn post slug."""
    posted_match = re.search(r"\|\s*([^|]+?)\s+posted on the topic", title, re.I)
    if posted_match:
        return posted_match.group(1).strip()
    if " on LinkedIn:" in title:
        return title.split(" on LinkedIn:", 1)[0].strip()
    if " | LinkedIn" in title:
        candidate = title.split(" | LinkedIn", 1)[0].strip()
        if " | " in candidate:
            return candidate.rsplit(" | ", 1)[-1].strip()
        if " - " in candidate:
            return candidate.split(" - ", 1)[0].strip()
    match = re.search(
        r"linkedin\.com/posts/([a-zA-Z0-9-]+?)(?:_|-(?:activity|ugcPost|share)-\d)",
        url,
    )
    if match:
        slug = match.group(1)
        if not slug.lower().startswith("activity"):
            return slug.replace("-", " ").title()
    return "LinkedIn Member"


def parse_supplied_comments_csv(csv_text: str) -> list[SuppliedCommentInput]:
    """Parse user-exported CSV comments into SuppliedCommentInput items."""
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    items: list[SuppliedCommentInput] = []
    for row in reader:
        post_url = (row.get("post_url") or row.get("postUrl") or "").strip()
        profile_url = (row.get("profile_url") or row.get("profileUrl") or "").strip()
        name = (row.get("commenter_name") or row.get("name") or "").strip()
        comment_text = (row.get("comment_text") or row.get("comment") or "").strip()
        if not (post_url and profile_url and name):
            continue
        items.append(
            SuppliedCommentInput(
                post_url=post_url,
                commenter_name=name,
                profile_url=profile_url,
                comment_text=comment_text or "(Comment text unavailable)",
                current_role=(row.get("current_role") or row.get("role") or "").strip() or None,
                organization=(row.get("organization") or row.get("company") or "").strip() or None,
                location=(row.get("location") or "").strip() or None,
                headline_or_bio=(row.get("headline_or_bio") or row.get("headline") or "").strip() or None,
                comment_date=(row.get("comment_date") or "").strip() or None,
            )
        )
    return items


_JOB_PATTERN = re.compile(
    r"(#hiring\b|#jobs?\b|#\w*jobs\b|/jobs/|we(?:'re| are) hiring\b|"
    r"looking (?:for|to hire)\b|job opening\b|apply now\b|"
    r"send (?:your )?(?:cv|resume)\b|mail me your cv\b|commission[- ]only\b|open role\b|vacancy\b)",
    re.IGNORECASE,
)

_AUTHORITY_TITLE_PATTERN = re.compile(
    r"\b(dr\.?|phd|ceo|founder|co-founder|principal|director|vp|vice president|"
    r"president|trustee|chairman|advisor|consultant|professor|head of)\b",
    re.IGNORECASE,
)

_COMMENT_BLOCK_PATTERN = re.compile(
    r"\[([^\]]+)\]\((https?://(?:[a-z]+\.)?linkedin\.com/in/[^)?\s]+)\?trk=public_post_(?:comment|reply)_actor-name\)\s*([^\n]*)\n"
    r"(?:\s*\* \[Report this comment\][^\n]*\n+)?"
    r"(.*?)"
    r"(?=\n\[(?:Like|Reply)\]\(https?://(?:[a-z]+\.)?linkedin\.com/signup/cold-join"
    r"|\n\[[^\]]+\]\(https?://(?:[a-z]+\.)?linkedin\.com/(?:in|company)/[^)?\s]+\?trk=public_post_(?:comment|reply)_actor-name\)"
    r"|\n\[See more comments\]"
    r"|\nTo view or add a comment|\Z)",
    re.S,
)

PERSONA_KEYWORDS: dict[str, tuple[str, ...]] = {
    "school_consultant_advisor": ("consultant", "advisor", "advising", "advisory", "auditor", "mentor", "coach"),
    "former_principal_or_leader": ("principal", "headmaster", "headmistress", "superintendent", "vice principal", "dean", "school leader"),
    "school_director_owner_trustee": ("director", "trustee", "owner", "chairman", "chairperson", "managing trustee", "board member"),
    "edu_entrepreneur_network_pro": ("founder", "co-founder", "edtech", "edu-entrepreneur", "entrepreneur", "ceo", "ecosystem", "network"),
    "multi_school_operator": ("schools", "campuses", "cluster", "trust", "group of schools", "district", "multi-school", "institutions"),
    "school_decision_maker_connector": ("principals", "decision-maker", "decision maker", "roundtable", "association", "connect", "procurement", "buyers"),
}


def _is_job_post(url: str, title: str, snippet: str) -> bool:
    """Detect LinkedIn hiring/job listings vs. topic discussion posts."""
    if "/jobs/" in url.lower():
        return True
    slug_match = re.search(r"linkedin\.com/posts/([^/?]+)", url.lower())
    if slug_match and any(tok in slug_match.group(1) for tok in ("jobs", "hiring", "career-search")):
        return True
    return bool(_JOB_PATTERN.search(f"{title} {snippet}"))


def _parse_int(raw: str | None) -> int | None:
    if not raw:
        return None
    digits = raw.replace(",", "").strip()
    return int(digits) if digits.isdigit() else None


def _parse_relative_date(text: str) -> str | None:
    """Convert LinkedIn relative time ('2 days ago', '1 week ago') to YYYY-MM-DD."""
    m = re.search(r"\b(\d+)\s+(hour|day|week|month)s?\s+ago\b", text, re.I)
    if not m:
        return None
    val = int(m.group(1))
    unit = m.group(2).lower()
    days = 0 if unit == "hour" else val if unit == "day" else val * 7 if unit == "week" else val * 30
    return (date.today() - timedelta(days=days)).isoformat()


def _extract_primary_section(raw_content: str) -> str:
    """Keep only the primary post/job content above LinkedIn's 'More Relevant Posts' feed."""
    for marker in ("## More Relevant Posts", "## Similar jobs"):
        idx = raw_content.find(marker)
        if idx != -1:
            return raw_content[:idx]
    return raw_content


def _extract_post_body_text(head: str) -> str:
    """Strip LinkedIn boilerplate lines to measure real post substance."""
    lines = []
    for line in head.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith(("Agree & Join LinkedIn", "By clicking Continue", "This title was summarized", "![]", "* [Report")):
            continue
        if "linkedin.com/signup/cold-join" in s or "trk=public_post_" in s:
            continue
        lines.append(s)
    return " ".join(lines)


def _parse_extracted_post(
    *,
    post_url: str,
    raw_content: str,
    title: str,
    fallback_snippet: str,
) -> dict:
    """Extract engagement metrics, company URL, body substance, and public comments from Tavily extract."""
    head = _extract_primary_section(raw_content)

    # Reactions & comments counts from LinkedIn social-action links
    react_match = re.search(
        r"(\d[\d,]*)\]\([^\)]*public_post_social-actions-reactions[^\)]*\)",
        head,
    )
    reactions_count = _parse_int(react_match.group(1)) if react_match else None

    comm_match = re.search(
        r"\[(\d[\d,]*)\s+Comments?\]\([^\)]*public_post_social-actions-comments[^\)]*\)",
        head,
        re.I,
    )
    if not comm_match:
        comm_match = re.search(r"\|\s*(\d[\d,]*)\s+comments?\b", title, re.I)
    comments_count = _parse_int(comm_match.group(1)) if comm_match else None

    # Followers on post/company header
    fol_match = re.search(r"\b(\d[\d,]*)\s+followers?\b", head[:3500], re.I)
    followers_count = _parse_int(fol_match.group(1)) if fol_match else None

    # Job listing details (company URL, company name, location, applicants, relative date)
    company_match = re.search(
        r"####\s+\[([^\]]+)\]\((https?://(?:[a-z]+\.)?linkedin\.com/company/[^)?\s]+)[^\)]*\)",
        head,
    )
    company_name = company_match.group(1).strip() if company_match else None
    company_url = normalize_linkedin_url(company_match.group(2)) if company_match else None

    loc_match = re.search(
        r"####\s+\[[^\]]+\]\([^\)]+\)\s+(.+?)\s+(?:\d+\s+(?:hour|day|week|month)s?\s+ago)\b",
        head[:3000],
        re.I,
    )
    job_location = loc_match.group(1).strip() if loc_match else None
    if not job_location and " — " in title and " | LinkedIn" in title:
        job_location = title.split(" | LinkedIn", 1)[0].split(" — ", 1)[1].strip()

    app_match = re.search(r"\b(\d[\d,]*)\s+applicants?\b", head[:3000], re.I)
    applicants_count = _parse_int(app_match.group(1)) if app_match else None
    if applicants_count is None and re.search(r"Be among the first \d+ applicants", head[:3000], re.I):
        applicants_count = 15

    rel_date = _parse_relative_date(head[:3000])

    # Real public comments visible before LinkedIn's sign-in gate
    extracted_comments: list[SuppliedCommentInput] = []
    comments_by_profile: dict[str, SuppliedCommentInput] = {}
    raw_comment_hits = 0
    for name, profile_url, comment_age, body in _COMMENT_BLOCK_PATTERN.findall(head):
        norm_profile = normalize_linkedin_url(profile_url)
        clean_body = " ".join(body.split())
        if not norm_profile or not clean_body:
            continue
        raw_comment_hits += 1
        if norm_profile in comments_by_profile:
            existing_comment = comments_by_profile[norm_profile]
            if clean_body not in existing_comment.comment_text:
                existing_comment.comment_text = f"{existing_comment.comment_text} | {clean_body}"
            continue
        item = SuppliedCommentInput(
            post_url=post_url,
            commenter_name=name.strip(),
            profile_url=norm_profile,
            comment_text=clean_body,
            comment_date=_parse_relative_date(comment_age) or comment_age.strip() or None,
        )
        comments_by_profile[norm_profile] = item
        extracted_comments.append(item)

    if extracted_comments and comments_count is None:
        comments_count = raw_comment_hits

    # Author fallback from extracted post header when URL slug is /posts/activity-...
    actor_match = re.search(
        r"\[([^\]]+)\]\(https?://[^\)]*trk=public_post_feed-actor-name[^\)]*\)",
        head[:2000],
    )
    if not actor_match:
        actor_match = re.search(
            r"Follow\s+\[([^\]]+)\]\(https?://(?:[a-z]+\.)?linkedin\.com/in/[^\)]*\)",
            head[:4000],
            re.I,
        )
    post_author = actor_match.group(1).strip() if actor_match else None

    body_text = _extract_post_body_text(head)
    snippet = body_text[:400] if len(body_text) >= 60 else fallback_snippet

    return {
        "reactions_count": reactions_count,
        "comments_count": comments_count,
        "raw_comment_count": raw_comment_hits,
        "followers_count": followers_count,
        "applicants_count": applicants_count,
        "company_name": company_name,
        "company_url": company_url,
        "post_author": post_author,
        "job_location": job_location,
        "rel_date": rel_date,
        "body_text": body_text,
        "snippet": snippet,
        "comments": extracted_comments,
    }


def _fetch_company_followers(client: TavilyClient, company_urls: list[str]) -> dict[str, int]:
    """Batch-fetch real LinkedIn follower counts for hiring companies via Tavily extract."""
    if not company_urls or not hasattr(client, "extract"):
        return {}
    unique_urls = list(dict.fromkeys(company_urls))[:8]
    try:
        ext = client.extract(urls=unique_urls)
    except Exception:
        return {}

    followers_map: dict[str, int] = {}
    for res in ext.get("results", []):
        norm = normalize_linkedin_url(res.get("url") or "")
        raw = res.get("raw_content") or ""
        m = re.search(r"\b(\d[\d,]*)\s+followers?\b", raw[:2500], re.I)
        if norm and m:
            val = _parse_int(m.group(1))
            if val is not None:
                followers_map[norm] = val
    return followers_map


def _enrich_commenter_profiles(
    client: TavilyClient,
    comments: list[SuppliedCommentInput],
) -> None:
    """Enrich extracted public commenters with real Headline, Role, and Location via Tavily extract."""
    if not comments or not hasattr(client, "extract"):
        return
    unique_urls = list(dict.fromkeys(c.profile_url for c in comments if c.profile_url))[:20]
    if not unique_urls:
        return
    try:
        ext = client.extract(urls=unique_urls)
    except Exception:
        return

    meta_by_url: dict[str, dict[str, str | None]] = {}
    for res in ext.get("results", []):
        norm = normalize_linkedin_url(res.get("url") or "")
        raw = res.get("raw_content") or ""
        if not norm or not raw:
            continue
        headline_m = re.search(r"\*\*Headline:\*\*\s*(.+)", raw)
        role_m = re.search(r"\*\*Current role:\*\*\s*(.+)", raw)
        loc_m = re.search(r"\*\*Location:\*\*\s*(.+)", raw)
        headline = headline_m.group(1).strip() if headline_m else None
        role = role_m.group(1).strip() if role_m else None
        location = loc_m.group(1).strip() if loc_m else None

        org = None
        if headline and " at " in headline:
            org = headline.split(" at ", 1)[1].split("|", 1)[0].strip() or None
        elif role and " at " in role:
            org = role.split(" at ", 1)[1].strip() or None

        meta_by_url[norm] = {
            "headline": headline,
            "role": role or (headline.split("|", 1)[0].strip() if headline else None),
            "org": org,
            "location": location,
        }

    for c in comments:
        meta = meta_by_url.get(normalize_linkedin_url(c.profile_url))
        if not meta:
            continue
        c.headline_or_bio = c.headline_or_bio or meta["headline"]
        c.current_role = c.current_role or meta["role"]
        c.organization = c.organization or meta["org"]
        c.location = c.location or meta["location"]


def _recency_points(published_date: str | None) -> float:
    if not published_date:
        return 4.0
    try:
        age_days = max(0, (date.today() - date.fromisoformat(published_date[:10])).days)
    except ValueError:
        return 4.0
    if age_days <= 30:
        return 20.0
    if age_days <= 60:
        return 16.0
    if age_days <= 90:
        return 12.0
    if age_days <= 180:
        return 7.0
    return 2.0


_INDIA_FOREIGN_SUBDOMAINS = (
    "uk.linkedin.com",
    "ca.linkedin.com",
    "au.linkedin.com",
    "ae.linkedin.com",
    "sg.linkedin.com",
)
_INDIA_FOREIGN_PATTERN = re.compile(
    r"(\bunited states\b|\busa\b|\bu\.s\.\b|\bnashville,\s*tn\b|\bmassachusetts\b|\bcalifornia\b|\btexas\b|\bnew york\b|\bunited kingdom\b|\blondon\b|\bcanada\b|\btoronto\b|\baustralia\b|\bsydney\b|\bdubai\b|\buae\b|\bsingapore\b)",
    re.I,
)

_INDIAN_CITY_SPECS: tuple[tuple[str, str, str], ...] = (
    ("india_bengaluru", "(Bengaluru OR Bangalore OR Karnataka)", r"\b(bengaluru|bangalore|karnataka)\b"),
    ("india_delhi_ncr", '("New Delhi" OR Delhi OR Gurugram OR Gurgaon OR Noida OR NCR)', r"\b(new delhi|delhi|gurugram|gurgaon|noida|ncr|faridabad|ghaziabad)\b"),
    ("india_mumbai", '(Mumbai OR "Navi Mumbai" OR Thane)', r"\b(mumbai|navi mumbai|thane|maharashtra)\b"),
    ("india_hyderabad", "(Hyderabad OR Telangana)", r"\b(hyderabad|secunderabad|telangana)\b"),
    ("india_pune", "(Pune OR Pimpri)", r"\b(pune|pimpri)\b"),
    ("india_chennai", '(Chennai OR "Tamil Nadu")', r"\b(chennai|tamil nadu)\b"),
    ("india_kolkata", '(Kolkata OR Calcutta OR "West Bengal")', r"\b(kolkata|calcutta|west bengal)\b"),
    ("india_ahmedabad", "(Ahmedabad OR Gandhinagar OR Gujarat)", r"\b(ahmedabad|gandhinagar|gujarat)\b"),
    ("india_jaipur", "(Jaipur OR Rajasthan)", r"\b(jaipur|rajasthan)\b"),
    ("india_kochi", "(Kochi OR Ernakulam OR Kerala)", r"\b(kochi|cochin|ernakulam|kerala)\b"),
    ("india_lucknow", '(Lucknow OR "Uttar Pradesh")', r"\b(lucknow|uttar pradesh)\b"),
    ("india_chandigarh", "(Chandigarh OR Mohali OR Panchkula)", r"\b(chandigarh|mohali|panchkula)\b"),
)

REGION_CONFIGS: dict[str, dict] = {
    "global": {
        "tavily_country": None,
        "query_terms": "",
        "preferred_subdomains": (),
        "foreign_subdomains": (),
        "positive": None,
        "foreign": None,
    },
    "united_states": {
        "tavily_country": "united states",
        "query_terms": '(USA OR "United States" OR US)',
        "preferred_subdomains": ("www.linkedin.com",),
        "foreign_subdomains": ("in.linkedin.com", "uk.linkedin.com", "ca.linkedin.com", "au.linkedin.com", "ae.linkedin.com", "sg.linkedin.com"),
        "positive": re.compile(
            r"(\bunited states\b|\busa\b|\bu\.s\.\b|,\s*[A-Z]{2}\b|\bcalifornia\b|\btexas\b|\bnew york\b|\bflorida\b|\bmassachusetts\b|\bwash(?:ington)?\b|\bindiana\b|\billinois\b)",
            re.I,
        ),
        "foreign": re.compile(
            r"\b(india|bengaluru|bangalore|mumbai|delhi|pune|hyderabad|chennai|kolkata|gurugram|noida|united kingdom|london|canada|toronto|australia|sydney|melbourne|dubai|uae|singapore)\b",
            re.I,
        ),
    },
    "india": {
        "tavily_country": "india",
        "query_terms": "(India OR Bengaluru OR Mumbai OR Delhi OR CBSE OR ICSE)",
        "preferred_subdomains": ("in.linkedin.com",),
        "foreign_subdomains": _INDIA_FOREIGN_SUBDOMAINS,
        "positive": re.compile(
            r"\b(india|bengaluru|bangalore|mumbai|new delhi|delhi|pune|hyderabad|chennai|kolkata|gurugram|noida|ahmedabad|jaipur|kochi|lucknow|chandigarh|cbse|icse|inr|lakh)\b",
            re.I,
        ),
        "foreign": _INDIA_FOREIGN_PATTERN,
    },
    "united_kingdom": {
        "tavily_country": "united kingdom",
        "query_terms": '(UK OR "United Kingdom" OR London OR England)',
        "preferred_subdomains": ("uk.linkedin.com",),
        "foreign_subdomains": ("in.linkedin.com", "ca.linkedin.com", "au.linkedin.com", "ae.linkedin.com", "sg.linkedin.com"),
        "positive": re.compile(r"\b(united kingdom|uk|london|england|scotland|manchester|birmingham|british)\b", re.I),
        "foreign": re.compile(r"\b(india|bengaluru|mumbai|delhi|united states|usa|canada|australia|dubai|singapore)\b", re.I),
    },
    "canada": {
        "tavily_country": "canada",
        "query_terms": "(Canada OR Toronto OR Ontario OR Vancouver)",
        "preferred_subdomains": ("ca.linkedin.com",),
        "foreign_subdomains": ("in.linkedin.com", "uk.linkedin.com", "au.linkedin.com", "ae.linkedin.com", "sg.linkedin.com"),
        "positive": re.compile(r"\b(canada|toronto|ontario|vancouver|montreal|alberta|calgary|ottawa)\b", re.I),
        "foreign": re.compile(r"\b(india|bengaluru|mumbai|united states|usa|united kingdom|london|australia|dubai|singapore)\b", re.I),
    },
    "australia": {
        "tavily_country": "australia",
        "query_terms": "(Australia OR Sydney OR Melbourne OR Brisbane)",
        "preferred_subdomains": ("au.linkedin.com",),
        "foreign_subdomains": ("in.linkedin.com", "uk.linkedin.com", "ca.linkedin.com", "ae.linkedin.com", "sg.linkedin.com"),
        "positive": re.compile(r"\b(australia|sydney|melbourne|brisbane|perth|victoria|nsw)\b", re.I),
        "foreign": re.compile(r"\b(india|bengaluru|mumbai|united states|usa|united kingdom|london|canada|dubai|singapore)\b", re.I),
    },
    "uae": {
        "tavily_country": "united arab emirates",
        "query_terms": '(UAE OR Dubai OR "Abu Dhabi")',
        "preferred_subdomains": ("ae.linkedin.com",),
        "foreign_subdomains": ("in.linkedin.com", "uk.linkedin.com", "ca.linkedin.com", "au.linkedin.com", "sg.linkedin.com"),
        "positive": re.compile(r"\b(uae|united arab emirates|dubai|abu dhabi|sharjah)\b", re.I),
        "foreign": re.compile(r"\b(india|bengaluru|mumbai|united states|usa|united kingdom|london|canada|australia|singapore)\b", re.I),
    },
    "singapore": {
        "tavily_country": "singapore",
        "query_terms": "(Singapore)",
        "preferred_subdomains": ("sg.linkedin.com",),
        "foreign_subdomains": ("in.linkedin.com", "uk.linkedin.com", "ca.linkedin.com", "au.linkedin.com", "ae.linkedin.com"),
        "positive": re.compile(r"\b(singapore)\b", re.I),
        "foreign": re.compile(r"\b(india|bengaluru|mumbai|united states|usa|united kingdom|london|canada|australia|dubai)\b", re.I),
    },
}

for _city_code, _city_query, _city_pos in _INDIAN_CITY_SPECS:
    REGION_CONFIGS[_city_code] = {
        "tavily_country": "india",
        "query_terms": _city_query,
        "preferred_subdomains": (),
        "foreign_subdomains": _INDIA_FOREIGN_SUBDOMAINS,
        "positive": re.compile(_city_pos, re.I),
        "foreign": _INDIA_FOREIGN_PATTERN,
    }


def _region_match_status(
    *,
    url: str,
    title: str,
    job_location: str | None,
    body_text: str,
    region: RegionCode,
) -> str:
    """Classify post/job alignment with requested country/region: 'match' | 'neutral' | 'mismatch'."""
    if region == "global":
        return "match"

    cfg = REGION_CONFIGS.get(region, REGION_CONFIGS["global"])
    netloc = urlparse(url).netloc.lower()
    if netloc in cfg["foreign_subdomains"]:
        return "mismatch"

    pos_re = cfg["positive"]
    for_re = cfg["foreign"]

    if job_location:
        if pos_re and pos_re.search(job_location):
            return "match"
        if for_re and for_re.search(job_location):
            return "mismatch"

    text_sample = f"{title} {body_text[:1500]}"
    has_pos = bool(pos_re and pos_re.search(text_sample))
    has_for = bool(for_re and for_re.search(text_sample))

    if has_pos or netloc in cfg["preferred_subdomains"]:
        return "match"
    if has_for:
        return "mismatch"
    return "neutral"


def _parse_job_title_meta(title: str) -> tuple[str | None, str | None]:
    """Extract (company_name, location) from LinkedIn job titles like 'Role at Company — India'."""
    clean = title.split(" | LinkedIn", 1)[0].strip()
    m = re.search(r"\bat\s+(.+?)(?:\s+[—-]\s+(.+))?$", clean)
    if not m:
        return None, None
    company = m.group(1).strip() or None
    location = m.group(2).strip() if m.group(2) else None
    return company, location


def _preference_text_hits(text: str, target_persona: TargetPersona, custom_preference: str) -> float:
    """Measure alignment between post/profile text and the user's persona/custom preference."""
    lower = text.lower()
    terms: list[str] = []
    if target_persona in PERSONA_KEYWORDS:
        terms.extend(PERSONA_KEYWORDS[target_persona])
    if custom_preference.strip():
        terms.extend(
            tok for tok in re.findall(r"[a-z0-9-]+", custom_preference.lower())
            if len(tok) >= 3 and tok not in {"and", "the", "for", "with", "who", "from", "into", "people", "roles"}
        )
    if not terms:
        return 0.0
    hits = sum(1 for tok in dict.fromkeys(terms) if tok in lower)
    return min(12.0, hits * 3.0)


def _score_candidate_post(
    *,
    post: SuppliedPostInput,
    body_text: str,
    title: str,
    job_like: bool,
    post_focus: PostFocus,
    region_status: str = "match",
    target_persona: TargetPersona = "all_ecosystem",
    ranking_priority: RankingPriority = "balanced",
    custom_preference: str = "",
) -> float:
    """Score candidate posts by real engagement, company/author credibility, preference fit, region, and recency."""
    recency = _recency_points(post.published_date)
    region_adj = 18.0 if region_status == "match" else (-40.0 if region_status == "mismatch" else 0.0)
    combined_text = f"{post.author} {title} {body_text[:1500]} " + " ".join(c.comment_text for c in post.comments)
    pref_pts = _preference_text_hits(combined_text, target_persona, custom_preference)

    if post_focus == "job" or (post_focus == "all" and job_like):
        followers = post.followers_count or 0
        follower_pts = min(55.0, round(math.log10(followers + 1) * 7.2, 1)) if followers > 0 else 5.0
        applicant_pts = min(25.0, (post.applicants_count or 0) * 0.4)
        spam_penalty = -25.0 if "commission-only" in f"{title} {body_text}".lower() else 0.0
        return round(max(0.0, follower_pts + applicant_pts + recency + region_adj + pref_pts + spam_penalty), 1)

    # Discussion post credibility: engagement + extractable commenters + substance + authority + preference + recency
    comments = post.comments_count or 0
    reactions = post.reactions_count or 0
    extracted_cnt = len(post.comments)

    engagement_weight = 1.4 if ranking_priority == "engagement" else 1.0
    engagement_pts = (min(25.0, comments * 1.2 + extracted_cnt * 3.5) + min(25.0, reactions * 0.25)) * engagement_weight
    extract_bonus = min(18.0, extracted_cnt * 4.5)

    body_len = len(body_text)
    substance_pts = -15.0 if body_len < 180 else (10.0 if body_len < 500 else 18.0)

    followers = post.followers_count or 0
    follower_pts = 8.0 if followers >= 5000 else (4.0 if followers >= 1000 else 0.0)
    authority_pts = (8.0 if ranking_priority == "authority" else 4.0) if _AUTHORITY_TITLE_PATTERN.search(f"{post.author} {title}") else 0.0

    return round(
        max(0.0, engagement_pts + extract_bonus + substance_pts + follower_pts + authority_pts + recency + region_adj + pref_pts),
        1,
    )


def _classify_phrase_match(phrase: str, text: str) -> PhraseMatchType:
    """Honest check: label 'exact' only when the searched phrase matches text directly."""
    clean_phrase = re.sub(r"\s+", " ", phrase.strip().lower())
    if not clean_phrase:
        return "related"
    haystack = re.sub(r"\s+", " ", text.lower())
    # Collapse letter-hyphen-digit tokens (e.g. "k-12" -> "k12") symmetrically
    norm_phrase = re.sub(r"[^a-z0-9]+", " ", re.sub(r"(?<=[a-z])-(?=\d)", "", clean_phrase)).strip()
    norm_haystack = re.sub(r"[^a-z0-9]+", " ", re.sub(r"(?<=[a-z])-(?=\d)", "", haystack)).strip()
    if clean_phrase in haystack or (norm_phrase and re.search(rf"\b{re.escape(norm_phrase)}\b", norm_haystack)):
        return "exact"
    return "related"


def _run_tavily_window(
    *,
    client: TavilyClient,
    phrase: str,
    max_posts: int,
    window_days: int,
    post_focus: PostFocus,
    region: RegionCode,
    target_persona: TargetPersona,
    ranking_priority: RankingPriority,
    custom_preference: str,
) -> tuple[list[SuppliedPostInput], list[SuppliedPostInput]]:
    """Run Tavily discovery + extract for one lookback window, returning (preferred_posts, ordered_top_posts)."""
    cutoff_date = (date.today() - timedelta(days=window_days)).isoformat()
    region_cfg = REGION_CONFIGS.get(region, REGION_CONFIGS["global"])
    region_terms = f" {region_cfg['query_terms']}" if region_cfg["query_terms"] else ""

    if post_focus == "job":
        query = (
            f'"{phrase}"{region_terms} (hiring OR job OR jobs OR role OR career) '
            "(site:linkedin.com/posts OR site:linkedin.com/feed/update OR site:linkedin.com/jobs)"
        )
    elif post_focus == "all":
        query = f'"{phrase}"{region_terms} (site:linkedin.com/posts OR site:linkedin.com/feed/update OR site:linkedin.com/jobs)'
    else:
        query = f'"{phrase}"{region_terms} (site:linkedin.com/posts OR site:linkedin.com/feed/update) -hiring -jobs'

    search_kwargs: dict = {
        "query": query,
        "search_depth": "advanced",
        "include_domains": ["linkedin.com"],
        "start_date": cutoff_date,
        "max_results": 20,
    }
    if region_cfg["tavily_country"]:
        search_kwargs["country"] = region_cfg["tavily_country"]

    response = client.search(**search_kwargs)
    raw_results = list(response.get("results", []))

    if post_focus == "discussion" and (len(phrase.split()) > 1 or bool(region_terms)):
        post_hits = [
            r for r in raw_results
            if "/posts/" in (r.get("url") or "") or "/feed/update/" in (r.get("url") or "")
        ]
        if len(post_hits) < 10:
            broad_kwargs = dict(search_kwargs)
            broad_kwargs["query"] = f"{phrase}{region_terms} (site:linkedin.com/posts OR site:linkedin.com/feed/update) -hiring -jobs"
            broad_resp = client.search(**broad_kwargs)
            raw_results.extend(broad_resp.get("results", []))

    if region.startswith("india_") and len(raw_results) < 5:
        india_terms = REGION_CONFIGS["india"]["query_terms"]
        india_query = (
            f"{phrase} {india_terms} (hiring OR job OR jobs OR role) (site:linkedin.com/posts OR site:linkedin.com/feed/update OR site:linkedin.com/jobs)"
            if post_focus == "job"
            else (
                f"{phrase} {india_terms} (site:linkedin.com/posts OR site:linkedin.com/feed/update OR site:linkedin.com/jobs)"
                if post_focus == "all"
                else f"{phrase} {india_terms} (site:linkedin.com/posts OR site:linkedin.com/feed/update) -hiring -jobs"
            )
        )
        raw_results.extend(
            client.search(
                query=india_query,
                search_depth="advanced",
                include_domains=["linkedin.com"],
                country="india",
                start_date=cutoff_date,
                max_results=15,
            ).get("results", [])
        )

    if region != "global" and len(raw_results) < 5:
        fallback_kwargs = {
            "query": (
                f"{phrase} (site:linkedin.com/posts OR site:linkedin.com/feed/update OR site:linkedin.com/jobs)"
                if post_focus != "discussion"
                else f"{phrase} (site:linkedin.com/posts OR site:linkedin.com/feed/update) -hiring -jobs"
            ),
            "search_depth": "advanced",
            "include_domains": ["linkedin.com"],
            "start_date": cutoff_date,
            "max_results": 15,
        }
        raw_results.extend(client.search(**fallback_kwargs).get("results", []))

    candidates: list[dict] = []
    seen_urls: set[str] = set()

    for item in raw_results:
        url = (item.get("url") or "").strip()
        norm_url = normalize_linkedin_url(url)
        if not norm_url or norm_url in seen_urls:
            continue

        is_post_url = "/posts/" in norm_url or "/feed/update/" in norm_url
        is_job_url = "/jobs/view/" in norm_url or "/jobs/" in norm_url
        if post_focus == "discussion" and not is_post_url:
            continue
        if post_focus in ("job", "all") and not (is_post_url or is_job_url):
            continue
        seen_urls.add(norm_url)

        raw_pub = (item.get("published_date") or "").strip()[:10]
        resolved_date = raw_pub if re.match(r"^\d{4}-\d{2}-\d{2}$", raw_pub) else extract_linkedin_post_date(url)

        if resolved_date and resolved_date < cutoff_date:
            continue

        title = (item.get("title") or "").strip()
        raw_content = (item.get("content") or "").strip()
        if not raw_content or raw_content.startswith("Agree & Join LinkedIn"):
            fallback_snippet = title[:400] if title else "Public LinkedIn post indexed by search."
        else:
            fallback_snippet = raw_content[:400]

        pre_job = _is_job_post(url, title, fallback_snippet)
        pre_reg = _region_match_status(url=url, title=title, job_location=None, body_text=fallback_snippet, region=region)
        pre_focus_ok = (
            (post_focus == "discussion" and not pre_job)
            or (post_focus == "job" and pre_job)
            or (post_focus == "all")
        )
        candidates.append(
            {
                "url": url,
                "title": title,
                "resolved_date": resolved_date,
                "fallback_snippet": fallback_snippet,
                "pre_priority": (1 if pre_focus_ok else 0, 1 if pre_reg == "match" else (0 if pre_reg == "neutral" else -1)),
            }
        )

    candidates.sort(key=lambda c: c["pre_priority"], reverse=True)

    extracted_by_url: dict[str, str] = {}
    dead_404_urls: set[str] = set()
    extract_targets = [c["url"] for c in candidates[:12]]
    if extract_targets and hasattr(client, "extract"):
        try:
            try:
                ext = client.extract(urls=extract_targets, extract_depth="advanced")
            except TypeError:
                ext = client.extract(urls=extract_targets)
            for er in ext.get("results", []):
                norm = normalize_linkedin_url(er.get("url") or "")
                if norm and er.get("raw_content"):
                    extracted_by_url[norm] = er["raw_content"]
            for fr in ext.get("failed_results", []):
                norm = normalize_linkedin_url(fr.get("url") or "")
                if norm and "404" in (fr.get("error") or "").lower():
                    dead_404_urls.add(norm)
        except Exception:
            extracted_by_url = {}

    parsed_rows: list[tuple[bool, str, str, SuppliedPostInput, str | None, bool]] = []
    company_urls_to_fetch: list[str] = []

    for c in candidates:
        norm = normalize_linkedin_url(c["url"])
        is_dead_404 = norm in dead_404_urls
        raw_page = extracted_by_url.get(norm)
        title_company, title_location = _parse_job_title_meta(c["title"])

        if raw_page:
            parsed = _parse_extracted_post(
                post_url=c["url"],
                raw_content=raw_page,
                title=c["title"],
                fallback_snippet=c["fallback_snippet"],
            )
        else:
            parsed = {
                "reactions_count": None,
                "comments_count": None,
                "raw_comment_count": 0,
                "followers_count": None,
                "applicants_count": None,
                "company_name": title_company,
                "company_url": None,
                "post_author": None,
                "job_location": title_location,
                "rel_date": None,
                "body_text": c["fallback_snippet"],
                "snippet": c["fallback_snippet"],
                "comments": [],
            }

        final_date = c["resolved_date"] or parsed["rel_date"]
        if final_date and final_date < cutoff_date:
            continue

        if parsed["company_url"]:
            company_urls_to_fetch.append(parsed["company_url"])

        resolved_company = parsed["company_name"] or title_company
        resolved_location = parsed["job_location"] or title_location
        inferred = _infer_author_from_result(c["title"], c["url"])
        author = resolved_company or (
            inferred if inferred != "LinkedIn Member" else (parsed.get("post_author") or inferred)
        )
        job_like = _is_job_post(c["url"], c["title"], parsed["body_text"])
        region_status = _region_match_status(
            url=c["url"],
            title=c["title"],
            job_location=resolved_location,
            body_text=parsed["body_text"],
            region=region,
        )
        phrase_match = _classify_phrase_match(phrase, f"{c['title']} {parsed['body_text']} {parsed['snippet']}")
        clean_post_url = norm if "/jobs/" in norm else c["url"]

        post = SuppliedPostInput(
            post_url=clean_post_url,
            author=author,
            published_date=final_date,
            snippet=parsed["snippet"],
            reactions_count=parsed["reactions_count"],
            comments_count=parsed["comments_count"],
            followers_count=parsed["followers_count"],
            applicants_count=parsed["applicants_count"],
            company_name=resolved_company,
            location=resolved_location,
            phrase_match=phrase_match,
            raw_comment_count=parsed.get("raw_comment_count", len(parsed["comments"])),
            comments=parsed["comments"],
        )
        parsed_rows.append((job_like, region_status, parsed["body_text"], post, parsed["company_url"], is_dead_404))

    company_followers = (
        _fetch_company_followers(client, company_urls_to_fetch)
        if post_focus in ("job", "all") and company_urls_to_fetch
        else {}
    )

    preferred: list[tuple[float, str, SuppliedPostInput]] = []
    fallback: list[tuple[float, str, SuppliedPostInput]] = []

    for idx, (job_like, region_status, body_text, post, company_url, is_dead_404) in enumerate(parsed_rows):
        if company_url and company_url in company_followers and not post.followers_count:
            post.followers_count = company_followers[company_url]

        credibility = _score_candidate_post(
            post=post,
            body_text=body_text,
            title=candidates[idx]["title"] if idx < len(candidates) else "",
            job_like=job_like,
            post_focus=post_focus,
            region_status=region_status,
            target_persona=target_persona,
            ranking_priority=ranking_priority,
            custom_preference=custom_preference,
        )
        if is_dead_404:
            credibility = max(0.0, credibility - 50.0)
        post.credibility_score = credibility
        date_key = post.published_date or "0000-00-00"

        matches_focus = (
            (post_focus == "discussion" and not job_like)
            or (post_focus == "job" and job_like)
            or (post_focus == "all")
        )
        is_preferred = matches_focus and region_status != "mismatch" and not is_dead_404
        if is_preferred:
            preferred.append((credibility, date_key, post))
        else:
            fallback.append((credibility, date_key, post))

    preferred.sort(key=lambda row: row[1], reverse=True)
    preferred.sort(key=lambda row: row[0], reverse=True)
    fallback.sort(key=lambda row: row[1], reverse=True)
    fallback.sort(key=lambda row: row[0], reverse=True)

    preferred_posts = [post for _, _, post in preferred]
    ordered = list(preferred_posts)
    if len(ordered) < max_posts:
        ordered.extend(post for _, _, post in fallback)

    return preferred_posts, ordered[:max_posts]


def discover_posts_with_window(
    phrase: str,
    max_posts: int = 5,
    max_age_days: int = 180,
    post_focus: PostFocus = "discussion",
    region: RegionCode = "global",
    target_persona: TargetPersona = "all_ecosystem",
    ranking_priority: RankingPriority = "balanced",
    custom_preference: str = "",
) -> tuple[list[SuppliedPostInput], str]:
    """Search the last 60 days first; widen up to max_age_days only if fewer than max_posts match."""
    api_key = os.getenv("TAVILY_API_KEY", "").strip()
    if not api_key or api_key.startswith("tvly_your_"):
        raise ValueError(
            "TAVILY_API_KEY is missing or still set to placeholder in backend/.env. "
            "Add your key or run in 'labeled_test_dataset' / 'supplied_only' mode."
        )

    client = TavilyClient(api_key=api_key)
    initial_window = min(60, max_age_days)
    preferred_initial, top_initial = _run_tavily_window(
        client=client,
        phrase=phrase,
        max_posts=max_posts,
        window_days=initial_window,
        post_focus=post_focus,
        region=region,
        target_persona=target_persona,
        ranking_priority=ranking_priority,
        custom_preference=custom_preference,
    )

    if max_age_days <= 60 or len(preferred_initial) >= max_posts:
        top_posts = top_initial
        window_used = f"Last {initial_window} days"
    else:
        _, top_widened = _run_tavily_window(
            client=client,
            phrase=phrase,
            max_posts=max_posts,
            window_days=max_age_days,
            post_focus=post_focus,
            region=region,
            target_persona=target_persona,
            ranking_priority=ranking_priority,
            custom_preference=custom_preference,
        )
        top_posts = top_widened if len(top_widened) >= len(top_initial) else top_initial
        window_used = f"Last 60 days (widened to {max_age_days} days; {len(preferred_initial)} in 60d)"

    all_extracted_comments = [comment for p in top_posts for comment in p.comments]
    if all_extracted_comments:
        _enrich_commenter_profiles(client, all_extracted_comments)

    return top_posts, window_used


def discover_posts_via_tavily(
    phrase: str,
    max_posts: int = 5,
    max_age_days: int = 180,
    post_focus: PostFocus = "discussion",
    region: RegionCode = "global",
    target_persona: TargetPersona = "all_ecosystem",
    ranking_priority: RankingPriority = "balanced",
    custom_preference: str = "",
) -> list[SuppliedPostInput]:
    """Discover recent high-credibility LinkedIn posts or high-follower company jobs via Tavily."""
    posts, _ = discover_posts_with_window(
        phrase=phrase,
        max_posts=max_posts,
        max_age_days=max_age_days,
        post_focus=post_focus,
        region=region,
        target_persona=target_persona,
        ranking_priority=ranking_priority,
        custom_preference=custom_preference,
    )
    return posts


def load_ingestion_data(
    *,
    phrase: str,
    data_mode: DataMode,
    max_posts: int,
    max_age_days: int = 180,
    post_focus: PostFocus = "discussion",
    region: RegionCode = "global",
    target_persona: TargetPersona = "all_ecosystem",
    ranking_priority: RankingPriority = "balanced",
    custom_preference: str = "",
    supplied_posts: list[SuppliedPostInput],
    supplied_comments: list[SuppliedCommentInput],
    snapshot_path: Path = DEFAULT_SNAPSHOT_PATH,
) -> tuple[list[SuppliedPostInput], list[RawCommenterProfile], str, str | None, str]:
    """
    Resolve posts (Stage 2) and raw commenter records (Stage 3) per selected data_mode.
    Returns: (posts, raw_comments, data_label, stage3_warning, search_window_used)
    """
    if data_mode == "labeled_test_dataset":
        payload = json.loads(snapshot_path.read_text(encoding="utf-8"))
        data_label = payload.get("dataset_label", "Clearly Labeled Test Dataset")
        posts: list[SuppliedPostInput] = []
        raw_comments: list[RawCommenterProfile] = []
        for raw_post in payload.get("posts", [])[:max_posts]:
            post_comments = raw_post.get("comments", [])
            post = SuppliedPostInput(
                post_url=raw_post["post_url"],
                author=raw_post["author"],
                published_date=raw_post.get("published_date"),
                snippet=raw_post["snippet"],
                reactions_count=raw_post.get("reactions_count"),
                comments_count=raw_post.get("comments_count"),
                raw_comment_count=len(post_comments),
                phrase_match=_classify_phrase_match(phrase, f"{raw_post['author']} {raw_post['snippet']}"),
            )
            posts.append(post)
            for c in post_comments:
                raw_comments.append(
                    RawCommenterProfile(
                        post_url=post.post_url,
                        commenter_name=c["commenter_name"],
                        profile_url=c["profile_url"],
                        comment_text=c["comment_text"],
                        current_role=c.get("current_role"),
                        organization=c.get("organization"),
                        location=c.get("location"),
                        headline_or_bio=c.get("headline_or_bio"),
                        comment_date=c.get("comment_date"),
                        data_origin="labeled_test_dataset",
                    )
                )
        return posts, raw_comments, data_label, None, "Offline labeled test fixture"

    if data_mode == "tavily_supplied":
        posts, search_window_used = discover_posts_with_window(
            phrase,
            max_posts=max_posts,
            max_age_days=max_age_days,
            post_focus=post_focus,
            region=region,
            target_persona=target_persona,
            ranking_priority=ranking_priority,
            custom_preference=custom_preference,
        )
        known_urls = {normalize_linkedin_url(p.post_url) for p in posts}
        for sp in supplied_posts:
            if len(posts) >= max_posts:
                break
            if normalize_linkedin_url(sp.post_url) not in known_urls:
                sp_copy = sp.model_copy()
                sp_copy.phrase_match = _classify_phrase_match(phrase, f"{sp.author} {sp.snippet}")
                posts.append(sp_copy)
                known_urls.add(normalize_linkedin_url(sp.post_url))

        raw_comments = _collect_supplied_comments(posts, supplied_comments, origin="tavily_extract_and_supplied")
        warning = None
        if not raw_comments:
            if post_focus == "job":
                warning = (
                    "Job listings discovered and ranked by company followers & applicant traction; "
                    "job listing pages do not carry public comment threads unless social hiring posts are attached."
                )
            else:
                warning = (
                    "Tavily discovered live public LinkedIn posts, but LinkedIn rendered 0 public comments before login on these posts. "
                    "Attach exported comments (JSON/CSV) to extract and rank additional commenters."
                )
        return posts, raw_comments, "Tavily Live Post Search & Public Extract", warning, search_window_used

    # supplied_only mode
    posts = [
        sp.model_copy(
            update={"phrase_match": _classify_phrase_match(phrase, f"{sp.author} {sp.snippet}")}
        )
        for sp in supplied_posts[:max_posts]
    ]
    if not posts and supplied_comments:
        seen: set[str] = set()
        for c in supplied_comments:
            norm = normalize_linkedin_url(c.post_url)
            if norm and norm not in seen:
                seen.add(norm)
                posts.append(
                    SuppliedPostInput(
                        post_url=c.post_url,
                        author="User-Supplied Post",
                        snippet=f'User-supplied post for phrase "{phrase}"',
                        phrase_match="related",
                    )
                )
            if len(posts) >= max_posts:
                break

    raw_comments = _collect_supplied_comments(posts, supplied_comments, origin="user_supplied")
    warning = None
    if not posts:
        warning = "No supplied posts provided."
    elif not raw_comments:
        warning = "Supplied posts loaded, but no comments were attached for extraction."
    return posts, raw_comments, "User-Supplied Post URLs & Exported Comments", warning, "User-supplied posts"


def _collect_supplied_comments(
    posts: list[SuppliedPostInput],
    supplied_comments: list[SuppliedCommentInput],
    *,
    origin: str,
) -> list[RawCommenterProfile]:
    """Combine inline post comments and top-level supplied comments matched to active posts."""
    post_url_map = {normalize_linkedin_url(p.post_url): p.post_url for p in posts}
    post_activity_map = {
        act_id: p.post_url
        for p in posts
        if (act_id := _extract_activity_id(p.post_url)) is not None
    }
    collected: list[RawCommenterProfile] = []

    for post in posts:
        for c in post.comments:
            collected.append(
                RawCommenterProfile(
                    post_url=post.post_url,
                    commenter_name=c.commenter_name,
                    profile_url=c.profile_url,
                    comment_text=c.comment_text,
                    current_role=c.current_role,
                    organization=c.organization,
                    location=c.location,
                    headline_or_bio=c.headline_or_bio,
                    comment_date=c.comment_date,
                    data_origin=origin,
                )
            )

    for c in supplied_comments:
        matched_post_url = post_url_map.get(normalize_linkedin_url(c.post_url))
        if not matched_post_url:
            act_id = _extract_activity_id(c.post_url)
            if act_id:
                matched_post_url = post_activity_map.get(act_id)
        if not matched_post_url:
            continue
        collected.append(
            RawCommenterProfile(
                post_url=matched_post_url,
                commenter_name=c.commenter_name,
                profile_url=c.profile_url,
                comment_text=c.comment_text,
                current_role=c.current_role,
                organization=c.organization,
                location=c.location,
                headline_or_bio=c.headline_or_bio,
                comment_date=c.comment_date,
                data_origin=origin,
            )
        )

    return collected
