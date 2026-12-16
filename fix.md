# Fix list: EDXSO LinkedIn School Influencer Discovery Tool

This list comes from reviewing the assignment PDF, README, `vercel.json`, `.gitignore` and `genesis-DESIGN.md`. The source code was not reviewed, so inspect the code before changing it.

## Rules for whoever applies this (person or coding agent)
- Never invent LinkedIn profiles, comments, counts or results.
- Do not scrape LinkedIn or bypass login, CAPTCHA or rate limits.
- Never commit `.env`, API keys, the database or real people's data.
- If an item is already handled in the code, say so and leave it.
- After each fix, run `cd backend && uv run pytest -v`. For UI changes, also run `cd frontend && npm run build`.

## Priority 1: can fail the assignment

### 1. Complete commenter list
**Risk:** Tavily may return only some of a post's public comments (not confirmed).
- [ ] Open each of the 5 posts and note the comment count, including replies (manual operator step during final demo prep).
- [ ] Manually copy any hidden behind-login commenters into a CSV: `post_url,commenter_name,profile_url,comment_text,current_role,organization,location,headline_or_bio,comment_date` using the columns in `sample_supplied_comments.csv`.
- [x] Import with `--comments-file`, and verify the UI offers the same CSV/JSON import + file upload.
- [x] Show `"captured X of Y comments"` for each post, counting raw captured comments (`raw_comment_count`) before deduplicating people.

**Done when:** every visible commenter appears once, with all the posts they commented on.

### 2. Sample data must not mix with real data
- [x] Verified `sample_supplied_comments.csv` contains clearly labeled `(Sample)` template rows (no real individuals).
- [x] Updated README command 4 so `sample_supplied_comments.csv` is run only under `--mode supplied_only --ai-mode deterministic_test` (never combined with `tavily_supplied` live posts) and restored `backend/data/k12_test_dataset.json` to synthetic labeled sample profiles so zero real people's data is committed to GitHub.

**Done when:** no live export contains a test profile.

### 3. Deployment storage
**Problem:** SQLite does not persist reliably across cold starts on Vercel.
- [x] Kept live **Vercel Services** deployment (`vercel.json`) with encrypted Vercel env vars and writable `/tmp/discovery.db`, and explicitly documented this ephemeral storage caveat + local `./data/discovery.db` instructions in `README.md` and `docs/technical_note.md` (with Neon Postgres migration path noted for permanent cloud persistence).

## Priority 2: affects the score

### 4. Phrase match
- [x] Check each post against the entered phrase via `_classify_phrase_match`.
- [x] Label each post `exact` (`Exact phrase`) or `related` (`Related topic`) in backend schemas, Stage 2 UI cards, and CLI output.

### 5. Recent posts
- [x] Search the last 60 days first; widen up to `max_age_days` only if fewer than 5 matching posts are found, and display `search_window_used`.
- [x] Show each post's resolved date, displaying `unknown` rather than guessing when unavailable.

### 6. Ranking output
- [x] For each commenter show name, profile URL, role, organisation, location, school-ecosystem indicators, score and explanation.
- [x] Leave missing fields explicitly as `"not available"` in UI, CLI, and CSV exports.
- [x] Record `ai_mode` and `model_name` (whether Groq or `deterministic_test` produced each score) in UI provenance and CSV exports.
- [ ] Demo with `--ai-mode groq_qwen`. The model is a preview, so test it on recording day.

### 7. Job mode
- [x] Documented in `docs/technical_note.md` that **Post Discussion** is recommended for commenter extraction demos (while keeping Job / Hiring mode functional for company-follower discovery).

## Priority 3: submission

### 8. README and technical note
- [x] Updated `docs/technical_note.md` covering architecture, data retrieval, AI method, preference-aware ranking logic, limitations and setup.
- [x] Stated the data access limitation accurately matching our live Tavily + CSV/JSON implementation.
- [x] Added GitHub, live Vercel, and Google Drive demo video links to `README.md`.

### 9. Sample output
- [x] Added `sample_output/` (`sample_k12_results.csv` and `sample_k12_results.json`) generated from the synthetic labeled test fixture (`labeled_test_dataset`).
- [ ] Send the live real export privately to the reviewer (do not commit real people's profiles to GitHub).

### 10. Design file
- [x] Applied WCAG contrast fixes in `frontend/src/app/globals.css` and `frontend/src/app/page.tsx` (`#6B6B6B` text instead of `#9C9C9C`; `#4F46E5` behind white button/active-chip text) while leaving `genesis-DESIGN.md` untouched per user decision.

### 11. Demo video (5–10 minutes)
Uploaded to Google Drive (https://drive.google.com/file/d/1OM1pFBoLv5sWI5R6wDY-7TSoJCCnkBnp/view?usp=sharing — `9m 41s`, `1920x1080` MP4 built via `scripts/generate_demo_video.mjs` with ElevenLabs `eleven_v4` George voiceover + live Vercel UI captures + presentation slides):
- [x] Phrase input
- [x] Post discovery
- [x] Commenter extraction and coverage counts
- [x] AI analysis, ranking and explanations
- [x] CSV/JSON export with post-to-commenter traceability
- [x] The data access limitation
