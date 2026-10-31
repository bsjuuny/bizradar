"""Supabase persistence for match_scores. Service-role only writer (see
docs/DATABASE.md); RLS bypassed here by design.

Deliberately avoids PostgREST embeds across the project_analyses -> opportunities and
companies -> company_technologies -> technologies relationships: two of Phase 4/5's
gotchas were embeds not behaving as their schema-level cardinality suggests (see
docs/DATABASE.md). Fetching flat and joining in Python is more code but no surprises.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, NamedTuple, cast

from postgrest import ReturnMethod

from worker.matching.engine import CompanyProfile, MatchScore, OpportunityRequirements
from worker.repositories.opportunities import get_service_client
from worker.repositories.paging import chunked as _chunked
from worker.repositories.paging import fetch_all_pages as _fetch_all_pages

# .in_() puts every id into the GET request's query string. Once project_analyses
# accumulates enough SUCCESS rows, that id list makes the URL long enough that
# Supabase's gateway rejects it outright with a plain-text 400 "Bad Request" (not
# PostgREST's usual JSON error body) before the query ever reaches PostgREST - live-
# reproduced 2026-08-26 with 769 ids producing a ~30KB URL, and confirmed as the
# reason match_job had failed on every single run since 2026-08-07: it made this
# request first, so match_scores never got computed at all. Chunking keeps each
# request's id list small regardless of how large project_analyses grows.
_IN_CLAUSE_CHUNK_SIZE = 150

# Paging (worker/repositories/paging.py): an unbounded select is silently capped at the
# project's max-rows. Live on 2026-09-17 project_analyses held 1,902 SUCCESS rows, the
# unbounded select here returned exactly 1,000, and match_job scored only 903
# opportunities - every newly collected opportunity was missing a match_scores row and
# the Watch digest never had a score to show.


def _parse_datetime(value: Any) -> datetime | None:
    # PostgREST returns timestamptz columns as plain JSON strings - supabase-py does no
    # automatic coercion. Found live: passing the raw string into
    # OpportunityRequirements.bid_close_at crashed worker/matching/engine.py's schedule
    # scoring the first time an opportunity actually had a non-null deadline.
    if not value:
        return None
    return datetime.fromisoformat(value)


def get_companies_for_matching() -> list[tuple[str, CompanyProfile]]:
    client = get_service_client()

    companies = cast(
        "list[dict[str, Any]]",
        client.table("companies")
        .select(
            "id, business_type, budget_min, budget_max, experience_years, qualifications, region"
        )
        .execute()
        .data
        or [],
    )
    if not companies:
        return []

    links = cast(
        "list[dict[str, Any]]",
        client.table("company_technologies").select("company_id, technologies(name)").execute().data
        or [],
    )
    tech_names_by_company: dict[str, set[str]] = {}
    for link in links:
        tech = link.get("technologies") or {}
        name = tech.get("name") if isinstance(tech, dict) else None
        if name:
            tech_names_by_company.setdefault(link["company_id"], set()).add(name)

    profiles = []
    for row in companies:
        profile = CompanyProfile(
            technologies=tech_names_by_company.get(row["id"], set()),
            business_type=row.get("business_type"),
            budget_min=row.get("budget_min"),
            budget_max=row.get("budget_max"),
            experience_years=row.get("experience_years", 0),
            qualifications=set(row.get("qualifications") or []),
            region=row.get("region"),
        )
        profiles.append((row["id"], profile))
    return profiles


_ANALYSIS_COLUMNS = (
    "opportunity_id, project_type, technologies, min_experience_years, required_qualifications"
)


def get_analyzed_opportunities() -> list[tuple[str, OpportunityRequirements]]:
    """Returns (opportunity_id, requirements) for every *current* opportunity with a
    SUCCESS analysis - only these have anything for the Match Engine to score against.
    Reads the opportunity side from opportunities_current, not the raw table, so a
    superseded/cancelled G2B notice revision (docs/DATA_PIPELINE.md#notice-thread-
    deduplication) is silently skipped via the existing `opp is None` fallback below,
    rather than getting a match_scores row nothing will ever display."""
    client = get_service_client()
    analyses = _fetch_all_pages(
        lambda: client.table("project_analyses").select(_ANALYSIS_COLUMNS).eq("status", "SUCCESS"),
        # By key, not offset: a row leaving SUCCESS mid-read would shift the later pages
        # and skip a valid analysis, whose scores the full refresh then deletes as stale.
        key="opportunity_id",
    )
    return _with_opportunities(analyses)


def get_analyses_watermark() -> datetime | None:
    """The latest project_analyses.updated_at - read *before* a full read, so whatever
    changes during it has updated_at at or after this and the next get_analysis_changes
    picks it up. Database clock, so it compares with updated_at without clock skew."""
    rows = cast(
        "list[dict[str, Any]]",
        get_service_client()
        .table("project_analyses")
        .select("updated_at")
        .order("updated_at", desc=True)
        .limit(1)
        .execute()
        .data
        or [],
    )
    return _parse_datetime(rows[0]["updated_at"]) if rows else None


class AnalysisChanges(NamedTuple):
    # Current SUCCESS analyses changed since `since` - add or replace.
    analyzed: list[tuple[str, OpportunityRequirements]]
    # Changed since `since` and no longer scoreable (re-analysis failed or pending, or the
    # notice revision was superseded) - drop.
    removed: list[str]
    # Latest updated_at seen; None when nothing changed.
    watermark: datetime | None


def get_analysis_changes(since: datetime) -> AnalysisChanges:
    """project_analyses rows with updated_at >= `since`, any status. The trigger
    project_analyses_set_updated_at bumps updated_at on every upsert, including the
    analyze job's re-analysis of a changed notice."""
    client = get_service_client()
    rows = _fetch_all_pages(
        lambda: (
            client.table("project_analyses")
            .select(_ANALYSIS_COLUMNS + ", status, updated_at")
            .gte("updated_at", since.isoformat())
        ),
        key="opportunity_id",
    )
    stamps = [stamp for row in rows if (stamp := _parse_datetime(row["updated_at"]))]
    return _split_changes(rows, max(stamps, default=None))


def _split_changes(rows: list[dict[str, Any]], watermark: datetime | None) -> AnalysisChanges:
    succeeded = [row for row in rows if row["status"] == "SUCCESS"]
    analyzed = _with_opportunities(succeeded)
    kept = {opportunity_id for opportunity_id, _ in analyzed}
    removed = [row["opportunity_id"] for row in rows if row["opportunity_id"] not in kept]
    return AnalysisChanges(analyzed, removed, watermark)


def get_opportunities_watermark() -> datetime | None:
    """The latest opportunities.updated_at, read before a full read - the counterpart of
    get_analyses_watermark for get_opportunity_changes."""
    rows = cast(
        "list[dict[str, Any]]",
        get_service_client()
        .table("opportunities")
        .select("updated_at")
        .order("updated_at", desc=True)
        .limit(1)
        .execute()
        .data
        or [],
    )
    return _parse_datetime(rows[0]["updated_at"]) if rows else None


def get_opportunity_changes(since: datetime) -> AnalysisChanges:
    """Analyzed opportunities whose own row changed since `since` (the trigger
    opportunities_set_updated_at bumps updated_at on every collector upsert): a deadline
    extended, a budget corrected. Their analysis didn't change, so get_analysis_changes
    doesn't see them, and before this the score kept the old deadline until the next full
    refresh - up to a day of schedule_score 0 for a notice that was extended.

    A notice superseded by a new revision isn't seen here (the old row isn't updated; a
    new row is inserted) - that one still waits for the full refresh."""
    client = get_service_client()
    changed = _fetch_all_pages(
        lambda: (
            client.table("opportunities")
            .select("id, updated_at")
            .gte("updated_at", since.isoformat())
        ),
        key="id",
    )
    if not changed:
        return AnalysisChanges([], [], None)
    analyses: list[dict[str, Any]] = []
    for chunk in _chunked([row["id"] for row in changed], _IN_CLAUSE_CHUNK_SIZE):
        analyses.extend(
            cast(
                "list[dict[str, Any]]",
                client.table("project_analyses")
                .select(_ANALYSIS_COLUMNS + ", status")
                .in_("opportunity_id", chunk)
                .execute()
                .data
                or [],
            )
        )
    stamps = [stamp for row in changed if (stamp := _parse_datetime(row["updated_at"]))]
    return _split_changes(analyses, max(stamps, default=None))


def delete_match_scores(opportunity_ids: Sequence[str]) -> None:
    """Removes every company's score for these opportunities - their analysis failed or
    they left opportunities_current, so the old score no longer describes anything."""
    client = get_service_client()
    for chunk in _chunked(list(opportunity_ids), _IN_CLAUSE_CHUNK_SIZE):
        client.table("match_scores").delete(returning=ReturnMethod.minimal).in_(
            "opportunity_id", chunk
        ).execute()


def _with_opportunities(
    analyses: list[dict[str, Any]],
) -> list[tuple[str, OpportunityRequirements]]:
    """Joins analyses with their opportunities_current rows; an analysis whose opportunity
    isn't current is left out."""
    if not analyses:
        return []

    client = get_service_client()
    ids = [a["opportunity_id"] for a in analyses]
    opportunities: list[dict[str, Any]] = []
    for chunk in _chunked(ids, _IN_CLAUSE_CHUNK_SIZE):
        opportunities.extend(
            cast(
                "list[dict[str, Any]]",
                client.table("opportunities_current")
                .select("id, budget_amount, region_restriction, bid_close_at")
                .in_("id", chunk)
                .execute()
                .data
                or [],
            )
        )
    opp_by_id = {o["id"]: o for o in opportunities}

    results = []
    for analysis in analyses:
        opp = opp_by_id.get(analysis["opportunity_id"])
        if opp is None:
            continue
        tech_names = [t["name"] for t in (analysis.get("technologies") or []) if t.get("name")]
        results.append(
            (
                analysis["opportunity_id"],
                OpportunityRequirements(
                    technologies=tech_names,
                    project_type=analysis.get("project_type"),
                    budget_amount=opp.get("budget_amount"),
                    min_experience_years=analysis.get("min_experience_years"),
                    required_qualifications=analysis.get("required_qualifications") or [],
                    region_restriction=opp.get("region_restriction"),
                    bid_close_at=_parse_datetime(opp.get("bid_close_at")),
                ),
            )
        )
    return results


# Score columns in MatchScore field order. A stored row and a fresh score compare equal
# when these match - the job then skips the write (worker/jobs/match_job.py).
SCORE_COLUMNS = (
    "technology_score",
    "business_type_score",
    "budget_score",
    "experience_score",
    "qualification_score",
    "region_score",
    "schedule_score",
)

type ScoreValues = tuple[float, ...]


def score_values(score: MatchScore) -> ScoreValues:
    # Rounded so float noise (technology is a ratio x 30, e.g. 10.000000000000002) or a
    # numeric round trip through PostgREST can't make an unchanged score look changed.
    return tuple(
        round(float(v), 6)
        for v in (
            score.technology,
            score.business_type,
            score.budget,
            score.experience,
            score.qualification,
            score.region,
            score.schedule,
        )
    )


def get_existing_scores() -> dict[tuple[str, str], ScoreValues]:
    """(company_id, opportunity_id) -> stored score values, for every match_scores row.
    ~6,700 rows on 2026-10-15, i.e. 7 paged requests. Read only on match_job's daily full
    refresh; between those the job compares against its local copy (match_cache.py)."""
    client = get_service_client()
    rows = _fetch_all_pages(
        lambda: client.table("match_scores").select(
            "id, company_id, opportunity_id, " + ", ".join(SCORE_COLUMNS)
        ),
        key="id",
    )
    return {
        (row["company_id"], row["opportunity_id"]): tuple(
            round(float(row[column]), 6) for column in SCORE_COLUMNS
        )
        for row in rows
    }


def upsert_match_scores(scores: Sequence[tuple[str, str, MatchScore]]) -> None:
    """One request for all of `scores` - (company_id, opportunity_id, score) - callers
    chunk them. Every row has the same keys, as a multi-row upsert requires."""
    if not scores:
        return
    rows: list[dict[str, Any]] = []
    for company_id, opportunity_id, score in scores:
        row: dict[str, Any] = {"company_id": company_id, "opportunity_id": opportunity_id}
        row.update(zip(SCORE_COLUMNS, score_values(score), strict=True))
        rows.append(row)
    get_service_client().table("match_scores").upsert(
        rows, on_conflict="company_id,opportunity_id", returning=ReturnMethod.minimal
    ).execute()
