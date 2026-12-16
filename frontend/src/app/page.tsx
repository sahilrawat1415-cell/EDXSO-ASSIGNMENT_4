"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  AiMode,
  createRun,
  DataMode,
  deleteRun,
  EcosystemIndicator,
  fetchHealth,
  getExportUrl,
  getRun,
  getStoredOperatorToken,
  HealthStatus,
  listRuns,
  parseCommentsCsv,
  PostFocus,
  RankingPriority,
  RegionCode,
  RunListItem,
  RunResponse,
  setStoredOperatorToken,
  SuppliedCommentInput,
  SuppliedPostInput,
  TargetPersona,
} from "@/lib/api";

const INDICATOR_LABELS: Record<EcosystemIndicator, string> = {
  school_consultant_advisor: "School Consultant / Advisor",
  former_principal_or_leader: "Former Principal / Leader",
  school_director_owner_trustee: "Director / Owner / Trustee",
  edu_entrepreneur_network_pro: "Edu-Entrepreneur / Network",
  multi_school_operator: "Multi-School Operator",
  school_decision_maker_connector: "Decision-Maker Connector",
};

const WORKFLOW_LABELS = [
  "Phrase Input",
  "Post Discovery",
  "Commenter Extraction",
  "AI Analysis",
  "Ranking",
  "Results",
];

function formatCompactCount(val: number): string {
  if (val >= 1_000_000) return `${(val / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
  if (val >= 1_000) return `${(val / 1_000).toFixed(1).replace(/\.0$/, "")}K`;
  return String(val);
}

const REGION_LINKEDIN_LABELS: Record<RegionCode, string> = {
  global: "",
  united_states: "United States",
  india: "India",
  india_bengaluru: "Bengaluru, Karnataka, India",
  india_delhi_ncr: "Delhi, India",
  india_mumbai: "Mumbai, Maharashtra, India",
  india_hyderabad: "Hyderabad, Telangana, India",
  india_pune: "Pune, Maharashtra, India",
  india_chennai: "Chennai, Tamil Nadu, India",
  india_kolkata: "Kolkata, West Bengal, India",
  india_ahmedabad: "Ahmedabad, Gujarat, India",
  india_jaipur: "Jaipur, Rajasthan, India",
  india_kochi: "Kochi, Kerala, India",
  india_lucknow: "Lucknow, Uttar Pradesh, India",
  india_chandigarh: "Chandigarh, India",
  united_kingdom: "United Kingdom",
  canada: "Canada",
  australia: "Australia",
  uae: "United Arab Emirates",
  singapore: "Singapore",
};

const INDIAN_CITY_OPTIONS: { value: RegionCode; label: string }[] = [
  { value: "india_bengaluru", label: "Bengaluru (Bangalore)" },
  { value: "india_delhi_ncr", label: "Delhi NCR (Delhi / Gurugram / Noida)" },
  { value: "india_mumbai", label: "Mumbai (Mumbai / Navi Mumbai / Thane)" },
  { value: "india_hyderabad", label: "Hyderabad" },
  { value: "india_pune", label: "Pune" },
  { value: "india_chennai", label: "Chennai" },
  { value: "india_kolkata", label: "Kolkata" },
  { value: "india_ahmedabad", label: "Ahmedabad" },
  { value: "india_jaipur", label: "Jaipur" },
  { value: "india_kochi", label: "Kochi" },
  { value: "india_lucknow", label: "Lucknow" },
  { value: "india_chandigarh", label: "Chandigarh" },
];

const TOPIC_SUGGESTIONS = [
  "K12 B2B Sales",
  "EdTech Schools",
  "School Leadership",
  "STEM Robotics",
  "AI in Education",
];

const TARGET_PERSONA_LABELS: Record<TargetPersona, string> = {
  all_ecosystem: "All School Ecosystem Roles",
  former_principal_or_leader: "Principals & School Leaders",
  school_consultant_advisor: "School Consultants & Advisors",
  school_director_owner_trustee: "Directors, Owners & Trustees",
  edu_entrepreneur_network_pro: "Edu-Entrepreneurs & Founders",
  multi_school_operator: "Multi-School Operators",
  school_decision_maker_connector: "Decision-Maker Connectors",
  custom: "Custom Audience Focus",
};

const RANKING_PRIORITY_OPTIONS: { value: RankingPriority; label: string }[] = [
  { value: "balanced", label: "Balanced" },
  { value: "topic_fit", label: "Topic & Role Fit" },
  { value: "authority", label: "Senior Authority" },
  { value: "engagement", label: "Active Engagement" },
];

function buildLinkedInSearchUrl(
  phrase: string,
  postFocus: PostFocus,
  region: RegionCode,
  maxAgeDays: number
): string {
  const cleanPhrase = phrase.trim() || "K12 B2B Sales";
  if (postFocus === "job" || postFocus === "all") {
    const params = new URLSearchParams({ keywords: cleanPhrase });
    const loc = REGION_LINKEDIN_LABELS[region];
    if (loc) params.set("location", loc);
    if (/\bremote\b/i.test(cleanPhrase)) params.set("f_WT", "2");
    if (maxAgeDays <= 7) params.set("f_TPR", "r604800");
    else if (maxAgeDays <= 30) params.set("f_TPR", "r2592000");
    return `https://www.linkedin.com/jobs/search/?${params.toString()}`;
  }
  const loc = REGION_LINKEDIN_LABELS[region];
  const cityToken = loc ? loc.split(",")[0].trim() : "";
  const contentKeywords =
    cityToken && !cleanPhrase.toLowerCase().includes(cityToken.toLowerCase())
      ? `${cleanPhrase} ${cityToken}`
      : cleanPhrase;
  const params = new URLSearchParams({
    keywords: contentKeywords,
    sortBy: '"date_posted"',
  });
  if (maxAgeDays <= 30) params.set("datePosted", '"past-month"');
  return `https://www.linkedin.com/search/results/content/?${params.toString()}`;
}

const SAMPLE_SUPPLIED_JSON = JSON.stringify(
  {
    posts: [
      {
        post_url: "https://www.linkedin.com/posts/example-k12-post-1",
        author: "Sample Author (Test Fixture)",
        published_date: "2026-12-10",
        snippet: "K12 B2B Sales partnership strategies for multi-school trusts.",
      },
    ],
    comments: [
      {
        post_url: "https://www.linkedin.com/posts/example-k12-post-1",
        commenter_name: "Example School Advisor (Sample)",
        profile_url: "https://www.linkedin.com/in/example-school-advisor/",
        current_role: "K-12 Curriculum Consultant",
        organization: "BridgeEd Advisory",
        location: "Bengaluru, India",
        comment_text: "Advising 10 CBSE schools on annual vendor shortlisting.",
      },
    ],
  },
  null,
  2
);

export default function HomePage() {
  const phraseInputRef = useRef<HTMLInputElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [phrase, setPhrase] = useState("K12 B2B Sales");
  const [dataMode, setDataMode] = useState<DataMode>("tavily_supplied");
  const [aiMode, setAiMode] = useState<AiMode>("groq_qwen");
  const [maxAgeDays, setMaxAgeDays] = useState<number>(180);
  const [postFocus, setPostFocus] = useState<PostFocus>("discussion");
  const [region, setRegion] = useState<RegionCode>("global");
  const [targetPersona, setTargetPersona] = useState<TargetPersona>("all_ecosystem");
  const [rankingPriority, setRankingPriority] = useState<RankingPriority>("balanced");
  const [customPreference, setCustomPreference] = useState("");
  const [suppliedText, setSuppliedText] = useState("");
  const [suppliedInputKind, setSuppliedInputKind] = useState<"csv" | "json">("csv");
  const [pinnedPosts, setPinnedPosts] = useState<SuppliedPostInput[]>([]);
  const [operatorToken, setOperatorToken] = useState("");

  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [runData, setRunData] = useState<RunResponse | null>(null);
  const [history, setHistory] = useState<RunListItem[]>([]);

  const [isRunning, setIsRunning] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [selectedIndicator, setSelectedIndicator] = useState<EcosystemIndicator | "all">("all");
  const [multiPostOnly, setMultiPostOnly] = useState(false);
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({});

  async function refreshMetadata() {
    try {
      const [h, runs] = await Promise.all([fetchHealth(), listRuns()]);
      setHealth(h);
      setHistory(runs);
      if (runs.length > 0 && !runData) {
        const latest = await getRun(runs[0].run_id);
        setRunData(latest);
        setPhrase(latest.phrase);
        setPostFocus(latest.post_focus || "discussion");
        setRegion(latest.region || "global");
        setMaxAgeDays(latest.max_age_days || 180);
        setTargetPersona(latest.target_persona || "all_ecosystem");
        setRankingPriority(latest.ranking_priority || "balanced");
        setCustomPreference(latest.custom_preference || "");
      }
    } catch {
      // Backend might not be booted yet when browsing statically
    }
  }

  useEffect(() => {
    setOperatorToken(getStoredOperatorToken());
    refreshMetadata();
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        phraseInputRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function handleRunDiscovery(e: React.FormEvent) {
    e.preventDefault();
    setErrorMsg(null);
    setIsRunning(true);

    try {
      let suppliedPosts: SuppliedPostInput[] =
        dataMode === "supplied_only" ? [...pinnedPosts] : [];
      let suppliedComments: SuppliedCommentInput[] = [];

      if (dataMode !== "labeled_test_dataset" && suppliedText.trim()) {
        if (suppliedInputKind === "csv") {
          suppliedComments = await parseCommentsCsv(suppliedText);
        } else {
          const parsed = JSON.parse(suppliedText);
          if (Array.isArray(parsed)) {
            suppliedComments = parsed;
          } else {
            if (Array.isArray(parsed.posts) && parsed.posts.length > 0) {
              suppliedPosts = parsed.posts;
            }
            suppliedComments = parsed.comments || [];
          }
        }
      }

      const result = await createRun({
        phrase: phrase.trim() || "K12 B2B Sales",
        data_mode: dataMode,
        supplied_posts: suppliedPosts,
        supplied_comments: suppliedComments,
        max_posts: 5,
        max_age_days: maxAgeDays,
        post_focus: postFocus,
        region,
        target_persona: targetPersona,
        ranking_priority: rankingPriority,
        custom_preference: customPreference.trim(),
        ai_mode: aiMode,
      });

      setRunData(result);
      setSelectedIndicator("all");
      setMultiPostOnly(false);
      const runs = await listRuns();
      setHistory(runs);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to run discovery workflow.");
    } finally {
      setIsRunning(false);
    }
  }

  async function handleRunLabeledDemo() {
    setErrorMsg(null);
    setDataMode("labeled_test_dataset");
    setPinnedPosts([]);
    setPhrase("K12 B2B Sales");
    setIsRunning(true);
    try {
      const result = await createRun({
        phrase: phrase.trim() || "K12 B2B Sales",
        data_mode: "labeled_test_dataset",
        supplied_posts: [],
        supplied_comments: [],
        max_posts: 5,
        post_focus: postFocus,
        region,
        target_persona: targetPersona,
        ranking_priority: rankingPriority,
        custom_preference: customPreference.trim(),
        ai_mode: aiMode,
      });
      setRunData(result);
      setSelectedIndicator("all");
      setMultiPostOnly(false);
      setHistory(await listRuns());
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to run discovery workflow.");
    } finally {
      setIsRunning(false);
    }
  }

  function handlePrefillCsvFromPosts() {
    if (!runData || runData.posts.length === 0) return;
    const pinned: SuppliedPostInput[] = runData.posts.map((p) => ({
      post_url: p.post_url,
      author: p.author,
      published_date: p.published_date,
      snippet: p.snippet,
    }));
    const csvRows = [
      "post_url,commenter_name,profile_url,comment_text,current_role,organization,location",
      ...pinned.map((p) => `${p.post_url},,,,,,`),
    ];
    setPinnedPosts(pinned);
    setDataMode("supplied_only");
    setSuppliedInputKind("csv");
    setSuppliedText(csvRows.join("\n"));
    document.getElementById("discover")?.scrollIntoView({ behavior: "smooth" });
  }

  async function handleFileUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    const isJson = file.name.toLowerCase().endsWith(".json") || text.trimStart().startsWith("{") || text.trimStart().startsWith("[");
    setSuppliedInputKind(isJson ? "json" : "csv");
    setSuppliedText(text);
    e.target.value = "";
  }

  async function handleSelectRun(runId: string) {
    setErrorMsg(null);
    try {
      const loaded = await getRun(runId);
      setRunData(loaded);
      setPhrase(loaded.phrase);
      setPostFocus(loaded.post_focus || "discussion");
      setRegion(loaded.region || "global");
      setMaxAgeDays(loaded.max_age_days || 180);
      setTargetPersona(loaded.target_persona || "all_ecosystem");
      setRankingPriority(loaded.ranking_priority || "balanced");
      setCustomPreference(loaded.custom_preference || "");
      setSelectedIndicator("all");
      setMultiPostOnly(false);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not load run.");
    }
  }

  async function handleDeleteRun(runId: string) {
    setErrorMsg(null);
    try {
      await deleteRun(runId);
      const runs = await listRuns();
      setHistory(runs);
      if (runData?.run_id === runId) {
        setRunData(runs.length > 0 ? await getRun(runs[0].run_id) : null);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not delete run.");
    }
  }

  const postIndexById = useMemo(() => {
    const map: Record<string, number> = {};
    runData?.posts.forEach((p, idx) => {
      map[p.id] = idx + 1;
    });
    return map;
  }, [runData]);

  const filteredInfluencers = useMemo(() => {
    if (!runData) return [];
    return runData.ranked_influencers.filter((item) => {
      if (selectedIndicator !== "all" && !item.ecosystem_indicators.includes(selectedIndicator)) {
        return false;
      }
      if (multiPostOnly && item.commented_posts.length < 2) {
        return false;
      }
      return true;
    });
  }, [runData, selectedIndicator, multiPostOnly]);

  function toggleExpanded(id: string) {
    setExpandedIds((prev) => ({ ...prev, [id]: !prev[id] }));
  }

  return (
    <div>
      {/* Sticky Top Navigation (56px, backdrop-blur, 1px bottom border) */}
      <header className="top-nav">
        <div className="container nav-inner">
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <span className="font-display" style={{ fontSize: 18 }}>
              EDXSO
            </span>
            <span className="inline-badge font-code">School Discovery</span>
          </div>

          <nav className="nav-links" aria-label="Primary navigation">
            <a href="#discover" className="nav-link">
              Discover
            </a>
            <a href="#workflow" className="nav-link">
              Workflow
            </a>
            <a href="#posts" className="nav-link">
              Posts
            </a>
            <a href="#influencers" className="nav-link">
              Influencers
            </a>
            <a href="#history" className="nav-link">
              History
            </a>
          </nav>

          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span
              title={
                health
                  ? `Groq: ${health.groq_configured ? "Ready" : "Missing key"} | Tavily: ${
                      health.tavily_configured ? "Ready" : "Missing key"
                    }`
                  : "Checking backend connection"
              }
              className={`status-chip ${
                health?.status === "ok" ? "status-completed" : "status-warning"
              }`}
            >
              <span
                style={{
                  width: 8,
                  height: 8,
                  borderRadius: 9999,
                  backgroundColor:
                    health?.status === "ok" ? "var(--success)" : "var(--warning)",
                }}
              />
              <span className="font-code" style={{ fontSize: 11 }}>
                {health ? health.groq_model : "API offline"}
              </span>
            </span>
          </div>
        </div>
      </header>

      <main className="container">
        {/* Stage 1: Editorial Hero + Phrase Input */}
        <section id="discover" className="section-block">
          <div style={{ maxWidth: 820 }}>
            <p className="overline" style={{ margin: "0 0 12px 0" }}>
              AI Ecosystem Discovery · 6-Stage Pipeline
            </p>
            <h1 className="hero-title" style={{ marginBottom: 16 }}>
              Find school-ecosystem decision-makers from LinkedIn conversations.
            </h1>
            <p
              style={{
                color: "var(--text-secondary)",
                fontSize: 16,
                margin: "0 0 28px 0",
                maxWidth: 680,
              }}
            >
              Start from a topic phrase, surface 5 recent LinkedIn posts, extract deduplicated
              commenters with full post traceability, and rank them by K-12 relevance with Groq
              Qwen.
            </p>
          </div>

          <form onSubmit={handleRunDiscovery} style={{ display: "grid", gap: 16 }}>
            <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "stretch" }}>
              <div className="search-bar" style={{ flex: "1 1 360px" }}>
                <svg
                  width="18"
                  height="18"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="#9C9C9C"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <circle cx="11" cy="11" r="8" />
                  <path d="m21 21-4.3-4.3" />
                </svg>
                <input
                  ref={phraseInputRef}
                  type="text"
                  className="search-input"
                  value={phrase}
                  onChange={(e) => setPhrase(e.target.value)}
                  placeholder='Enter search phrase (e.g. "K12 B2B Sales")'
                  aria-label="Search phrase"
                />
                <span className="kbd-badge font-code">⌘K</span>
              </div>

              {/* Single Primary CTA in this view section (Genesis rule) */}
              <button
                type="submit"
                className="btn btn-primary btn-lg"
                disabled={isRunning}
                style={{ minWidth: 180 }}
              >
                {isRunning ? "Running Pipeline..." : "Run Discovery"}
              </button>
            </div>

            <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
              <span className="overline" style={{ marginRight: 4 }}>
                Topic Presets:
              </span>
              {TOPIC_SUGGESTIONS.map((topic) => (
                <button
                  key={topic}
                  type="button"
                  className={`chip ${phrase.trim().toLowerCase() === topic.toLowerCase() ? "chip-active" : ""}`}
                  onClick={() => setPhrase(topic)}
                >
                  {topic}
                </button>
              ))}
            </div>

            {/* Source & AI Mode Selectors */}
            <div
              className="panel"
              style={{
                padding: 16,
                display: "grid",
                gap: 14,
              }}
            >
              <div
                style={{
                  display: "flex",
                  flexWrap: "wrap",
                  gap: 20,
                  alignItems: "center",
                  justifyContent: "space-between",
                }}
              >
                <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
                  <span className="overline" style={{ marginRight: 4 }}>
                    Data Source:
                  </span>
                  <button
                    type="button"
                    className={`chip ${dataMode === "tavily_supplied" ? "chip-active" : ""}`}
                    onClick={() => setDataMode("tavily_supplied")}
                  >
                    Tavily Live Posts + Public Extract
                  </button>
                  <button
                    type="button"
                    className={`chip ${dataMode === "labeled_test_dataset" ? "chip-active" : ""}`}
                    onClick={() => setDataMode("labeled_test_dataset")}
                  >
                    Labeled Test Dataset (Sample)
                  </button>
                  <button
                    type="button"
                    className={`chip ${dataMode === "supplied_only" ? "chip-active" : ""}`}
                    onClick={() => setDataMode("supplied_only")}
                  >
                    Supplied URLs / CSV Only
                  </button>
                </div>

                <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
                  <span className="overline" style={{ marginRight: 4 }}>
                    Scoring Engine:
                  </span>
                  <button
                    type="button"
                    className={`chip ${aiMode === "groq_qwen" ? "chip-active" : ""}`}
                    onClick={() => setAiMode("groq_qwen")}
                  >
                    Groq Qwen LLM
                  </button>
                  <button
                    type="button"
                    className={`chip ${aiMode === "deterministic_test" ? "chip-active" : ""}`}
                    onClick={() => setAiMode("deterministic_test")}
                  >
                    Offline Test Rubric
                  </button>
                </div>
              </div>

              <div
                style={{
                  display: "flex",
                  flexWrap: "wrap",
                  gap: 16,
                  alignItems: "center",
                  justifyContent: "space-between",
                  paddingTop: 12,
                  borderTop: "1px solid var(--border)",
                }}
              >
                <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
                  <label htmlFor="target-persona-select" className="overline" style={{ marginRight: 4 }}>
                    Target People:
                  </label>
                  <select
                    id="target-persona-select"
                    className="select"
                    value={targetPersona}
                    onChange={(e) => setTargetPersona(e.target.value as TargetPersona)}
                  >
                    {(Object.keys(TARGET_PERSONA_LABELS) as TargetPersona[]).map((key) => (
                      <option key={key} value={key}>
                        {TARGET_PERSONA_LABELS[key]}
                      </option>
                    ))}
                  </select>
                </div>

                <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
                  <span className="overline" style={{ marginRight: 4 }}>
                    Ranking Priority:
                  </span>
                  {RANKING_PRIORITY_OPTIONS.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      className={`chip ${rankingPriority === opt.value ? "chip-active" : ""}`}
                      onClick={() => setRankingPriority(opt.value)}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>

                <div style={{ flex: "1 1 260px", minWidth: 220 }}>
                  <input
                    type="text"
                    className="input"
                    value={customPreference}
                    onChange={(e) => setCustomPreference(e.target.value)}
                    placeholder="Audience preference (e.g. CBSE principals, US district STEM buyers)"
                    aria-label="Custom audience preference"
                    maxLength={160}
                  />
                </div>
              </div>

              {(health?.auth_required || (errorMsg && errorMsg.includes("Unauthorized"))) && (
                <div
                  style={{
                    display: "flex",
                    flexWrap: "wrap",
                    gap: 10,
                    alignItems: "center",
                    paddingTop: 12,
                    borderTop: "1px solid var(--border)",
                  }}
                >
                  <label htmlFor="operator-token-input" className="overline">
                    Operator Token:
                  </label>
                  <input
                    id="operator-token-input"
                    type="password"
                    className="input"
                    style={{ flex: "1 1 260px", maxWidth: 420 }}
                    value={operatorToken}
                    onChange={(e) => {
                      setOperatorToken(e.target.value);
                      setStoredOperatorToken(e.target.value);
                    }}
                    placeholder="Enter API_ACCESS_TOKEN to run or delete discovery runs"
                  />
                </div>
              )}
            </div>

            {/* Supplied Comments / Posts Input Drawer for Compliant Live Modes */}
            {dataMode !== "labeled_test_dataset" && (
              <div className="panel" style={{ padding: 16, display: "grid", gap: 12 }}>
                {dataMode === "tavily_supplied" && (
                  <div
                    style={{
                      display: "flex",
                      flexWrap: "wrap",
                      gap: 16,
                      alignItems: "center",
                      justifyContent: "space-between",
                      paddingBottom: 12,
                      borderBottom: "1px solid var(--border)",
                    }}
                  >
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
                      <span className="overline" style={{ marginRight: 4 }}>
                        Post Recency Window:
                      </span>
                      {[
                        { label: "Last 1 Month", days: 30 },
                        { label: "Last 3 Months", days: 90 },
                        { label: "Last 6 Months", days: 180 },
                      ].map((opt) => (
                        <button
                          key={opt.days}
                          type="button"
                          className={`chip ${maxAgeDays === opt.days ? "chip-active" : ""}`}
                          onClick={() => setMaxAgeDays(opt.days)}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>

                    <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
                      <span className="overline" style={{ marginRight: 4 }}>
                        Prefer Content:
                      </span>
                      {[
                        { label: "Post Discussion", value: "discussion" as PostFocus },
                        { label: "Job / Hiring", value: "job" as PostFocus },
                        { label: "Both", value: "all" as PostFocus },
                      ].map((opt) => (
                        <button
                          key={opt.value}
                          type="button"
                          className={`chip ${postFocus === opt.value ? "chip-active" : ""}`}
                          onClick={() => setPostFocus(opt.value)}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>

                    <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
                      <label htmlFor="region-select" className="overline" style={{ marginRight: 4 }}>
                        Country / Region:
                      </label>
                      <select
                        id="region-select"
                        className="select"
                        value={region}
                        onChange={(e) => setRegion(e.target.value as RegionCode)}
                      >
                        <optgroup label="Countries &amp; Global">
                          <option value="global">Global / Any Region</option>
                          <option value="united_states">United States (USA)</option>
                          <option value="india">India (All Cities)</option>
                          <option value="united_kingdom">United Kingdom (UK)</option>
                          <option value="canada">Canada</option>
                          <option value="australia">Australia</option>
                          <option value="uae">UAE</option>
                          <option value="singapore">Singapore</option>
                        </optgroup>
                        <optgroup label="Indian Cities">
                          {INDIAN_CITY_OPTIONS.map((city) => (
                            <option key={city.value} value={city.value}>
                              {city.label}
                            </option>
                          ))}
                        </optgroup>
                      </select>
                    </div>
                  </div>
                )}

                <div
                  style={{
                    display: "flex",
                    flexWrap: "wrap",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: 12,
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 700, fontSize: 14, display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                      <span>Attach User-Exported Comments / Supplied Posts</span>
                      {dataMode === "supplied_only" && pinnedPosts.length > 0 && (
                        <span className="status-chip status-completed">
                          {pinnedPosts.length} discovered posts pinned
                        </span>
                      )}
                    </div>
                    <div style={{ fontSize: 13, color: "var(--text-secondary)" }}>
                      LinkedIn requires authentication to view full comment lists. Paste exported
                      CSV or JSON here for compliant extraction without scraping.
                    </div>
                  </div>
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                    {dataMode === "supplied_only" && pinnedPosts.length > 0 && (
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        onClick={() => setPinnedPosts([])}
                      >
                        Clear Pinned Posts
                      </button>
                    )}
                    <button
                      type="button"
                      className={`chip ${suppliedInputKind === "csv" ? "chip-active" : ""}`}
                      onClick={() => setSuppliedInputKind("csv")}
                    >
                      CSV Format
                    </button>
                    <button
                      type="button"
                      className={`chip ${suppliedInputKind === "json" ? "chip-active" : ""}`}
                      onClick={() => setSuppliedInputKind("json")}
                    >
                      JSON Format
                    </button>
                    <input
                      ref={fileInputRef}
                      type="file"
                      accept=".csv,.json,text/csv,application/json"
                      style={{ display: "none" }}
                      onChange={handleFileUpload}
                    />
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={() => fileInputRef.current?.click()}
                    >
                      Upload CSV / JSON
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={() => {
                        setSuppliedInputKind("json");
                        setSuppliedText(SAMPLE_SUPPLIED_JSON);
                      }}
                    >
                      Insert Sample JSON
                    </button>
                  </div>
                </div>

                <textarea
                  rows={5}
                  className="textarea font-code"
                  value={suppliedText}
                  onChange={(e) => setSuppliedText(e.target.value)}
                  placeholder={
                    suppliedInputKind === "csv"
                      ? "post_url,commenter_name,profile_url,comment_text,current_role,organization,location"
                      : SAMPLE_SUPPLIED_JSON
                  }
                />
              </div>
            )}

            {errorMsg && (
              <div
                className="panel"
                role="alert"
                style={{
                  padding: "12px 16px",
                  borderColor: "var(--error)",
                  color: "#B91C1C",
                  fontSize: 14,
                }}
              >
                {errorMsg}
              </div>
            )}
          </form>
        </section>

        {/* Stage Progress Tracker */}
        <section id="workflow" className="section-block" style={{ paddingTop: 0 }}>
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "baseline",
              marginBottom: 16,
              flexWrap: "wrap",
              gap: 12,
            }}
          >
            <h2 className="subhead">Workflow Stages</h2>
            {runData && (
              <span className="font-code" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                Run {runData.run_id} · {runData.data_label}
              </span>
            )}
          </div>

          <div className="grid-stages">
            {WORKFLOW_LABELS.map((label, idx) => {
              const stageInfo = runData?.stages.find((s) => s.stage_number === idx + 1);
              const badgeClass =
                stageInfo?.status === "completed"
                  ? "status-completed"
                  : stageInfo?.status === "warning"
                  ? "status-warning"
                  : "inline-badge";

              return (
                <div key={label} className="card" style={{ padding: 16 }}>
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      marginBottom: 8,
                    }}
                  >
                    <span className="font-code" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                      0{idx + 1}
                    </span>
                    <span className={badgeClass}>
                      {isRunning ? "running" : stageInfo ? stageInfo.status : "ready"}
                    </span>
                  </div>
                  <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 4 }}>{label}</div>
                  <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                    {stageInfo?.detail || "Waiting for execution"}
                  </div>
                </div>
              );
            })}
          </div>
        </section>

        {/* Active Results: Discovered Posts + Ranked Influencers */}
        {runData && (
          <>
            {/* Provenance & Data Protection Banner */}
            <div
              className="panel"
              style={{
                padding: "12px 16px",
                marginBottom: 24,
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                flexWrap: "wrap",
                gap: 12,
              }}
            >
              <div style={{ fontSize: 13, color: "var(--text-secondary)" }}>
                <strong style={{ color: "var(--text-primary)" }}>Data Provenance:</strong>{" "}
                {runData.data_label} · {TARGET_PERSONA_LABELS[runData.target_persona] || runData.target_persona}
                {runData.custom_preference ? ` ("${runData.custom_preference}")` : ""} ·{" "}
                {REGION_LINKEDIN_LABELS[runData.region] || "Global"} · {runData.compliance_notice}
              </div>
              <span className="inline-badge font-code">
                {runData.ai_mode === "groq_qwen" ? "Groq AI" : "Deterministic Test"} · {runData.model_name}
              </span>
            </div>

            {/* Stage 2: 5 Discovered LinkedIn Posts */}
            <section id="posts" className="section-block" style={{ paddingTop: 12 }}>
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "baseline",
                  marginBottom: 20,
                  flexWrap: "wrap",
                  gap: 12,
                }}
              >
                <div>
                  <p className="overline" style={{ marginBottom: 4 }}>
                    Stage 2 · Post Discovery
                  </p>
                  <h2 className="section-heading">
                    {runData.posts.length} Discovered LinkedIn Posts
                  </h2>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                  <span style={{ fontSize: 13, color: "var(--text-secondary)" }}>
                    Phrase: <span className="font-code">&quot;{runData.phrase}&quot;</span>
                    {runData.search_window_used ? ` · Window: ${runData.search_window_used}` : ""}
                  </span>
                  <a
                    href={buildLinkedInSearchUrl(runData.phrase, postFocus, region, maxAgeDays)}
                    target="_blank"
                    rel="noreferrer"
                    className="btn btn-secondary btn-sm"
                  >
                    {postFocus === "job" || postFocus === "all"
                      ? "Open Live LinkedIn Jobs Search ↗"
                      : "Open Live LinkedIn Posts Search ↗"}
                  </a>
                </div>
              </div>

              <div className="grid-posts">
                {runData.posts.map((post, idx) => {
                  const capturedComments = Math.max(post.raw_comment_count || 0, post.commenter_count);
                  const coverageLabel =
                    post.comments_count != null
                      ? `captured ${capturedComments} of ${post.comments_count} comments`
                      : `captured ${capturedComments} comment${capturedComments === 1 ? "" : "s"}`;

                  return (
                  <article
                    key={post.id}
                    className="card card-interactive"
                    style={{ padding: 20, display: "flex", flexDirection: "column", gap: 12 }}
                  >
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: 8,
                        flexWrap: "wrap",
                      }}
                    >
                      <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                        <span className="inline-badge font-code">Post 0{idx + 1}</span>
                        <span
                          className={`status-chip ${
                            post.phrase_match === "exact" ? "status-completed" : "inline-badge"
                          }`}
                        >
                          {post.phrase_match === "exact" ? "Exact phrase" : "Related topic"}
                        </span>
                      </div>
                      <span style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                        {post.published_date || "unknown"}
                      </span>
                    </div>

                    <div>
                      <div style={{ fontWeight: 700, fontSize: 15, marginBottom: 6 }}>
                        {post.author}
                      </div>
                      {(post.location ||
                        post.reactions_count != null ||
                        post.comments_count != null ||
                        post.followers_count != null ||
                        post.applicants_count != null) && (
                        <div
                          style={{
                            display: "flex",
                            flexWrap: "wrap",
                            gap: 6,
                            marginBottom: 8,
                          }}
                        >
                          {post.location && (
                            <span className="inline-badge">{post.location}</span>
                          )}
                          {post.reactions_count != null && (
                            <span className="inline-badge font-code">
                              {formatCompactCount(post.reactions_count)} reactions
                            </span>
                          )}
                          {post.comments_count != null && (
                            <span className="inline-badge font-code">
                              {formatCompactCount(post.comments_count)} comments
                            </span>
                          )}
                          {post.followers_count != null && (
                            <span className="inline-badge font-code">
                              {formatCompactCount(post.followers_count)} followers
                            </span>
                          )}
                          {post.applicants_count != null && (
                            <span className="inline-badge font-code">
                              {formatCompactCount(post.applicants_count)} applicants
                            </span>
                          )}
                        </div>
                      )}
                      <p
                        style={{
                          margin: 0,
                          fontSize: 13,
                          color: "var(--text-secondary)",
                          lineHeight: 1.5,
                        }}
                      >
                        {post.snippet}
                      </p>
                    </div>

                    <div
                      style={{
                        marginTop: "auto",
                        paddingTop: 12,
                        borderTop: "1px solid var(--border)",
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: 8,
                        flexWrap: "wrap",
                      }}
                    >
                      <span className="chip chip-static">
                        {coverageLabel} · {post.commenter_count} unique
                      </span>
                      <a
                        href={post.post_url}
                        target="_blank"
                        rel="noreferrer"
                        className="link-interactive"
                        style={{ fontSize: 13, fontWeight: 700 }}
                      >
                        {post.post_url.includes("/jobs/") ? "Open Job ↗" : "Open Post ↗"}
                      </a>
                    </div>
                  </article>
                  );
                })}
              </div>
            </section>

            {/* Stages 3–6: Deduplicated & Ranked Influencers */}
            <section id="influencers" className="section-block">
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "flex-end",
                  flexWrap: "wrap",
                  gap: 16,
                  marginBottom: 20,
                }}
              >
                <div>
                  <p className="overline" style={{ marginBottom: 4 }}>
                    Stages 3–6 · Deduplicated, Analyzed & Ranked
                  </p>
                  <h2 className="section-heading">
                    {filteredInfluencers.length} Ranked Influencers
                  </h2>
                </div>

                {/* Secondary + Destructive Actions (never competing primary CTA) */}
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <a
                    href={getExportUrl(runData.run_id, "csv")}
                    download={`${runData.run_id}_results.csv`}
                    className="btn btn-secondary btn-md"
                  >
                    Export CSV
                  </a>
                  <a
                    href={getExportUrl(runData.run_id, "json")}
                    download={`${runData.run_id}_results.json`}
                    className="btn btn-secondary btn-md"
                  >
                    Export JSON
                  </a>
                  <button
                    type="button"
                    className="btn btn-destructive btn-md"
                    onClick={() => handleDeleteRun(runData.run_id)}
                  >
                    Delete Run
                  </button>
                </div>
              </div>

              {/* Filter Bar */}
              <div
                className="panel"
                style={{
                  padding: 16,
                  marginBottom: 16,
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  flexWrap: "wrap",
                  gap: 12,
                }}
              >
                <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
                  <button
                    type="button"
                    className={`chip ${selectedIndicator === "all" ? "chip-active" : ""}`}
                    onClick={() => setSelectedIndicator("all")}
                  >
                    All ({runData.ranked_influencers.length})
                  </button>
                  {(Object.keys(INDICATOR_LABELS) as EcosystemIndicator[]).map((ind) => (
                    <button
                      key={ind}
                      type="button"
                      className={`chip ${selectedIndicator === ind ? "chip-active" : ""}`}
                      onClick={() => setSelectedIndicator(ind)}
                    >
                      {INDICATOR_LABELS[ind]}
                    </button>
                  ))}
                </div>

                <label
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 8,
                    fontSize: 13,
                    color: "var(--text-secondary)",
                    cursor: "pointer",
                  }}
                >
                  <button
                    type="button"
                    role="checkbox"
                    aria-checked={multiPostOnly}
                    className="genesis-toggle"
                    onClick={() => setMultiPostOnly((v) => !v)}
                    aria-label="Filter multi-post commenters"
                  >
                    {multiPostOnly && (
                      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#FAFAFA" strokeWidth="3">
                        <polyline points="20 6 9 17 4 12" />
                      </svg>
                    )}
                  </button>
                  <span>Multi-post commenters only (2+)</span>
                </label>
              </div>

              {/* Ranked List Rows */}
              <div className="list-container">
                {filteredInfluencers.length === 0 ? (
                  runData.ranked_influencers.length === 0 ? (
                    <div style={{ padding: 24, display: "grid", gap: 12 }}>
                      <div style={{ fontWeight: 700, fontSize: 15 }}>
                        Stage 3 needs exported comments to run AI Analysis &amp; Ranking (Stages 4–5)
                      </div>
                      <p style={{ margin: 0, fontSize: 13, color: "var(--text-secondary)" }}>
                        LinkedIn blocks unauthenticated comment access on posts without public preview
                        comments, so Stage 3 found 0 extractable commenters on this specific result set.
                        Try widening <strong>Post Recency Window</strong> to{" "}
                        <strong>Last 6 Months</strong> or <strong>Global / Any Region</strong>, or
                        attach exported comments below.
                      </p>
                      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                        {runData.posts.length > 0 && (
                          <button
                            type="button"
                            className="btn btn-secondary btn-md"
                            onClick={handlePrefillCsvFromPosts}
                          >
                            Pre-fill CSV for These {runData.posts.length} Posts
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn btn-secondary btn-md"
                          disabled={isRunning}
                          onClick={handleRunLabeledDemo}
                        >
                          Load Labeled K12 Test Dataset (5 Posts · 10 Sample Profiles)
                        </button>
                      </div>
                    </div>
                  ) : (
                    <div style={{ padding: 32, textAlign: "center", color: "var(--text-secondary)" }}>
                      No commenters match the current filter criteria.
                    </div>
                  )
                ) : (
                  filteredInfluencers.map((inf) => {
                    const isOpen = !!expandedIds[inf.commenter_id];
                    const scoreBadgeClass =
                      inf.relevance_score >= 75
                        ? "status-completed"
                        : inf.relevance_score >= 45
                        ? "status-warning"
                        : "inline-badge";

                    return (
                      <div key={inf.commenter_id} className="list-row">
                        <div
                          style={{
                            display: "flex",
                            justifyContent: "space-between",
                            alignItems: "flex-start",
                            gap: 16,
                            flexWrap: "wrap",
                          }}
                        >
                          <div style={{ flex: "1 1 520px", display: "grid", gap: 8 }}>
                            <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                              <span
                                className="inline-badge font-code"
                                style={{ fontWeight: 700, color: "var(--text-primary)" }}
                              >
                                #{inf.rank}
                              </span>
                              <span style={{ fontWeight: 700, fontSize: 16 }}>{inf.name}</span>
                              <a
                                href={inf.profile_url}
                                target="_blank"
                                rel="noreferrer"
                                className="link-interactive font-code"
                                style={{ fontSize: 12 }}
                              >
                                LinkedIn Profile ↗
                              </a>
                            </div>

                            <div style={{ fontSize: 13, color: "var(--text-secondary)" }}>
                              Role: {inf.current_role || "not available"} · Org:{" "}
                              {inf.organization || "not available"} · Location:{" "}
                              {inf.location || "not available"}
                            </div>

                            <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                              {inf.ecosystem_indicators.length > 0 ? (
                                Array.from(new Set(inf.ecosystem_indicators)).map((ind) => (
                                  <span key={ind} className="chip chip-static">
                                    {INDICATOR_LABELS[ind]}
                                  </span>
                                ))
                              ) : (
                                <span className="inline-badge">No school-ecosystem indicators</span>
                              )}
                            </div>

                            <p style={{ margin: 0, fontSize: 14, color: "var(--text-primary)" }}>
                              {inf.match_explanation}
                            </p>

                            <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
                              <span style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                                Commented on:
                              </span>
                              {inf.commented_posts.map((ref) => (
                                <a
                                  key={`${inf.commenter_id}-pill-${ref.post_id}`}
                                  href={ref.post_url}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="inline-badge link-interactive font-code"
                                  style={{ fontSize: 11 }}
                                  title={`${ref.author}: ${ref.comment_text}`}
                                >
                                  Post 0{postIndexById[ref.post_id] ?? "?"} ↗
                                </a>
                              ))}
                            </div>
                          </div>

                          {/* Right Score & Traceability Summary */}
                          <div
                            style={{
                              display: "flex",
                              flexDirection: "column",
                              alignItems: "flex-end",
                              gap: 8,
                              minWidth: 210,
                            }}
                          >
                            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                              <span className={scoreBadgeClass} style={{ fontWeight: 700 }}>
                                Score {inf.relevance_score.toFixed(1)} / 100
                              </span>
                              <span className="inline-badge font-code">{inf.confidence}</span>
                            </div>

                            <div
                              className="font-code"
                              style={{ fontSize: 12, color: "var(--text-secondary)" }}
                            >
                              Fit {inf.school_ecosystem_fit}/40 · Auth {inf.authority_and_reach}/30 ·
                              Intent {inf.engagement_intent}/30
                              {inf.multi_post_bonus > 0 ? ` · +${inf.multi_post_bonus} multi` : ""}
                            </div>

                            <button
                              type="button"
                              className="btn btn-ghost btn-sm"
                              onClick={() => toggleExpanded(inf.commenter_id)}
                            >
                              {isOpen
                                ? "Hide matched posts"
                                : `View ${inf.commented_posts.length} matched post${
                                    inf.commented_posts.length === 1 ? "" : "s"
                                  }`}
                            </button>
                          </div>
                        </div>

                        {/* Traceability Drawer: Exact post(s) & comment text */}
                        {isOpen && (
                          <div
                            className="panel"
                            style={{
                              marginTop: 12,
                              padding: 12,
                              background: "var(--bg)",
                              display: "grid",
                              gap: 10,
                            }}
                          >
                            <div className="overline">Post-to-Commenter Traceability</div>
                            {inf.commented_posts.map((ref) => (
                              <div
                                key={`${inf.commenter_id}-${ref.post_id}`}
                                style={{
                                  paddingBottom: 8,
                                  borderBottom: "1px solid var(--border)",
                                  fontSize: 13,
                                }}
                              >
                                <div
                                  style={{
                                    display: "flex",
                                    justifyContent: "space-between",
                                    gap: 12,
                                    flexWrap: "wrap",
                                    marginBottom: 4,
                                  }}
                                >
                                  <span style={{ fontWeight: 700 }}>{ref.author}</span>
                                  <a
                                    href={ref.post_url}
                                    target="_blank"
                                    rel="noreferrer"
                                    className="link-interactive font-code"
                                    style={{ fontSize: 12 }}
                                  >
                                    {ref.post_url}
                                  </a>
                                </div>
                                <div style={{ color: "var(--text-secondary)" }}>
                                  &ldquo;{ref.comment_text}&rdquo;
                                </div>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
            </section>
          </>
        )}

        {/* Run History */}
        <section id="history" className="section-block" style={{ paddingTop: 16 }}>
          <h2 className="subhead" style={{ marginBottom: 16 }}>
            Recent Discovery Runs
          </h2>
          {history.length === 0 ? (
            <div className="panel" style={{ padding: 20, color: "var(--text-secondary)", fontSize: 14 }}>
              No saved runs yet. Click <strong>Run Discovery</strong> above to execute the pipeline.
            </div>
          ) : (
            <div className="list-container">
              {history.map((item) => (
                <div
                  key={item.run_id}
                  className="list-row"
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: 12,
                    flexWrap: "wrap",
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 700, fontSize: 14, display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
                      <span>&ldquo;{item.phrase}&rdquo;</span>
                      <span className="inline-badge font-code">{item.data_mode}</span>
                      <span className="inline-badge">{TARGET_PERSONA_LABELS[item.target_persona] || item.target_persona}</span>
                      <span className="inline-badge font-code">{item.ranking_priority}</span>
                      {item.region !== "global" && (
                        <span className="inline-badge">{REGION_LINKEDIN_LABELS[item.region] || item.region}</span>
                      )}
                    </div>
                    <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                      {item.post_count} posts · {item.influencer_count} influencers ·{" "}
                      {new Date(item.created_at).toLocaleString()}
                    </div>
                  </div>
                  <div style={{ display: "flex", gap: 8 }}>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => handleSelectRun(item.run_id)}
                    >
                      Load Run
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={() => handleDeleteRun(item.run_id)}
                    >
                      Remove
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      </main>
    </div>
  );
}
