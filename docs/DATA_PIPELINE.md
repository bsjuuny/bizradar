# Data Pipeline

## Status: G2B collector (Phase 2), Project UI (Phase 3), AI analysis (Phase 4), and the
Match Engine (Phase 5) all implemented and live-verified. BizInfo/K-Startup land in
Phase 6 - see below for what's actually built vs. still just interface/design.

## Project UI (implemented, Phase 3; category/analysis display added Phase 4)

`apps/web/src/app/(app)/opportunities/` reads `opportunities` (+ an embedded
`project_analyses` on the detail page) directly (RLS: any authenticated user can
`select`) - no API route needed, Server Components query Supabase straight from
`apps/web/src/lib/opportunities.ts`. List page: paginated (20/page), substring search
over title/organization (`pg_trgm` + literal `imatch` - see `docs/DATABASE.md`'s Phase 3 gotchas
for why not plain full text search), a category filter tab (전체/IT 관련/IT 무관/미분류)
and badge per row, empty/loading/error states via Next's
`loading.tsx`/`error.tsx`/`not-found.tsx` file conventions. Detail page: full field
breakdown, an "AI 분석" section when a `SUCCESS` analysis exists (project type,
technology chips with confidence, roles/requirements/risks), and a link back to the
나라장터 원문.

## Collector interface

`worker/collectors/base.py:BaseCollector[TNormalized]` - subclassed once per source.

```python
class BaseCollector[TNormalized: BaseModel](ABC):
    def collect(self) -> Iterable[RawRecord]: ...      # may raise CollectorError
    def normalize(self, raw: RawRecord) -> TNormalized: ...
    def validate(self, normalized: TNormalized) -> bool: ...
    def persist(self, normalized: TNormalized) -> None: ...
    def run(self) -> CollectorRunResult: ...            # template method, see below
```

`run()` isolates per-record failures (bad record -> logged + counted in
`CollectorRunResult.errors`, batch continues). A `collect()` failure (network down, rate
limited) is the caller's problem - the scheduler must catch it per-job so one source
outage doesn't cancel other jobs (`worker/scheduler/`). Every collector must handle:
timeout, retry, pagination, empty response, malformed response, rate limiting, duplicate
response, network failure, unexpected schema.

## G2B collector (implemented, Phase 2)

`worker/collectors/g2b.py:G2BCollector` - `getBidPblancListInfoServc` (용역/service bid
announcements only; IT/SI projects are classified there, not 물품/공사/외자).

```
http://apis.data.go.kr/1230000/ad/BidPublicInfoService/getBidPblancListInfoServc
```

Two live gotchas worth knowing before touching this file (full detail in
`docs/TROUBLESHOOTING.md`):

- The path has an `ad/` segment that's easy to miss - without it the API returns a
  generic "service does not exist" error, not a 404.
- data.go.kr issues an already-URL-encoded ("Encoding") service key. Passing it through
  `httpx`'s param encoding (or `curl --data-urlencode`) double-encodes it and auth fails
  with a misleading "unregistered service key" error - append it to the URL as-is.

Pagination, retry (timeout/transport errors and HTTP 429), and duplicate-response
dedup are handled in `collect()`; a missing/unrecognized response schema, non-JSON body
(HTML error pages happen), and the legacy `OpenAPI_ServiceResponse` error envelope are
all handled in `parse_response_body()` without crashing. `max_records` exists
specifically for small live-mode test runs (section 46 of the original spec) - never set
it in the scheduled job (`worker/jobs/g2b_job.py`, hourly, 2-hour lookback window).

`inqryBgnDt`/`inqryEndDt` are KST wall-clock time with no offset. The window is computed
in Asia/Seoul and `G2BCollector` converts any aware value with `to_seoul()` before
formatting. Until 2026-10-12 the job passed aware UTC values that were formatted as-is,
so every run queried a window nine hours in the past: nothing was lost, but notices
arrived nine hours late (collection peaked overnight, ~0 during office hours) and
morning notices missed the 09:00 digest. Every run logs the window it queried
(`window_start`/`window_end` on `g2b job finished` and on the failure line), and an HTTP
error carries the status code and the start of the response body - data.go.kr explains
key/quota failures only there (e.g. `SERVICE_KEY_IS_NOT_REGISTERED_ERROR` behind a 403).
A missed stretch (downtime, or a fix to the window like this one) is backfilled with a
one-off run; upserts are idempotent:

    python -m worker.jobs.g2b_job --lookback-hours 12   # repo root, reads the vault

The same nine hours also hit the stored `posted_at`/`bid_close_at`/`open_at` until
2026-10-12: G2B's naive KST strings were written to `timestamptz` without an offset, so
Postgres stored them as UTC (a 12:00 deadline displayed as 21:00 KST, the queue kept a
notice open nine hours past its deadline). `_parse_datetime` now returns Asia/Seoul-aware
values, and `20261012100000_g2b_timestamps_kst.sql` rewrote the 27,764 rows stored before
that, re-derived from `raw_payload` and only where the stored value was the raw string
read as UTC (idempotent). Consumers read these as real instants: dates are taken in
Asia/Seoul (`apps/web/src/lib/format.ts` `formatDate`/`seoulDateKey`,
`worker/jobs/digest_job.py` `_parse_deadline`) - never by slicing the ISO string, which
gives the UTC day.

Verified live end-to-end (2026-08-07): real API -> real `opportunities` table, Korean
text intact, re-running the same window upserts in place (row count unchanged, only
`updated_at` moves) - see `docs/VERIFICATION_REPORT.md`.

## G2B award results (implemented and live-API verified 2026-08-25)

Bid announcements contain the award method and planned opening time, not the final
winning company. `worker/collectors/g2b_awards.py:G2BAwardCollector` therefore uses the
separate official public-data-standard operation:

```text
http://apis.data.go.kr/1230000/ao/PubDataOpnStdService/getDataSetOpnStdScsbidInfo
```

Set `G2B_AWARD_API_KEY` in `.env.worker` after applying for
`조달청_나라장터 공공데이터개방표준서비스`. The award job is deliberately
independent of `G2B_API_KEY`: without the new key it logs a skip every six hours and the
existing announcement/analyze/match jobs continue unchanged. It queries `bsnsDivCd=5`
(용역) by a twelve-hour overlapping opening-time window, paginates, and upserts to
`g2b_award_results` by notice/order/classification/rebid identity.

Project Radar looks up the newest result using `bid_ntce_no` + `bid_ntce_ord` and shows
winner name, award amount/rate, planned price, participant count, and opening time. The
raw response is retained for reparsing. Award lookup is enrichment: a missing migration,
upstream failure, or notice processed outside G2B never hides the original opportunity.

The request shape and both legacy/current response-field aliases are covered by offline
tests. A real Encoding key was also verified against the live service on 2026-08-25:
authentication succeeded and one final-award row normalized with its winner, amount,
rate, planned price, and opening timestamp populated.

## Notice-thread deduplication (implemented 2026-08-09)

`(source, external_id)` uniqueness (below) stops the *same* G2B notice from being
ingested twice, but doesn't stop the *same underlying procurement* from appearing as
multiple rows - found live, browsing real collected data: a single 한국해양과학기술원
project appeared as 7 rows, because G2B itself re-issues a **brand new bidNtceNo** each
time an agency cancels and re-announces (재공고, linked back to the previous number via
`befBidBbancNo`), and increments **bidNtceOrd under the same bidNtceNo** for corrections
(변경공고) - both legitimate, distinct G2B records, not a collector bug.

`worker/collectors/g2b.py:normalize()` now also extracts `bid_ntce_no`, `bid_ntce_ord`
(int, not the raw zero-padded string), and `ntce_kind_nm` from `raw_payload` into their
own `opportunities` columns. The `opportunities_current` view (`supabase/migrations`)
shows only the current state of each notice thread: the row with the max `bid_ntce_ord`
per `bid_ntce_no`, excluding threads whose latest revision is a cancellation
(`ntce_kind_nm = '취소공고'`) - a cancelled thread's live successor, if any, is a
different `bid_ntce_no` and already its own separate row. Rows with `bid_ntce_no` null
(not yet backfilled, or a future non-G2B source) pass through unfiltered rather than
being dropped.

The web app (`apps/web/src/lib/opportunities.ts`) reads `opportunities_current`, not the
raw table, for both the list and detail views, and `worker/repositories/
project_analyses.py:get_pending_opportunities()` / `worker/repositories/
match_scores.py:get_analyzed_opportunities()` do the same, so a superseded/cancelled
revision never consumes an `analyze_job` Ollama call or a `match_job` cycle for a row
Project Radar will never display. The raw `opportunities` table keeps every historical
revision - nothing is deleted, only filtered at read time.

Verified live: the 7-row 한국해양과학기술원 chain above collapsed to exactly 1 row (the
still-open notice); across the full real dataset (3,634 rows at the time), 571 rows were
superseded/cancelled revisions, leaving 3,063 current opportunities.

A general word-boundary heuristic for the rule filter's "AI" keyword was tried in the
same investigation (to fix "AI타워ㆍ지하주차장 신축공사 폐기물처리용역", a waste-disposal
notice misclassified `LIKELY_IT` because "AI타워" is a building name) and reverted after
testing against the same 3,634 real titles - it also flipped genuinely AI-relevant titles
like "의료AI", "비전AI 기반 지능형 문화관람 서비스 시범 구축", and "Physical AI용 3D
LiDAR..." to non-IT, which is the worse failure mode this filter is deliberately biased
against (see `worker/ai/rule_filter.py`'s module docstring). The shipped fix is a narrow,
explicit exception for the one confirmed phrase instead.

## Idempotency

Unique key: `(source, external_id)` - for G2B, `{bidNtceNo}-{bidNtceOrd}`. Re-running a
collector for the same window must not create duplicate `opportunities` rows - it
upserts. `content_hash` (sha256 of the canonicalized raw item) is stored on every row;
`worker/repositories/project_analyses.py:get_pending_opportunities()` compares it against
`project_analyses.analyzed_content_hash` to skip re-analysis when nothing changed -
verified live: a second `analyze_job.run()` against unchanged data made zero Ollama
calls.

## RAW -> NORMALIZED -> ANALYZED -> MATCHED

The AI stage (`ANALYZED`) never overwrites `RAW` or `NORMALIZED` columns - each stage is
its own set of columns/tables so a bad AI run is recoverable by re-analyzing the same
normalized input.

## Project filtering (implemented, Phase 4)

`worker/ai/rule_filter.py:classify(title, procurement_category)` buckets every G2B notice
into `NON_IT` / `LIKELY_IT` / `UNKNOWN` - called from `G2BCollector.normalize()` at
collection time (not a separate job), so `opportunities.category` is set the moment a row
is written. Biased toward `LIKELY_IT` on purpose: a false positive costs one wasted ~60s
Ollama call, a false negative silently drops a real IT opportunity, which is the worse
failure for a product whose job is finding IT projects.

Two independent signals, in this order:

1. **G2B's own procurement classification** (`pubPrcrmntClsfcNm` ->
   `procurement_category`), when it is one of the unambiguously information-systems
   classes in `_IT_PROCUREMENT_CATEGORIES`. An agency picked this from a controlled list,
   so it outranks anything inferred from title wording - including the non-IT keyword
   list (a 정보시스템개발서비스 contract that mentions 급식 is still IT). This is the only
   signal that catches an IT project whose title contains no technology word at all.
2. **Title keyword substrings**, for the many real IT notices whose official class is a
   generic catch-all (`기타기술용역`, `기타사업지원서비스`) or is outright wrong - e.g.
   data.go.kr tagged "양자내성암호 시범전환 사업 공인시험 위탁" as "학술연구 및 기타 서비스";
   the keywords catch it anyway. The class signal only ever *promotes*, never suppresses.

The class list was picked from measured data, not intuition (2026-09-17, all 15,944 live
current opportunities): every class in it already classified 60-78% `LIKELY_IT` from title
keywords alone with **zero** `NON_IT` rows, so the leftover `UNKNOWN` rows in those classes
are the keyword filter's blind spot rather than a different kind of contract. Classes that
*look* IT but are genuinely mixed in real titles are deliberately excluded and listed with
their reasons in `_IT_PROCUREMENT_CATEGORIES`' comment - `측량용역` (physical land
surveying), `공간정보DB구축서비스` (the same surveying work under a GIS-sounding name),
`디지털콘텐츠개발서비스` (video/exhibition production), `데이터서비스` (mostly 기록물 스캔
labor), `정보화교육서비스` (초등학교 컴퓨터교실 운영),
`정보통신설계용역`/`정보통신감리용역` (정보통신공사업 cabling work - the largest excluded
bucket at 27 rows, flip it if 정보통신공사 counts as in-market), `유선/무선통신서비스`
(회선 임차), and copier/printing classes.

**That LIKELY_IT-rate statistic is necessary but not sufficient, and treating it as
sufficient shipped a bug.** `공간정보DB구축서비스` passed it convincingly (60% LIKELY_IT,
zero `NON_IT`) and was included in the first version; a user then reported obvious non-IT
results. Reading the titles it actually promoted showed 토지적성평가용역, 공공측량 및
도로대장 작성, 지하시설물도 작성, 지적재조사 도면정비, 맨홀 라이다 측량 - land-surveying
contracts, exactly what `측량용역` is excluded for. The class was removed and 22 rows
reverted to `UNKNOWN`; genuine geospatial IT still reaches `LIKELY_IT` via the `GIS` title
keyword, so nothing real was lost. **Before adding a class, audit the rows it would promote
on its own** - the ones where `classify(title)` alone is not `LIKELY_IT` but
`classify(title, class)` is - and read those titles, rather than trusting the rate.

**`category` is computed once, at collection time, so a rule-filter change does not touch
rows already in the table** - they keep whatever the old rules gave them, and the
`/opportunities` "IT 관련" tab keeps showing the old answer. Any change here needs a
re-classify pass over the existing corpus (re-run `classify` over `opportunities`' `title`
+ `procurement_category` and update the differing rows; do it on the raw table, all
revisions, since a superseded revision can become current again). Measured for the
two-signal change above: 440 of 19,087 rows moved - 426 `UNKNOWN` -> `LIKELY_IT`
recoveries, plus 14 genuine false positives removed by the new `무대시스템`/`시스템에어컨`
exceptions (festival stage rigging and HVAC equipment, where "시스템" had fused onto
non-software kit). The first pass moved 462 rows; pulling `공간정보DB구축서비스` back out
reverted 22 of them, which is the difference.

`UNKNOWN` sampling for AI analysis is NOT_IMPLEMENTED - only `LIKELY_IT` reaches Ollama
right now, which is exactly why a false negative here is invisible rather than merely
imprecise: an IT notice left `UNKNOWN` is never analyzed and never scored.

## AI provider (implemented, Phase 4: OllamaProvider)

`worker/ai/base.py:AIProvider` - `classify_project`, `extract_project`,
`summarize_project`, `extract_support_conditions`. `worker/ai/schemas.py` splits this
into `ProjectExtraction` (what the LLM actually generates - no provenance) and
`ProjectAnalysis` (`ProjectExtraction` + `model`/`model_version`/`prompt_version`/
`analyzed_at`, added by the caller, not the provider).

`worker/ai/ollama_provider.py:OllamaProvider` is the only implementation. It calls
Ollama's `/api/generate` with `format: <json_schema>` (JSON-schema-constrained decoding,
not just `format: "json"`) - verified live before writing the provider: a real call
against `qwen3:8b` for a real G2B title returned valid, schema-conforming JSON with
correct Korean text on the first try. `classify_project`/`summarize_project` delegate to
`extract_project` rather than using separate prompts, since nothing in this pipeline
calls them standalone yet - building two more untested prompt/schema pairs for code paths
nothing exercises wasn't worth it. `extract_support_conditions` raises
`NotImplementedError` (Phase 6).

AI output is never written to the DB unvalidated. Validation failure gets exactly one
repair attempt (a second prompt including the validation error); a second failure raises
`AIProviderError`, and the job records `project_analyses.status = FAILED` with the error
message - no infinite retry. The repair path itself is covered by offline tests
(`worker/tests/test_ollama_provider.py`) with a mocked transport, not live - reliably
forcing a real model to produce invalid JSON on demand isn't practical, so the live
verification covers the success path and the mocked tests cover repair/failure.

**Known limitation, not a bug**: analysis quality is limited by input richness. The
worker only sends title + organization + budget to the model (no full announcement body
- G2B's list API doesn't return long-form specs, only links to attached PDF/HWP
documents, and parsing those is out of MVP scope per the original spec's exclusions).
Real live output for "양자내성암호 시범전환 사업 공인시험 위탁" came back with
`technologies: []` and a summary that just restates the title - correct behavior for
thin input, not a broken extraction. Richer analysis would require fetching and parsing
the linked spec documents, which is future work, not Phase 4 scope.

Also observed live: the first Ollama call after the service starts is slow (~61s, cold
model load); subsequent calls with the model already resident in memory were much faster
(~9s in the same session). `REQUEST_TIMEOUT_SECONDS = 300` in `ollama_provider.py`
accounts for the cold-start case.

### Grounding (2026-10-31, prompt v5)

With that thin input, qwen3.5:9b still filled the fields it was asked for: of 4,024
analyses, 1,529 (38%) had `required_qualifications`, 492 technologies and 70
`min_experience_years`, none present in the input, and "AI" in a title made it AI_ML
(779 of 899, including 행사·연수·영향평가 notices). Those values feed the match score and
the market stats. `worker/ai/analysis_grounding.py` now runs on every extraction before
it is saved: list items and experience years survive only if they literally appear in
the prompt text (qualifications must also name one - 인증/등록/면허/...), and title
keywords set project_type ahead of the model (행사 → OTHER unless the title also builds a
system, 감리/ISP/영향평가 → CONSULTING, pure 유지보수/유지관리 → MAINTENANCE, AI_ML only with
an AI word in the title). Qualifications also need a bidder cue in the source (보유,
참가자격, 이상, ...) - "ISMS-P 인증 대응 시스템 구축" is the deliverable, not a requirement;
experience needs "N년 이상"/"경력 N년", so a contract term like "유지보수(3년)" is not one;
Latin technology names need a word boundary ("Go" is not in "Google").
Stored rows are re-grounded without Ollama by
`python -m worker.jobs.analysis_reground --dry-run` then without `--dry-run`; run it after
every change to the grounding rules, with the worker stopped. The model's own answer is
kept in `project_analyses.model_output` (migration 20261031100000) and reground works from
that, so fixing an over-reaching rule and re-running restores what it had overridden -
the first rules turned "사이버연수원 클라우드 서비스 전환" and "유등축제 AI플랫폼 개발" into
OTHER, which before this column could only be undone from a pre-run dump. Rows analyzed
before the column existed were backfilled from that dump (local DB, all 4,793 SUCCESS
rows); a row without `model_output` falls back to its stored columns. Result (local DB, 2026-10-31): 2,506 of
4,793 rows changed, qualifications/experience empty everywhere, technologies kept on 133
rows (mostly AI, GIS, ISMS-P - a few title words like "감리" still slip through).

Measured on 12 random notices with the v5 prompt: project_type right on all 12; the
model still invented a qualification on 10 of them, all removed by grounding. An earlier
v5 draft that listed CONSULTING first in the type hints pulled 7 of 12 to CONSULTING
("구축 용역", "기능 개발") - keep the per-type definitions even-handed.

## Match Engine (implemented, Phase 5: rule-based, no LLM)

`worker/matching/engine.py` - pure functions, no I/O, no DB access. 100 points total:
Technology 30, Business Type 20, Budget 15, Experience 15, Qualification 10, Region 5,
Schedule 5. Total and per-category scores are both stored in `match_scores`
(`total_score` is a Postgres generated column - see `docs/DATABASE.md`).

Core design rule, applied consistently across all 7 categories except one deliberate
exception: if the opportunity has no requirement in a category, the company gets full
credit for that category; if the opportunity has a requirement and the company has no
data for it, the company gets zero. **Budget is the exception** - a company with no
`budget_min`/`budget_max` set is treated as "flexible" (full credit), not "unknown"
(zero), since most companies won't bother narrowing their range and shouldn't be
penalized for it.

- **Technology (30)** - proportional: `(matched required techs / total required techs) *
  30`. No requirement -> full 30.
- **Business Type (20)** - `companies.business_type` is free text, not an enum (see
  `docs/DATABASE.md`'s Phase 5 gotchas), so this is keyword fuzzy-matching via
  `BUSINESS_TYPE_KEYWORDS`, not exact comparison. No requirement, or opportunity type is
  `OTHER`/unset -> full 20.
- **Budget (15)** - full credit if the opportunity's budget falls inside
  `[budget_min, budget_max]`, or if the company hasn't set a range (flexible, see above).
- **Experience (15)** - binary: `company.experience_years >= required`. No requirement ->
  full 15.
- **Qualification (10)** - binary: every required qualification must be a subset of the
  company's qualifications (`required.issubset(company.qualifications)`) - partial credit
  is not given, since a missing single required certification is a real disqualifier in
  practice. No requirement -> full 10.
- **Region (5)** - substring match against `region_restriction`, or the opportunity says
  "제한 없음" -> full 5.
- **Schedule (5)** - proportional based on days until `bid_close_at`;
  `SCHEDULE_COMFORTABLE_DAYS = 7` or more -> full 5. No deadline -> full 5.

Boundary values are covered by explicit tests in `worker/tests/test_match_engine.py` (20
tests total): 49/50/64/65/79/80/100, plus named scenarios (완전 일치/기술 일부 일치/예산
범위 초과/지역 불일치/경험 없음/조건 부족).

`worker/jobs/match_job.py` recomputes every `(company, analyzed opportunity)` pair on
every run (scoring is fast and deterministic) and upserts into `match_scores` via
`worker/repositories/match_scores.py`. Scheduled every 15 minutes in
`worker/scheduler/main.py`.

Writes only the pairs whose score changed, 500 rows per request (2026-10-15). It reads the
stored scores first (paged, ~7 requests) and compares the 7 category scores rounded to 6
decimals. Before this every pair was its own upsert: 5,898 requests per run, ~570k a day,
~97% of the worker's Supabase traffic - while ~95% of scores were unchanged (live
2026-10-15: 5,949 same, 333 changed, all `schedule_score` drifting as deadlines near).
If the stored scores can't be read, every pair is written as before. A failed chunk is
retried row by row; after 5 failures in a row the rest are counted failed unattempted.
`match job finished` logs `computed`, `written`, `unchanged`, `failed`. `computed_at`
therefore now means "last time the score changed", not "last run" - nothing reads it.

**Local cache (2026-10-18).** Reading every analysis, opportunity and stored score from
Supabase on every 15-minute run used up the free plan's monthly egress quota: on
2026-10-18 Supabase started answering every request with 402 `exceed_egress_quota` and
the whole worker stopped. The job now keeps a SQLite copy of its inputs and the scores it
last wrote (`worker/repositories/match_cache.py`, file at `match_cache_path`, default
`.worker-state/match_cache.sqlite3`, gitignored). A normal run reads only the
`project_analyses` rows whose `updated_at` is at or after the last watermark minus 10
minutes, plus the analyzed opportunities whose own `opportunities` row changed since a
second watermark (a deadline extended, a budget corrected - added 2026-10-31; before, a
deadline extension kept `schedule_score` 0 for up to a day). Everything is re-read once
every 24 hours (`refresh` in the log: `full` or `incremental`), which is what picks up a
superseded revision (the old row isn't updated, a new one is inserted) or a `match_scores`
row removed by a cascade. Scores are recorded in the copy only after the upsert succeeds,
so a failed pair is retried next run. If stored scores can't be read during a full
refresh, the cached ones are used and the refresh is retried next run.

An opportunity that stops being scoreable - its re-analysis FAILED, or it left
`opportunities_current` - has its `match_scores` rows deleted (log: `match: deleted scores
of opportunities no longer scoreable`), on the incremental read that sees it and on every
full refresh for anything left over. Until 2026-10-31 nothing deleted them and the web
kept showing the last score; the first run removed 690 such rows (345 opportunities) from
the local DB. The delete happens before the watermark moves, so a failed delete is
retried next run.

Deleting the file is safe: it costs one full refresh. The cache rebuilds itself when
sqlite can't read the file (on open; a failure mid-run deletes it for the next run) or
when it was written by an older layout (`SCHEMA_VERSION` in `match_cache.py` - bump it
whenever a table's columns change).

All worker writes also send `Prefer: return=minimal` (`returning=ReturnMethod.minimal`).
supabase-py's default echoes every written row back - for `opportunities` and
`support_programs` that includes `raw_payload` - and no caller reads it.

Live-verified (2026-08-07): created a temporary realistic company profile directly via
script (business_type "AI 개발사", budget 10M-200M, experience_years 5, one
qualification, three technologies), ran `match_job.run()` against real analyzed
opportunities, and confirmed the computed scores matched hand-calculated expectations -
including a `qualification_score = 0` case where the opportunity required 5
qualifications and the company only had 1, correctly triggering the strict
subset-required-all rule rather than partial credit. Temporary company/technologies/
match_scores rows were deleted afterward; the 5 real G2B opportunities were left in
place.

Two bugs found only by this live run (offline unit tests construct
`OpportunityRequirements` directly with real `datetime` objects, so neither could have
caught them - see `docs/DATABASE.md`'s Phase 5 gotchas for full detail):

- PostgREST returns `timestamptz` columns as JSON strings, not auto-parsed -
  `bid_close_at` crashed the schedule scorer with a `str`/`datetime` subtraction
  `TypeError` until `worker/repositories/match_scores.py` added an explicit
  `datetime.fromisoformat()` parse.
- A separate, earlier live analysis run surfaced a repetition-loop failure mode in
  `required_qualifications` extraction (same value repeated ~15x, then a timeout) that
  fed directly into this phase's schema design - fixed with `maxItems` constraints and an
  order-preserving dedupe validator on `ProjectExtraction` (`worker/ai/schemas.py`,
  `PROMPT_VERSION` v4).

## Market statistics (implemented 2026-08-09)

`apps/web/src/app/(app)/market/page.tsx` ("시장 통계") shows aggregate bidding-
qualification stats over IT-classified (`category = LIKELY_IT`) *current* opportunities
(`opportunities_current` - see notice-thread deduplication above) - not a "Market Radar"
rebuild (that's still Phase 7 scope: budget/agency trend analysis over time), just
입찰자격/투찰제한 breakdowns the user asked for directly.

`worker/collectors/g2b.py:normalize()` extracts three more fields into their own
`opportunities` columns (`20260809010000_market_stats_fields.sql`), same RAW ->
NORMALIZED pattern as everything else here - the web app never reads `raw_payload` JSON
paths directly:

- `industry_limited` (from `indstrytyLmtYn`) - 업종제한 여부.
- `participation_limited` (from `bidPrtcptLmtYn`) - 참가제한 여부.
- `procurement_category` (from `pubPrcrmntClsfcNm`) - 조달분류명, e.g. "정보시스템개발서비스".

All three are tri-state (`true`/`false`/`null`), not boolean - G2B sometimes sends an
empty string rather than omitting the field, which means "not stated" and must not be
silently treated as "no restriction" (`false`). `apps/web/src/lib/market.ts` reports an
explicit "공고에 명시 안 됨" bucket rather than folding unknowns into "제한 없음".

지역제한 reuses the `region_restriction` column from Phase 2 (already normalized then).
필수 자격/인증 and 요구 경력 come from `project_analyses.required_qualifications` /
`min_experience_years` (Phase 5, AI-extracted) - so those two breakdowns only cover the
subset of IT opportunities that have a `SUCCESS` analysis, which the page states
explicitly ("AI 분석이 완료된 N건 중...") rather than implying full coverage.

Live-verified against the real dataset (2026-08-09, 380 current LIKELY_IT
opportunities): 업종제한 70% Y, 참가제한 1%, 지역제한 2%; top 조달분류 "정보시스템개발
서비스" (89건); top 자격/인증 "정보보호관리체계 인증" (16건) and "SW사업자 등록" (15건)
among the 66 analyzed.

**Gotcha hit shipping this**: `opportunities_current` is a view (`select o.*`) - Postgres
resolves `o.*` against the table's schema at *view creation/replace time*, not at query
time. Adding the three columns above didn't make them appear in the view; the page
errored live with "column opportunities_current.industry_limited does not exist" until a
follow-up migration (`20260809020000_refresh_opportunities_current_view.sql`) reissued
`CREATE OR REPLACE VIEW` with the identical query text, which forces Postgres to
re-expand `o.*`. Any future column added to `opportunities` that the view should expose
needs the same `CREATE OR REPLACE VIEW` refresh, not just the `alter table`.

## Support programs (K-Startup, implemented 2026-08-10)

`worker/collectors/kstartup.py:KStartupCollector` - Phase 6, K-Startup half only
(BizInfo lands separately later; `support_programs.source` already distinguishes them so
the table doesn't need to change shape when it does). Same RAW/NORMALIZED/idempotent-
upsert template as G2B (`worker/collectors/base.py:BaseCollector`).

```
https://apis.data.go.kr/B552735/kisedKstartupService01/getAnnouncementInformation01
```

Needs its own data.go.kr 활용신청, separate from G2B's, even though the underlying
account service key value is the same once approved - confirmed live: G2B's key against
this endpoint returned `SERVICE_KEY_IS_NOT_REGISTERED_ERROR` until the user applied for
this specific dataset.

No confirmed working server-side date-range or "currently recruiting" filter param (a
guessed `cond[rcrt_prgs_yn]=Y` returned an undocumented `{"code":0,"msg":"정상"}` shape
instead of the normal envelope - not pursued further). Results are stably sorted
newest-first by `pbanc_sn` across pages (verified live: page 1 and page 2 are contiguous
with no gaps/overlaps), so `collect()` just walks pages from the start every run, bounded
by `max_records` (500 by default) - upserting on `(source, external_id)` makes
re-fetching already-seen recent announcements harmless, same idempotency principle as
G2B. Verified live end-to-end (2026-08-10): 500 real announcements collected and
persisted, re-running immediately upserted in place (still 500 rows, no duplicates).

Since 2026-10-15 the job reads every stored K-Startup row's `content_hash` + `recruiting`
first (`fetch_kstartup_state`, ~2 paged requests) and skips re-fetched rows where both
match; the rest go out 100 per request (`upsert_kstartup_programs`), a failed chunk
retried row by row - the same scheme as 기업마당. It used to be 500 single-row upserts
every hour; live that day all 500 were unchanged. K-Startup's `content_hash` covers the
raw payload only, so after a rule or `normalize()` change the re-fetched rows no longer
self-heal on the next run - `worker/jobs/support_reclassify.py` is the fix, as it already
was for the older rows. The PM2 scheduler now blocks K-Startup and BizInfo collection
until the current code/database pair has a successful reviewed refresh checkpoint; see
[SUPPORT_REFRESH.md](SUPPORT_REFRESH.md). This gate adds no Supabase requests to an
approved hourly run, and does not change the matching job or collector hash semantics.

**Investment-linked classification**: `worker/ai/investment_filter.py:is_investment_linked()`
flags TIPS/엔젤투자/VC-adjacent programs via keyword matching over title + description,
same rule-filter approach as `worker/ai/rule_filter.py`'s G2B category - stored as
`support_programs.investment_linked`. Deliberately excludes short 2-3 letter Latin
acronyms ("VC", "IR") from the keyword list: `rule_filter.py`'s "AI" false positives
(AI타워, AIDed) already proved that class of keyword is unsafe as a plain substring
match, so only distinctive multi-syllable Korean terms and unambiguous phrases are used.
Verified against 100 real collected announcements before shipping: 10 matched, all
genuinely investment-related (including one caught only via the description text, not
the title - "AI・로봇 참가 모집" doesn't mention investment, but its description explicitly
describes 투자유치 support).

**Gotcha hit shipping the web list**: sorting `/support` by `application_end` ascending
alone put the *most expired* programs first (an old, long-past deadline sorts
chronologically "smallest"), not the soonest-still-open ones - found live, every row
showed "마감" (closed). Fixed by sorting `recruiting` (the API's own `rcrt_prgs_yn` flag)
descending first, then `application_end` ascending within that. Known residual
imperfection: the source's `recruiting` flag occasionally lags its own `application_end`
date (real upstream data staleness, not something to correct client-side by overriding
the organization's own stated status).

## Support eligibility

Status: `ELIGIBLE` / `CHECK_REQUIRED` / `NOT_ELIGIBLE`, computed by rule (region, 업력,
company size, business field, entity type, application window). Only free-text
conditions that don't fit the rule schema get AI structuring.

## Failure isolation

- G2B failure -> existing data stays, other sources keep working.
- Ollama failure -> announcement is shown without AI analysis, not hidden.
- BizInfo failure -> Project Radar is unaffected.
- Market aggregation failure -> last successful aggregation is shown, not a blank page.
