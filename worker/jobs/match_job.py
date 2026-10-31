"""Scheduled Match Engine job. Deterministic and fast (no LLM - worker/matching/
engine.py), so unlike analyze_job this recomputes every company x every analyzed
opportunity on every run rather than batching. A total failure is caught and logged,
not raised - existing scores stay as they were, nothing else is blocked
(docs/DATA_PIPELINE.md#failure-isolation).

Only changed pairs are written, UPSERT_CHUNK_SIZE per request. Until 2026-10-15 every
pair was its own upsert: 2 companies x 2,949 opportunities = 5,898 requests every 15
minutes (~570k a day, ~97% of the worker's Supabase traffic), while ~95% of the scores
were unchanged - only schedule_score moves as deadlines approach.

Inputs and stored scores come from a local copy (worker/repositories/match_cache.py):
each run reads only the analyses changed since the last one, and everything is re-read
from Supabase once per FULL_REFRESH_INTERVAL. Re-reading it all every 15 minutes used up
the free plan's monthly egress quota on 2026-10-18. Incremental reads also pick up
opportunities whose own row changed (a deadline extended, a budget corrected). The daily
refresh is what catches the rest: a revision being superseded, a match_scores row deleted
by a cascade.

Scores of an opportunity that stops being scoreable (its re-analysis failed, it left
opportunities_current) are deleted, not left showing the last number forever."""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from worker.config import get_settings
from worker.matching.engine import MatchScore, OpportunityRequirements, compute_match_score
from worker.repositories.match_cache import MatchCache
from worker.repositories.match_scores import (
    ScoreValues,
    delete_match_scores,
    get_analyses_watermark,
    get_analysis_changes,
    get_analyzed_opportunities,
    get_companies_for_matching,
    get_existing_scores,
    get_opportunities_watermark,
    get_opportunity_changes,
    score_values,
    upsert_match_scores,
)

logger = logging.getLogger(__name__)

UPSERT_CHUNK_SIZE = 500
# After this many single-row failures in a row the failure is the database, not the rows
# (schema not migrated, Supabase down): the rest are failed without another request.
SYSTEMIC_FAILURE_ROWS = 5
FULL_REFRESH_INTERVAL = timedelta(hours=24)
# Incremental reads start this far before the watermark: an upsert whose updated_at was
# stamped just before the last read but committed just after it is still picked up.
# Re-reading a few rows twice is harmless - they're merged by opportunity_id.
WATERMARK_OVERLAP = timedelta(minutes=10)


def _cache_path() -> Path:
    return Path(get_settings().match_cache_path)


def _load_inputs(
    cache: MatchCache, now: datetime
) -> tuple[list[tuple[str, OpportunityRequirements]], dict[tuple[str, str], ScoreValues], str]:
    """(analyzed opportunities, stored scores, "full" | "incremental") - refreshing the
    cache from Supabase first, fully or incrementally."""
    refreshed_at = cache.refreshed_at
    if refreshed_at is None or now - refreshed_at >= FULL_REFRESH_INTERVAL:
        watermark = get_analyses_watermark()
        opportunities_watermark = get_opportunities_watermark()
        opportunities = get_analyzed_opportunities()
        stored: dict[tuple[str, str], ScoreValues] | None
        try:
            stored = get_existing_scores()
        except Exception:  # noqa: BLE001 - unknown state only costs extra writes
            logger.warning(
                "match: could not read stored scores - comparing against the local copy",
                exc_info=True,
            )
            stored = None
        if stored is not None:
            # Deleted before the cache records the refresh: if this fails the job fails,
            # and the next run repeats the full refresh and the delete.
            scoreable = {opportunity_id for opportunity_id, _ in opportunities}
            stale = sorted({o for _, o in stored} - scoreable)
            if stale:
                _delete_scores(stale)
                stored = {key: v for key, v in stored.items() if key[1] in scoreable}
        cache.replace_all(
            opportunities,
            stored,
            watermark,
            now,
            opportunities_watermark=opportunities_watermark,
        )
        return opportunities, cache.scores(), "full"

    changes = get_analysis_changes(_since(cache.watermark))
    opportunity_changes = get_opportunity_changes(_since(cache.opportunities_watermark))
    analyzed = dict(changes.analyzed)
    analyzed.update(opportunity_changes.analyzed)
    removed = sorted((set(changes.removed) | set(opportunity_changes.removed)) - set(analyzed))
    if removed:
        # Before the cache moves its watermarks: a failed delete is retried next run.
        _delete_scores(removed)
    cache.apply_changes(
        list(analyzed.items()),
        removed,
        changes.watermark,
        opportunities_watermark=opportunity_changes.watermark,
    )
    return cache.requirements(), cache.scores(), "incremental"


def _delete_scores(opportunity_ids: list[str]) -> None:
    delete_match_scores(opportunity_ids)
    logger.info(
        "match: deleted scores of opportunities no longer scoreable",
        extra={"job": "match", "opportunities": len(opportunity_ids)},
    )


def _since(watermark: datetime | None) -> datetime:
    return watermark - WATERMARK_OVERLAP if watermark else datetime.fromtimestamp(0, UTC)


def _write_changed(
    pending: list[tuple[str, str, MatchScore]], cache: MatchCache
) -> tuple[int, int]:
    """Writes `pending` in chunks; a chunk that fails is retried row by row, so one bad
    pair costs only itself. What was written is recorded in `cache`; a failed pair stays
    as it was there, so the next run sees it as changed and tries again.
    Returns (written, failed)."""
    written = 0
    failed = 0
    consecutive_failures = 0
    for start in range(0, len(pending), UPSERT_CHUNK_SIZE):
        chunk = pending[start : start + UPSERT_CHUNK_SIZE]
        if consecutive_failures >= SYSTEMIC_FAILURE_ROWS:
            failed += len(chunk)
            continue
        try:
            upsert_match_scores(chunk)
            _remember(cache, chunk)
            written += len(chunk)
            consecutive_failures = 0
            continue
        except Exception:  # noqa: BLE001 - fall back to per-pair isolation
            logger.warning("match: chunk upsert failed, retrying row by row", exc_info=True)
        for pair in chunk:
            if consecutive_failures >= SYSTEMIC_FAILURE_ROWS:
                failed += 1
                continue
            try:
                upsert_match_scores([pair])
                _remember(cache, [pair])
                written += 1
                consecutive_failures = 0
            except Exception as exc:  # noqa: BLE001 - isolate per-pair failures
                consecutive_failures += 1
                failed += 1
                logger.warning(
                    "match: pair scoring failed",
                    extra={"company_id": pair[0], "opportunity_id": pair[1], "error": str(exc)},
                )
    return written, failed


def _remember(cache: MatchCache, pairs: list[tuple[str, str, MatchScore]]) -> None:
    cache.store_scores(((c, o), score_values(score)) for c, o, score in pairs)


def run() -> None:
    started_at = datetime.now(UTC)
    try:
        with MatchCache(_cache_path()) as cache:
            _run(cache, started_at)
    except sqlite3.OperationalError:
        # Locked by an overlapping run (manual + PM2), not corrupt: keep the file.
        logger.exception(
            "match job failed on the local cache - it is kept, the next run retries",
            extra={"job": "match", "status": "failed"},
        )
    except sqlite3.DatabaseError:
        # The local copy went bad mid-run (MatchCache rebuilds an unreadable file on
        # open, not one that breaks later): drop it so the next run starts fresh.
        logger.exception(
            "match job failed on the local cache - deleting it for a full refresh",
            extra={"job": "match", "status": "failed"},
        )
        try:
            _cache_path().unlink(missing_ok=True)
        except OSError:
            # Still open elsewhere (Windows): the next open rebuilds it instead.
            logger.warning("match: could not delete the local cache", exc_info=True)
    except Exception:
        logger.exception(
            "match job failed entirely - existing match_scores are unaffected",
            extra={"job": "match", "status": "failed"},
        )


def _run(cache: MatchCache, started_at: datetime) -> None:
    companies = get_companies_for_matching()
    opportunities, existing, refresh = _load_inputs(cache, started_at)

    computed = 0
    unchanged = 0
    failed = 0
    pending: list[tuple[str, str, MatchScore]] = []
    for company_id, company in companies:
        for opportunity_id, requirements in opportunities:
            try:
                score = compute_match_score(company, requirements)
            except Exception as exc:  # noqa: BLE001 - isolate per-pair failures
                logger.warning(
                    "match: pair scoring failed",
                    extra={
                        "company_id": company_id,
                        "opportunity_id": opportunity_id,
                        "error": str(exc),
                    },
                )
                failed += 1
                continue
            computed += 1
            if existing.get((company_id, opportunity_id)) == score_values(score):
                unchanged += 1
            else:
                pending.append((company_id, opportunity_id, score))

    written, write_failed = _write_changed(pending, cache)
    failed += write_failed

    duration_seconds = (datetime.now(UTC) - started_at).total_seconds()
    logger.info(
        "match job finished",
        extra={
            "job": "match",
            "status": "ok" if failed == 0 else "partial",
            "duration": duration_seconds,
            "companies": len(companies),
            "opportunities": len(opportunities),
            "refresh": refresh,
            "computed": computed,
            "written": written,
            "unchanged": unchanged,
            "failed": failed,
        },
    )
