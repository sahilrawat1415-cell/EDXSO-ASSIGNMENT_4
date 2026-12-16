/**
 * Builds the 6-8 minute narrated 1080p walkthrough video for the EDXSO
 * LinkedIn School Influencer Discovery Tool using:
 *   1. Real live UI PNG captures from Chrome DevTools (or pre-captured PNGs)
 *   2. Genesis-styled 1920x1080 HTML presentation slides rendered via Chrome
 *   3. ElevenLabs TTS (`eleven_v4`, George voice `JBFqnCBsd6RMkjVDRZzb`)
 *   4. FFmpeg H.264 + AAC assembly synced exactly to measured chapter durations
 *
 * Requires ELEVENLABS_API_KEY (or active `elevenlabs auth` credential) and ffmpeg.
 */

import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";

const ROOT = path.resolve(import.meta.dirname, "..");
const TEMP_BASE = path.join(os.tmpdir(), "edxso_video_build");
const CAPTURES_DIR = path.join(TEMP_BASE, "captures");
const SLIDES_DIR = path.join(TEMP_BASE, "slides");
const AUDIO_DIR = path.join(TEMP_BASE, "audio");
const CLIPS_DIR = path.join(TEMP_BASE, "clips");
const OUT_MP4 = path.join(ROOT, "demo_video", "edxso_walkthrough.mp4");

const CHROME_PATH = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const VOICE_ID = "JBFqnCBsd6RMkjVDRZzb"; // George (narrative)
const MODEL_ID = "eleven_v4";
const VOICE_PARAMS = JSON.stringify({
  voice_settings: { stability: 0.7, similarity_boost: 0.5 },
});

for (const dir of [CAPTURES_DIR, SLIDES_DIR, AUDIO_DIR, CLIPS_DIR, path.dirname(OUT_MP4)]) {
  fs.mkdirSync(dir, { recursive: true });
}

const SLIDE_CSS = `
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    width: 1920px; height: 1080px; overflow: hidden;
    background: #FAFAFA; color: #0A0A0A;
    font-family: 'Segoe UI', 'Plus Jakarta Sans', system-ui, sans-serif;
    display: flex; flex-direction: column; justify-content: space-between;
    padding: 64px 88px 54px;
  }
  .mono { font-family: 'Cascadia Mono', 'JetBrains Mono', Consolas, monospace; }
  .topbar {
    display: flex; align-items: center; justify-content: space-between;
    border-bottom: 1px solid #E8E8EC; padding-bottom: 20px;
  }
  .brand { display: flex; align-items: center; gap: 16px; }
  .brand-mark { font-weight: 800; font-size: 24px; letter-spacing: -0.02em; }
  .pill {
    display: inline-flex; align-items: center; padding: 7px 14px;
    border-radius: 999px; font-size: 15px; font-weight: 600;
    background: #F4F4F6; border: 1px solid #E8E8EC; color: #6B6B6B;
  }
  .pill-indigo { background: #4F46E5; color: #FFFFFF; border-color: #4F46E5; }
  .pill-emerald { background: #DCFCE7; color: #166534; border-color: #86EFAC; }
  .pill-amber { background: #FEF3C7; color: #92400E; border-color: #FCD34D; }
  .overline {
    font-size: 14px; font-weight: 700; letter-spacing: 0.08em;
    text-transform: uppercase; color: #4F46E5; margin-bottom: 12px;
  }
  h1 {
    font-size: 64px; font-weight: 800; line-height: 1.08;
    letter-spacing: -0.03em; color: #0A0A0A; margin-bottom: 20px;
  }
  h2 {
    font-size: 46px; font-weight: 800; line-height: 1.12;
    letter-spacing: -0.025em; color: #0A0A0A; margin-bottom: 14px;
  }
  .lead {
    font-size: 25px; line-height: 1.5; color: #6B6B6B; max-width: 1380px;
  }
  .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 28px; }
  .grid-3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 24px; }
  .grid-4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 20px; }
  .card {
    background: #FFFFFF; border: 1px solid #E8E8EC; border-radius: 16px;
    padding: 28px 30px; box-shadow: 0 2px 10px rgba(0,0,0,0.03);
  }
  .card-title { font-size: 23px; font-weight: 700; color: #0A0A0A; margin-bottom: 10px; }
  .card-body { font-size: 19px; line-height: 1.55; color: #52525B; }
  .code-box {
    background: #0F172A; color: #E2E8F0; border-radius: 14px;
    padding: 24px 28px; font-size: 18px; line-height: 1.55; white-space: pre-wrap;
  }
  .table { width: 100%; border-collapse: collapse; background: #FFFFFF; border: 1px solid #E8E8EC; border-radius: 14px; overflow: hidden; }
  .table th { background: #F4F4F6; text-align: left; padding: 15px 20px; font-size: 16px; font-weight: 700; color: #0A0A0A; border-bottom: 1px solid #E8E8EC; }
  .table td { padding: 15px 20px; font-size: 18px; color: #3F3F46; border-bottom: 1px solid #E8E8EC; vertical-align: top; }
  .footer {
    display: flex; justify-content: space-between; align-items: center;
    border-top: 1px solid #E8E8EC; padding-top: 16px; font-size: 16px; color: #6B6B6B;
  }
  .stage-num { font-size: 14px; font-weight: 700; color: #4F46E5; margin-bottom: 6px; }
`;

function wrapSlide(chapterLabel, footerRight, bodyHtml) {
  return `<!doctype html>
<html><head><meta charset="utf-8"><style>${SLIDE_CSS}</style></head>
<body>
  <div class="topbar">
    <div class="brand">
      <span class="brand-mark">EDXSO</span>
      <span class="pill">LinkedIn School Influencer Discovery</span>
    </div>
    <span class="pill pill-indigo">${chapterLabel}</span>
  </div>
  <main style="flex:1; display:flex; flex-direction:column; justify-content:center; padding: 20px 0;">
    ${bodyHtml}
  </main>
  <div class="footer">
    <span>EDXSO Assignment 4 · Architecture & Live Walkthrough</span>
    <span class="mono">${footerRight}</span>
  </div>
</body></html>`;
}

const SLIDES = {
  slide_01_title: wrapSlide(
    "01 · Assignment Overview",
    "edxso-linkedin-discovery-inky.vercel.app",
    `
      <div class="overline">AI-Powered K-12 Ecosystem Discovery</div>
      <h1>Find school-ecosystem decision-makers from LinkedIn conversations.</h1>
      <p class="lead" style="margin-bottom: 38px;">
        Built for EDXSO to turn a single topic phrase into a prioritized outreach list of K-12 consultants, retired principals, school owners, and multi-school trustees — with complete post-to-commenter traceability and strict LinkedIn compliance.
      </p>
      <div class="grid-3">
        <div class="card">
          <div class="stage-num mono">STAGES 01 – 02</div>
          <div class="card-title">Topic-First Post Discovery</div>
          <div class="card-body">Starts from a single search phrase, surfaces 5 recent public posts or jobs, prioritizes the last 60 days, and labels exact vs related matches.</div>
        </div>
        <div class="card">
          <div class="stage-num mono">STAGE 03</div>
          <div class="card-title">Compliant Extraction & Dedup</div>
          <div class="card-body">Extracts public commenters without scraping auth walls, tracks captured vs visible counts, imports user CSVs, and deduplicates across posts.</div>
        </div>
        <div class="card">
          <div class="stage-num mono">STAGES 04 – 06</div>
          <div class="card-title">Semantic AI Ranking & Export</div>
          <div class="card-body">Uses Groq Qwen structured outputs and preference-aware scoring to explain why each commenter fits, exporting traceable CSV and JSON.</div>
        </div>
      </div>
    `
  ),

  slide_02_architecture: wrapSlide(
    "02 · System Architecture",
    "Vercel Services · Next.js 15 + FastAPI + SQLite",
    `
      <div class="overline">Full-Stack Production Design</div>
      <h2>One unified pipeline driving Web UI, REST API, and Typer CLI</h2>
      <p class="lead" style="margin-bottom: 30px;">
        Frontend and backend live together in a single repository and deploy seamlessly through Vercel Services while sharing deterministic Pydantic v2 contracts.
      </p>
      <div class="grid-2" style="margin-bottom: 24px;">
        <div class="card">
          <div class="stage-num mono">FRONTEND · frontend/</div>
          <div class="card-title">Next.js 15 App Router + Genesis UI</div>
          <div class="card-body">Single-screen editorial layout built from <span class="mono">genesis-DESIGN.md</span> with WCAG-checked contrast, ⌘K phrase search, regional city selectors, CSV/JSON upload drawer, and instant export controls.</div>
        </div>
        <div class="card">
          <div class="stage-num mono">BACKEND · backend/app/</div>
          <div class="card-title">FastAPI + Typer CLI + Pydantic v2</div>
          <div class="card-body"><span class="mono">pipeline.py</span> runs the exact same 6 stages for web requests and CLI runs. <span class="mono">ingestion.py</span> handles Tavily + CSVs, while <span class="mono">ai.py</span> enforces strict JSON-schema scoring.</div>
        </div>
      </div>
      <div class="grid-3">
        <div class="card">
          <div class="card-title">Discovery: Tavily Search & Extract</div>
          <div class="card-body">Queries publicly indexed LinkedIn content over HTTPS using advanced extraction depth—never automating logged-in browsers.</div>
        </div>
        <div class="card">
          <div class="card-title">Reasoning: Groq Qwen LLM</div>
          <div class="card-body">Primary model <span class="mono">qwen/qwen3.8-27b</span> with automatic <span class="mono">gpt-oss-20b/120b</span> fallback and an offline <span class="mono">deterministic_test</span> rubric.</div>
        </div>
        <div class="card">
          <div class="card-title">Persistence: SQLite Relational Store</div>
          <div class="card-body">Normalized <span class="mono">runs</span>, <span class="mono">posts</span>, <span class="mono">commenters</span>, <span class="mono">post_commenters</span>, and <span class="mono">analyses</span> tables (<span class="mono">discovery.db</span> locally; <span class="mono">/tmp/discovery.db</span> on Vercel).</div>
        </div>
      </div>
    `
  ),

  slide_03_discovery_recency: wrapSlide(
    "05 · Stage 2 Discovery & Honesty",
    "backend/app/ingestion.py · _run_tavily_window & _classify_phrase_match",
    `
      <div class="overline">Recency, Regional Routing & Honest Matching</div>
      <h2>How Stage 2 selects the 5 strongest LinkedIn posts</h2>
      <p class="lead" style="margin-bottom: 28px;">
        Instead of returning stale or off-topic links, every live Tavily candidate passes two-stage recency filtering, phrase verification, and substantive quality scoring.
      </p>
      <div class="grid-2">
        <div class="card">
          <div class="card-title">1. Two-Pass Recency Window</div>
          <div class="card-body" style="margin-bottom: 14px;">
            Searches the <strong>last 60 days first</strong>. Only if fewer than 5 usable posts match does it widen up to <span class="mono">max_age_days</span> (90 or 180 days), recording <span class="mono">search_window_used</span>.
          </div>
          <div class="card-title">2. Honest Date & Phrase Labels</div>
          <div class="card-body">
            Resolved post dates display verbatim—if unavailable, they show <span class="mono">unknown</span> rather than guessing. Each post is tagged <span class="mono">exact</span> (including hyphen forms like K-12 and K12) or <span class="mono">related</span>.
          </div>
        </div>
        <div class="card">
          <div class="card-title">3. Regional & Focus Awareness</div>
          <div class="card-body" style="margin-bottom: 14px;">
            Supports <strong>8 global markets</strong> plus <strong>12 Indian cities</strong> (<span class="mono">india_bengaluru</span>, <span class="mono">india_delhi_ncr</span>, etc.) using a <span class="mono">City -> India -> Global</span> step-down query builder.
          </div>
          <div class="card-title">4. Quality & Discussion Focus</div>
          <div class="card-body">
            Ranks posts by substance, reactions, comments, and company followers. <strong>Post Discussion</strong> is recommended for influencer extraction because job pages host no commenter threads.
          </div>
        </div>
      </div>
    `
  ),

  slide_04_data_limitation: wrapSlide(
    "07 · Data Access Boundary",
    "Compliance · Coverage Counts · Sample Isolation",
    `
      <div class="overline">Honest Platform Constraints & Human-in-the-Loop Workflow</div>
      <h2>The LinkedIn data access limitation — and how we handle it cleanly</h2>
      <div class="grid-2" style="margin-top: 18px;">
        <div class="card" style="border-left: 5px solid #D97706;">
          <div class="card-title">What LinkedIn Blocks</div>
          <div class="card-body" style="margin-bottom: 14px;">
            LinkedIn provides no open public API for arbitrary phrase search or full comment threads, returning <em>"To view or add a comment, sign in"</em> to unauthenticated requests.
          </div>
          <div class="card-body">
            Our tool strictly refuses to bypass login walls, solve CAPTCHAs, inject session cookies, or scrape rate-limited endpoints.
          </div>
        </div>
        <div class="card" style="border-left: 5px solid #4F46E5;">
          <div class="card-title">What Our Compliant Pipeline Does</div>
          <div class="card-body" style="margin-bottom: 12px;">
            <strong>1. Public Preview Extraction:</strong> Tavily extracts visible top comments plus author/role details and counts <span class="mono">raw_comment_count</span> before deduplication.
          </div>
          <div class="card-body" style="margin-bottom: 12px;">
            <strong>2. Transparent Coverage:</strong> Every post card shows <span class="mono">captured X of Y comments</span> so missed behind-login replies are never hidden.
          </div>
          <div class="card-body">
            <strong>3. Complete Manual Import & Data Hygiene:</strong> Operators import full visible threads via CSV/JSON (<span class="mono">--comments-file</span>), while synthetic fixtures stay isolated in <span class="mono">labeled_test_dataset</span> and <span class="mono">supplied_only</span>.
          </div>
        </div>
      </div>
    `
  ),

  slide_05_ai_ranking: wrapSlide(
    "11 · Stages 4–5 AI Analysis & Ranking",
    "backend/app/ai.py · Groq Qwen Structured JSON Schema",
    `
      <div class="overline">Semantic Relevance vs Brittle Keyword Matching</div>
      <h2>Anchored 100-point rubric adapted live to user preferences</h2>
      <div class="grid-2" style="margin-top: 16px;">
        <div>
          <div class="card" style="margin-bottom: 20px;">
            <div class="card-title">Why Semantic LLM Scoring Wins</div>
            <div class="card-body">
              An Enterprise CRM SDR commenting <em>"Great B2B sales advice!"</em> shares keywords with <strong>"K12 B2B Sales"</strong>, yet Groq Qwen scores them <strong>4/40 Fit</strong> because they sit outside K-12 education—while a former principal advising 16 schools scores <strong>40/40 Fit</strong>.
            </div>
          </div>
          <div class="card">
            <div class="card-title">Dynamic Preference Formula</div>
            <div class="code-box mono" style="font-size: 16px; padding: 18px;">Base = weight(Fit[0-40], Auth[0-30], Intent[0-30]) * 0.90
Bonus = +5 (2 posts) or +10 (3+ posts) if Fit >= 15
PrefDelta = TargetPersona(+10/-8) + Custom(+10) + Region(+10/-8)
Final = clamp(round(Base + Bonus + PrefDelta, 1), 0, 100)</div>
          </div>
        </div>
        <div class="card">
          <div class="card-title">Structured Schema & 6 Ecosystem Roles</div>
          <div class="card-body" style="margin-bottom: 16px;">
            Every LLM call uses strict <span class="mono">json_schema</span> enforcement (<span class="mono">reasoning_effort="none"</span> on Qwen, automatic <span class="mono">gpt-oss</span> fallback) returning only verified evidence:
          </div>
          <div style="display:flex; flex-wrap:wrap; gap:10px; margin-bottom: 20px;">
            <span class="pill">School Consultant / Advisor</span>
            <span class="pill">Former Principal / Leader</span>
            <span class="pill">Director / Owner / Trustee</span>
            <span class="pill">Edu-Entrepreneur / Network</span>
            <span class="pill">Multi-School Operator</span>
            <span class="pill">Decision-Maker Connector</span>
          </div>
          <div class="card-body">
            Missing profile fields stay <span class="mono">null</span> -> rendered honestly as <strong>"not available"</strong>, and every output stores <span class="mono">ai_mode</span> + <span class="mono">model_name</span>.
          </div>
        </div>
      </div>
    `
  ),

  slide_06_csv_cli: wrapSlide(
    "13 · Exports & CLI Traceability",
    "sample_output/sample_k12_results.csv · python -m app.cli",
    `
      <div class="overline">Stage 6 · Traceable Outreach Exports & Headless CLI</div>
      <h2>Full post-to-commenter lineage in CSV, JSON, and Terminal</h2>
      <div class="card" style="margin-bottom: 22px; padding: 16px;">
        <table class="table">
          <thead>
            <tr>
              <th>Rank & Profile</th>
              <th>Role / Org / Location</th>
              <th>Score Breakdown</th>
              <th>Matched Posts & Snippets</th>
              <th>Provenance</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td><strong>#1 Sample Profile 01</strong><br><span class="mono" style="font-size:14px;">/in/sample-profile-01-advisor</span></td>
              <td>Independent School Advisor<br>Sample K12 Advisory · Bengaluru</td>
              <td><strong>97.0</strong> (Fit 40, Auth 26, Intent 29, +10 multi)</td>
              <td><strong>3 posts</strong>: sample-k12-host-01, 02, 05 + quoted comments</td>
              <td class="mono" style="font-size:14px;">deterministic_test<br>labeled_test_dataset</td>
            </tr>
            <tr>
              <td><strong>#10 Sample Profile 06</strong><br><span class="mono" style="font-size:14px;">/in/sample-profile-06-minimal</span></td>
              <td>Role: <strong>not available</strong><br>Org: <strong>not available</strong> · Loc: <strong>not available</strong></td>
              <td><strong>29.4</strong> (Fit 4, Auth 14, Intent 13)</td>
              <td><strong>1 post</strong>: "Interested, please DM details."</td>
              <td class="mono" style="font-size:14px;">deterministic_test<br>labeled_test_dataset</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="code-box mono"># Live regional discovery (Bengaluru + Former Principals + Groq Qwen)
uv run python -m app.cli run "K12 EdTech" --mode tavily_supplied --post-focus discussion --region india_bengaluru --target-persona former_principal_or_leader --ai-mode groq_qwen

# Compliant manual CSV verification (offline, never mixed with live Tavily runs)
uv run python -m app.cli run "K12 B2B Sales" --mode supplied_only --comments-file data\\sample_supplied_comments.csv --ai-mode deterministic_test</div>
    `
  ),

  slide_07_testing_summary: wrapSlide(
    "14 · Verification, Privacy & Wrap-Up",
    "15/15 pytest · Next.js 15 Build · Privacy & Ephemeral Vercel Caveat",
    `
      <div class="overline">Production Quality & Architectural Safeguards</div>
      <h2>Verified end-to-end with strict privacy & transparent limits</h2>
      <div class="grid-2" style="margin-top: 18px; margin-bottom: 22px;">
        <div class="card">
          <div class="card-title">Automated Verification & UI Polish</div>
          <div class="card-body">
            • <strong>15/15 passing pytest tests</strong> covering URL normalization, dedup, traceability, 60-day fallback, phrase match classification, region/city ranking, and preference scoring.<br><br>
            • Clean <strong>Next.js 15 production build</strong> with WCAG contrast updates (<span class="mono">#6B6B6B</span> metadata text, <span class="mono">#4F46E5</span> accessible buttons) preserving <span class="mono">genesis-DESIGN.md</span>.
          </div>
        </div>
        <div class="card">
          <div class="card-title">Privacy, Data Hygiene & Vercel Caveat</div>
          <div class="card-body">
            • No private emails, phone numbers, or cookies stored; <strong>Delete Run</strong> cascades cleanly and 30-day retention runs on startup.<br><br>
            • <strong>GitHub Hygiene:</strong> Zero real profiles in GitHub (<span class="mono">sample_output/</span> uses synthetic sample data). On Vercel, SQLite runs in ephemeral <span class="mono">/tmp/discovery.db</span>; a multi-user deployment would swap to managed Postgres.
          </div>
        </div>
      </div>
      <div class="card" style="display:flex; justify-content:space-between; align-items:center; background:#EEF2FF; border-color:#C7D2FE;">
        <div>
          <div class="card-title" style="margin-bottom:4px;">Live Deployment & Documentation</div>
          <div class="card-body" style="color:#3730A3;">Explore the live tool, CLI runner, full Technical Note, and sample exports in the repository.</div>
        </div>
        <div class="mono" style="text-align:right; font-size:18px; color:#312E81; font-weight:700;">
          edxso-linkedin-discovery-inky.vercel.app<br>
          github.com/sahilrawat1415-cell/EDXSO-ASSIGNMENT_4
        </div>
      </div>
    `
  ),
};

const CHAPTERS = [
  {
    id: "01_intro",
    visual: { type: "slide", key: "slide_01_title" },
    badge: "01 / 14 · Overview & Goal",
    text: "Welcome to the complete walkthrough of the EDXSO LinkedIn School Influencer Discovery Tool. The assignment starts with a practical B2B discovery problem: rather than cold-messaging generic contact lists, how can an outreach team begin with a single search phrase such as K12 B2B Sales, locate five recent and relevant LinkedIn posts, extract and deduplicate every commenter cleanly, and rank the authentic school-ecosystem decision-makers active inside those discussions—all with end-to-end post traceability and strict compliance with LinkedIn's platform rules?"
  },
  {
    id: "02_architecture",
    visual: { type: "slide", key: "slide_02_architecture" },
    badge: "02 / 14 · System Architecture",
    text: "From an architecture standpoint, the application synchronizes both the interactive web interface and headless CLI around one shared six-stage Python pipeline. The frontend uses Next.js 15 following the Genesis design system, proxying API calls cleanly to a FastAPI backend alongside a matching Typer CLI backed by shared Pydantic v2 schemas. Live public post discovery runs through Tavily Search and Extract, semantic profile scoring runs on Groq Qwen three-point-eight twenty-seven-B with automatic gpt-oss fallback, and normalized records store in relational SQLite—deployed together as a single Vercel Services project."
  },
  {
    id: "03_ui_landing",
    visual: { type: "capture", file: "ui_01_landing.png" },
    badge: "03 / 14 · Stage 1 UI Input",
    text: "Let's walk through the live deployed application at edxso-linkedin-discovery-inky.vercel.app. At the top of the single-screen workspace sits our Stage 1 command-K search bar pre-populated with K12 B2B Sales alongside quick topic presets. Directly below, operators can switch cleanly across three explicit data sources—Tavily Live Posts, Labeled Test Dataset, or Supplied CSVs—select Groq Qwen LLM or an offline deterministic rubric, and dynamically target specific decision-maker roles, ranking weights, or custom audience prompts."
  },
  {
    id: "04_ui_regions_modes",
    visual: { type: "capture", file: "ui_02_live_modes.png" },
    badge: "04 / 14 · Focus & Regional Targeting",
    text: "Switching into live Tavily mode reveals three practical controls engineered to filter out stale or off-target results. First, the post recency window enforces a strict cap of one, three, or six months. Second, operators choose between Post Discussions, Job and Hiring listings, or Both—with Post Discussion recommended for influencer outreach demos because job pages do not host commenter threads. Third, the Country and Region selector covers eight global markets plus twelve Indian city presets like Bengaluru, Delhi NCR, and Mumbai."
  },
  {
    id: "05_stage2_logic",
    visual: { type: "slide", key: "slide_03_discovery_recency" },
    badge: "05 / 14 · Stage 2 Discovery Rules",
    text: "Under the hood in ingestion dot py, Stage 2 prevents both stale results and misleading match labels. Live Tavily queries execute in two passes: first searching the last sixty days, and widening to the configured maximum age only if fewer than five usable posts match—always reporting the exact search window used. Each candidate passes through classify phrase match, tagging direct phrase matches, including hyphenated K-12 variants, as exact phrase, and broader topical matches as related, while resolved dates display unknown whenever timestamps are absent."
  },
  {
    id: "06_live_tavily_run",
    visual: { type: "capture", file: "ui_07_live_tavily.png" },
    badge: "06 / 14 · Live Tavily Production Run",
    text: "Here is an actual live discovery run executed against our production backend using Tavily and Groq Qwen. Notice how Stage 1 and Stage 2 surface five recent LinkedIn posts within the last sixty days, ranked by substance and real engagement with explicit exact-versus-related match pills. Stage 3 successfully extracts three visible public comments across Posts 2 and 3, consolidating two unique commenters analyzed by qwen three-point-eight twenty-seven-B—while Post 1 transparently reports zero of thirty-seven captured because LinkedIn places full comment threads behind authentication."
  },
  {
    id: "07_data_limitation",
    visual: { type: "slide", key: "slide_04_data_limitation" },
    badge: "07 / 14 · Data Access Limitation",
    text: "Understanding this data access boundary is central to the project design. LinkedIn provides no open public API for arbitrary phrase post search or complete comment threads, showing a sign-in prompt to unauthenticated requests. We strictly refuse to bypass login walls, solve CAPTCHAs, inject session cookies, or scrape rate-limited endpoints. Instead, Tavily extracts visible public preview comments and counts raw comment hits before deduplicating people—showing captured X of Y comments on every post card so missed behind-login replies are never overstated."
  },
  {
    id: "08_csv_import",
    visual: { type: "capture", file: "ui_05_csv_upload.png" },
    badge: "08 / 14 · CSV / JSON Comment Import",
    text: "To capture every hidden commenter without scraping, operators can open the five source links cleanly, export visible threads into CSV or JSON using the sample supplied comments template, and paste or upload them directly in this drawer or via the CLI comments-file flag. Notice also our strict data hygiene: test templates run exclusively under Supplied Only or Labeled Test Dataset mode and never mix with live Tavily runs. Pipeline dot py normalizes LinkedIn URL variants so commenters appearing across multiple posts merge into one record."
  },
  {
    id: "09_workflow_telemetry",
    visual: { type: "capture", file: "ui_03_workflow_stages.png" },
    badge: "09 / 14 · Full 6-Stage Telemetry",
    text: "To showcase Stages 3 through 6 with rich multi-post deduplication while keeping private individuals' personal data out of the public GitHub repository, let's walk through our clearly labeled synthetic test fixture. All six workflow telemetry cards complete sequentially: five resolved test posts, fourteen raw captured comments consolidated cleanly into ten unique sample profiles, contextual analysis, preference-weighted ranking, and a clear Data Provenance banner explicitly recording both the dataset origin and scoring engine."
  },
  {
    id: "10_posts_coverage",
    visual: { type: "capture", file: "ui_04_posts_cards.png" },
    badge: "10 / 14 · Stage 2 Cards & Coverage",
    text: "Scrolling into Stage 2 shows how each discovered post card surfaces trust signals at a glance. Posts 1, 3, and 5 carry green Exact phrase badges where K12 B2B Sales matched directly, whereas Posts 2 and 4 display amber-neutral Related topic badges for adjacent K-12 discussions. Every card pairs author name, publication date, reaction and comment counts, the pre-deduplication captured X of Y coverage pill alongside unique commenter count, and an Open Post link for one-click source verification."
  },
  {
    id: "11_ai_semantic_ranking",
    visual: { type: "slide", key: "slide_05_ai_ranking" },
    badge: "11 / 14 · Semantic LLM Ranking",
    text: "Stages 4 and 5 replace fragile keyword filtering with anchored semantic evaluation inside ai dot py. For instance, an Enterprise CRM representative commenting 'Great B2B sales advice' overlaps keywords with K12 B2B Sales, yet Groq Qwen scores them just 4 out of 40 for School Fit because they work in horizontal SaaS, whereas a school advisor ranks near the top. Strict JSON Schema enforcement assigns six ecosystem indicator tags, Fit out of 40, Authority out of 30, Intent out of 30, a gated multi-post bonus, plus dynamic role, priority, and regional adjustments."
  },
  {
    id: "12_ui_ranked_influencers",
    visual: { type: "capture", file: "ui_06_influencers.png" },
    badge: "12 / 14 · Ranked Outreach List",
    text: "Inside Stage 5, our deduplicated influencer leaderboard places Sample Profile 01 at rank one with a score of 97 out of 100 after engaging across three separate school leadership conversations—earning all five relevant ecosystem tags and the full plus-ten multi-post bonus. Expanding the matched posts drawer reveals every quoted comment mapped directly to Posts 1, 2, and 5. And whenever a profile lacks role, organization, or location fields, the interface explicitly displays 'not available' rather than guessing details."
  },
  {
    id: "13_csv_and_cli",
    visual: { type: "slide", key: "slide_06_csv_cli" },
    badge: "13 / 14 · Traceable Exports & CLI",
    text: "One click on Export CSV or Export JSON downloads the complete outreach deliverable shown here. Each row preserves rank, canonical LinkedIn profile URL, normalized role, organization, and location defaulting cleanly to 'not available', indicator tags, rubric subscores, concise evidence rationale, commented post count, semicolon-separated source post URLs, quoted comment snippets, plus ai mode and model name columns. Every workflow also runs headlessly through our Typer CLI with matching region, persona, and priority flags."
  },
  {
    id: "14_verification_summary",
    visual: { type: "slide", key: "slide_07_testing_summary" },
    badge: "14 / 14 · Verification & Closing",
    text: "To wrap up, every core path is verified cleanly: all fifteen automated pytest cases pass across URL deduplication, two-pass 60-day recency, exact versus related matching, Indian city fallback, and preference re-ranking, alongside a clean Next.js production build with WCAG contrast updates. Privacy controls include instant cascade run deletion and thirty-day retention cleanup, and our technical note clearly documents Vercel's ephemeral SQLite tmp behavior plus the production Postgres path. All source code, sample exports, and live links are ready to review—thank you for watching."
  }
];

function checkScriptSize() {
  const total = CHAPTERS.reduce((acc, ch) => acc + ch.text.length, 0);
  console.log(`Chapters: ${CHAPTERS.length}, Total narration characters: ${total}`);
  if (total > 9500) {
    throw new Error(`Script too long (${total} chars); keep under 9500 chars for safety.`);
  }
}

function renderSlides() {
  for (const [key, html] of Object.entries(SLIDES)) {
    const htmlPath = path.join(SLIDES_DIR, `${key}.html`);
    const pngPath = path.join(SLIDES_DIR, `${key}.png`);
    fs.writeFileSync(htmlPath, html, "utf8");
    const fileUrl = "file:///" + htmlPath.replace(/\\/g, "/");
    execFileSync(CHROME_PATH, [
      "--headless=new",
      "--disable-gpu",
      `--screenshot=${pngPath}`,
      "--window-size=1920,1080",
      "--force-device-scale-factor=1",
      fileUrl,
    ], { stdio: "ignore" });
    console.log(`Rendered slide ${key}.png`);
  }
}

function synthesizeAudio(dryRun = false) {
  for (let i = 0; i < CHAPTERS.length; i++) {
    const ch = CHAPTERS[i];
    const mp3Path = path.join(AUDIO_DIR, `${ch.id}.mp3`);
    if (!dryRun && fs.existsSync(mp3Path) && fs.statSync(mp3Path).size > 4000) {
      console.log(`Audio exists (reusing): ${ch.id}.mp3`);
      continue;
    }
    const payload = JSON.stringify({
      text: ch.text,
      model_id: MODEL_ID,
      voice_settings: { stability: 0.7, similarity_boost: 0.5 },
    });
    const cliArgs = [
      "/c",
      "npx",
      "-y",
      "@elevenlabs/cli@latest",
      "text-to-speech",
      "convert",
      "--voice-id",
      VOICE_ID,
      "--json",
      "-",
    ];
    if (dryRun) {
      cliArgs.push("--dry-run");
    } else {
      cliArgs.push("--output", mp3Path);
    }
    console.log(`${dryRun ? "[DRY-RUN] " : ""}Synthesizing ElevenLabs TTS (${ch.id}, ${ch.text.length} chars)...`);
    execFileSync("cmd.exe", cliArgs, {
      cwd: ROOT,
      input: payload,
      stdio: ["pipe", "inherit", "inherit"],
    });
    if (dryRun) break; // One chapter dry-run validates payload + auth
  }
}

function probeDuration(filePath) {
  const out = execFileSync("ffprobe", [
    "-v", "error",
    "-show_entries", "format=duration",
    "-of", "default=noprint_wrappers=1:nokey=1",
    filePath,
  ], { encoding: "utf8" }).trim();
  return parseFloat(out);
}

function assembleClips() {
  const concatLines = [];
  let totalSec = 0;

  for (const ch of CHAPTERS) {
    const imgPath =
      ch.visual.type === "slide"
        ? path.join(SLIDES_DIR, `${ch.visual.key}.png`)
        : path.join(CAPTURES_DIR, ch.visual.file);
    if (!fs.existsSync(imgPath)) {
      throw new Error(`Missing visual asset: ${imgPath}`);
    }
    const mp3Path = path.join(AUDIO_DIR, `${ch.id}.mp3`);
    const audioDur = probeDuration(mp3Path);
    const clipDur = +(audioDur + 1.4).toFixed(3); // 0.6s lead + 0.8s tail pause
    totalSec += clipDur;
    const clipPath = path.join(CLIPS_DIR, `${ch.id}.mp4`);

    // Pad 600ms silence before speech and 800ms after, match image cleanly with gentle fade
    const filter = [
      `[0:v]scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=#FAFAFA,fade=t=in:st=0:d=0.35,fade=t=out:st=${(clipDur - 0.35).toFixed(3)}:d=0.35[v]`,
      `[1:a]adelay=600|600,apad=pad_dur=0.85,atrim=0:${clipDur}[a]`,
    ].join(";");

    execFileSync("ffmpeg", [
      "-y",
      "-loop", "1",
      "-framerate", "30",
      "-t", String(clipDur),
      "-i", imgPath,
      "-i", mp3Path,
      "-filter_complex", filter,
      "-map", "[v]",
      "-map", "[a]",
      "-c:v", "libx264",
      "-preset", "medium",
      "-crf", "20",
      "-pix_fmt", "yuv420p",
      "-c:a", "aac",
      "-b:a", "192k",
      "-ar", "44100",
      "-ac", "2",
      "-shortest",
      clipPath,
    ], { stdio: "ignore" });

    console.log(`Built clip ${ch.id}.mp4 (${clipDur.toFixed(1)}s)`);
    concatLines.push(`file '${clipPath.replace(/\\/g, "/")}'`);
  }

  const concatFile = path.join(TEMP_BASE, "concat.txt");
  fs.writeFileSync(concatFile, concatLines.join("\n"), "utf8");

  execFileSync("ffmpeg", [
    "-y",
    "-f", "concat",
    "-safe", "0",
    "-i", concatFile,
    "-c", "copy",
    OUT_MP4,
  ], { stdio: "ignore" });

  const finalDur = probeDuration(OUT_MP4);
  const mins = Math.floor(finalDur / 60);
  const secs = Math.round(finalDur % 60);
  const mb = (fs.statSync(OUT_MP4).size / (1024 * 1024)).toFixed(2);
  console.log(`\nDONE! ${OUT_MP4}`);
  console.log(`Duration: ${mins}m ${secs}s (${finalDur.toFixed(1)}s) | Size: ${mb} MB | Planned: ${totalSec.toFixed(1)}s`);
}

const args = new Set(process.argv.slice(2));
checkScriptSize();
renderSlides();
if (args.has("--dry-run")) {
  synthesizeAudio(true);
} else if (!args.has("--slides-only")) {
  synthesizeAudio(false);
  assembleClips();
}
