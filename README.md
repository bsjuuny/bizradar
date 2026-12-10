# BizRadar

[한국어](README.ko.md)

A self-hosted tool that collects Korean public-sector IT tenders, government support
programs and official contests, and scores them against a company profile. It was built
for small IT/SI companies (5-50 people). It is an MVP.

**Status:** no public hosted service. You run the web app and the worker yourself. It is
not an official service of any of the data providers. What does not work yet is listed in
[KNOWN_ISSUES.md](KNOWN_ISSUES.md).

## What is implemented

| Area | Notes |
|---|---|
| G2B (나라장터) tender and award collection | needs data.go.kr API keys |
| Support programs: K-Startup and 기업마당 | duplicate announcements across sources are collapsed |
| Contests from the data.go.kr notice board | HTML parsing; limited, see known issues |
| Contest AI-use policy | rule-based, answers `UNKNOWN` when unclear |
| Analysis with a local LLM (Ollama) | extracted values are checked against the notice text; the summary is not |
| Match score | deterministic rules, no LLM |
| Web: sign-up with approval, search, saved items, watch conditions, review queue | |
| Telegram digest for watch conditions | needs your own bot |

Not implemented: eligibility verdicts for support programs, market trend reports, and an
individual-applicant mode ([design only](docs/INDIVIDUAL_APPLICANTS.md)).

Tests run offline with fixtures and mocks. They do not show that a live integration works.

## Structure

```
apps/web/     Next.js - reads the database, never calls the LLM
worker/       Python - collectors, analysis, matching, scheduler (run under PM2)
supabase/     SQL migrations (RLS included) and an RLS script for a linked project
fixtures/     sample API responses for DATA_MODE=mock (identifiers pseudonymized)
docs/         architecture, database, pipeline, data sources, testing
```

The web app and the worker only share the database (Supabase Postgres + Auth). See
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Setup

You need Node 24, Python 3.12+, a Supabase project of your own, and optionally Ollama with
`qwen3.5:9b`.

```bash
# database: review, then apply all migrations to YOUR project
npx supabase link
npx supabase db push --dry-run
npx supabase db push

# web
cd apps/web
npm ci
# create .env.local from ../../.env.example
npm run dev

# worker (repository root)
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"      # macOS/Linux: .venv/bin/python
# create the worker env file from .env.worker.example
pm2 start ecosystem.config.cjs
```

New companies start as pending. Set `ADMIN_EMAILS` for the web app to approve them at
`/admin`. Contest features are on unless `FEATURE_CHALLENGE=false`; read
[docs/DATA_SOURCES.md](docs/DATA_SOURCES.md) before enabling them on a public instance.

## Checks

```bash
ruff check worker && ruff format --check worker && pytest && mypy worker
cd apps/web && npm run lint && npm run typecheck && npm run test:run && npm run build
```

`npm run test:e2e` and `supabase/tests/test_rls_phase1.py` create and delete data in a
real project. Do not point them at production.

## Data and security

- Sources, terms and what is still unconfirmed: [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md)
- Reporting vulnerabilities: [SECURITY.md](SECURITY.md)

## License

Copyright 2026 bsjuuny. The code in this repository is licensed under
[AGPL-3.0-only](LICENSE). If you run a modified version as a network service, the license
requires you to offer its source to the users of that service.

The license covers **this repository's code only**. Collected public data, announcement
texts, and the original source data inside `fixtures/` are excluded and remain under each
provider's terms ([docs/DATA_SOURCES.md](docs/DATA_SOURCES.md)). Third-party components:
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
