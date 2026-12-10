# Known issues

Last reviewed: 2026-12-10. Items are open unless stated otherwise.

## Deployment and operations

- There is no public hosted deployment. An earlier Vercel deployment was removed. Railway,
  mentioned in `AGENTS.md` and `docs/`, was the plan and was never used.
- The maintainer's own instance runs a local PostgreSQL/PostgREST variant that is **not in
  this repository** yet. Behaviour and fixes there may differ from this code.
- `@vercel/analytics` and `@vercel/speed-insights` are still wired into the web layout and
  do nothing useful outside Vercel.
- No failure alerts, no worker heartbeat, no "last updated" time in the UI.
- G2B collection looks back 2 hours: a longer outage leaves a gap until a manual run with a
  larger lookback.
- The migration `20261210090000_company_onboarding_rpc.sql` has only been exercised on an
  in-memory Postgres, not on Supabase.

## Security

- The sign-up approval gate is enforced by the web proxy only. A signed-in user whose
  company is not approved can still read data through the database API.
- The G2B and award collectors send the API key over plain HTTP.
- No Content-Security-Policy or other security response headers; no rate limiting in the app.
- Development dependencies still have published advisories (`npm audit`); the production
  tree had none on 2026-12-10 (`npm audit --omit=dev`).
- The privacy page has placeholder values for the contact person and effective date.
- Test sample values replaced on 2026-12-10 remain in earlier git history.

## Data correctness

- AI-use policy for contests is pattern matching and answers `UNKNOWN` often. Rows analyzed
  before the 2026-12 fix keep their old values until recomputed.
- Contest date parsing fails or misreads some forms: `2026.12.2까지` (read as start and
  end), `2026.12.20 ~ 1.5` (year not rolled over), `~ 12. 15.(화)까지` (not parsed).
- Contest status is computed at collection time and not refreshed for rows that drop out of
  the search results.
- Contest eligibility classes cannot answer "can an individual apply?".
- Support program deadlines are dates only; a closing time such as 18:00 is dropped.
- The analysis `summary` is model text with no grounding check.
- Match scores treat missing requirements as satisfied, so scores cluster when the notice
  says little. Only list metadata is analyzed; attached request documents are not read.

## Data terms

- Re-use terms for the 기업마당 API and for the data.go.kr notice board are unconfirmed -
  see `docs/DATA_SOURCES.md`.
