import logging
from datetime import UTC, datetime, timedelta

import pytest

from worker.jobs import match_job
from worker.matching.engine import CompanyProfile, OpportunityRequirements, compute_match_score
from worker.repositories.match_cache import MatchCache
from worker.repositories.match_scores import AnalysisChanges, score_values


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """Every test gets its own empty cache file, and no Supabase read is left unstubbed -
    a test that needs one sets it."""
    cache_path = tmp_path / "match_cache.sqlite3"
    monkeypatch.setattr(match_job, "_cache_path", lambda: cache_path)
    monkeypatch.setattr(match_job, "get_analyses_watermark", lambda: None)
    monkeypatch.setattr(match_job, "get_opportunities_watermark", lambda: None)
    monkeypatch.setattr(
        match_job, "get_opportunity_changes", lambda since: AnalysisChanges([], [], None)
    )

    def no_delete(ids):
        raise AssertionError(f"unexpected match_scores delete: {ids}")

    monkeypatch.setattr(match_job, "delete_match_scores", no_delete)

    def unexpected(*_args):
        raise AssertionError("unexpected Supabase read")

    for name in ("get_analysis_changes", "get_analyzed_opportunities", "get_existing_scores"):
        monkeypatch.setattr(match_job, name, unexpected)
    return cache_path


def _finished(caplog):
    finished = [r for r in caplog.records if "match job finished" in r.message]
    assert len(finished) == 1
    return finished[0]


@pytest.fixture
def two_by_one(monkeypatch):
    companies = [
        ("company-1", CompanyProfile(technologies={"Python"})),
        ("company-2", CompanyProfile()),
    ]
    opportunities = [
        ("opp-1", OpportunityRequirements(technologies=["Python"])),
    ]
    monkeypatch.setattr(match_job, "get_companies_for_matching", lambda: companies)
    monkeypatch.setattr(match_job, "get_analyzed_opportunities", lambda: opportunities)
    monkeypatch.setattr(match_job, "get_existing_scores", lambda: {})
    return companies, opportunities


def _record_upserts(monkeypatch):
    calls: list[list[tuple[str, str]]] = []
    monkeypatch.setattr(
        match_job,
        "upsert_match_scores",
        lambda scores: calls.append([(c, o) for c, o, _ in scores]),
    )
    return calls


def test_run_computes_score_for_every_company_opportunity_pair(monkeypatch, caplog, two_by_one):
    calls = _record_upserts(monkeypatch)

    with caplog.at_level(logging.INFO):
        match_job.run()

    # one request for both pairs, not one per pair
    assert calls == [[("company-1", "opp-1"), ("company-2", "opp-1")]]
    record = _finished(caplog)
    assert (record.computed, record.written, record.unchanged, record.failed) == (2, 2, 0, 0)


def test_run_skips_pairs_whose_stored_score_is_unchanged(monkeypatch, caplog, two_by_one):
    companies, opportunities = two_by_one
    unchanged = score_values(compute_match_score(companies[0][1], opportunities[0][1]))
    monkeypatch.setattr(
        match_job,
        "get_existing_scores",
        lambda: {
            ("company-1", "opp-1"): unchanged,
            ("company-2", "opp-1"): (0.0,) * 7,  # stale - must be rewritten
        },
    )
    calls = _record_upserts(monkeypatch)

    with caplog.at_level(logging.INFO):
        match_job.run()

    assert calls == [[("company-2", "opp-1")]]
    record = _finished(caplog)
    assert (record.written, record.unchanged) == (1, 1)


def test_run_makes_no_write_when_nothing_changed(monkeypatch, caplog, two_by_one):
    companies, opportunities = two_by_one
    monkeypatch.setattr(
        match_job,
        "get_existing_scores",
        lambda: {
            (cid, oid): score_values(compute_match_score(company, req))
            for cid, company in companies
            for oid, req in opportunities
        },
    )
    calls = _record_upserts(monkeypatch)

    with caplog.at_level(logging.INFO):
        match_job.run()

    assert calls == []
    assert _finished(caplog).unchanged == 2


def test_run_writes_every_pair_when_stored_scores_cannot_be_read(monkeypatch, caplog, two_by_one):
    def boom():
        raise RuntimeError("Supabase is unreachable")

    monkeypatch.setattr(match_job, "get_existing_scores", boom)
    calls = _record_upserts(monkeypatch)

    with caplog.at_level(logging.INFO):
        match_job.run()

    assert calls == [[("company-1", "opp-1"), ("company-2", "opp-1")]]
    assert _finished(caplog).written == 2


def test_run_writes_in_chunks(monkeypatch, caplog, two_by_one):
    monkeypatch.setattr(match_job, "UPSERT_CHUNK_SIZE", 1)
    calls = _record_upserts(monkeypatch)

    with caplog.at_level(logging.INFO):
        match_job.run()

    assert calls == [[("company-1", "opp-1")], [("company-2", "opp-1")]]


def test_failed_chunk_is_retried_row_by_row(monkeypatch, caplog, two_by_one):
    calls: list[list[tuple[str, str]]] = []

    def upsert(scores):
        pairs = [(c, o) for c, o, _ in scores]
        calls.append(pairs)
        if len(pairs) > 1 or pairs == [("company-2", "opp-1")]:
            raise RuntimeError("simulated DB failure")

    monkeypatch.setattr(match_job, "upsert_match_scores", upsert)

    with caplog.at_level(logging.INFO):
        match_job.run()

    assert calls[1:] == [[("company-1", "opp-1")], [("company-2", "opp-1")]]
    record = _finished(caplog)
    assert (record.status, record.written, record.failed) == ("partial", 1, 1)


def test_repeated_row_failures_stop_further_requests(monkeypatch, caplog):
    companies = [(f"company-{i}", CompanyProfile()) for i in range(10)]
    monkeypatch.setattr(match_job, "get_companies_for_matching", lambda: companies)
    monkeypatch.setattr(
        match_job, "get_analyzed_opportunities", lambda: [("opp-1", OpportunityRequirements())]
    )
    monkeypatch.setattr(match_job, "get_existing_scores", lambda: {})
    calls = []

    def upsert(scores):
        calls.append(len(scores))
        raise RuntimeError("relation does not exist")

    monkeypatch.setattr(match_job, "upsert_match_scores", upsert)

    with caplog.at_level(logging.INFO):
        match_job.run()

    # the chunk, then SYSTEMIC_FAILURE_ROWS single rows, then nothing
    assert calls == [10] + [1] * match_job.SYSTEMIC_FAILURE_ROWS
    assert _finished(caplog).failed == 10


def test_run_no_companies_or_opportunities_is_a_noop(monkeypatch, caplog):
    monkeypatch.setattr(match_job, "get_companies_for_matching", lambda: [])
    monkeypatch.setattr(match_job, "get_analyzed_opportunities", lambda: [])
    monkeypatch.setattr(match_job, "get_existing_scores", lambda: {})
    calls = _record_upserts(monkeypatch)

    with caplog.at_level(logging.INFO):
        match_job.run()

    assert calls == []
    assert _finished(caplog).computed == 0


def test_run_does_not_raise_when_repository_fails(monkeypatch, caplog):
    def boom():
        raise RuntimeError("Supabase is unreachable")

    monkeypatch.setattr(match_job, "get_companies_for_matching", boom)

    with caplog.at_level(logging.ERROR):
        match_job.run()  # must not raise

    assert any("match job failed entirely" in r.message for r in caplog.records)


# -- local cache (worker/repositories/match_cache.py) -----------------------------------


def _record_deletes(monkeypatch):
    deleted: list[list[str]] = []
    monkeypatch.setattr(match_job, "delete_match_scores", lambda ids: deleted.append(list(ids)))
    return deleted


def _count_reads(monkeypatch, name, result):
    calls = []

    def read(*args):
        calls.append(args)
        return result

    monkeypatch.setattr(match_job, name, read)
    return calls


def test_second_run_reads_only_changes_and_writes_nothing(monkeypatch, caplog, two_by_one):
    full_reads = _count_reads(monkeypatch, "get_analyzed_opportunities", two_by_one[1])
    score_reads = _count_reads(monkeypatch, "get_existing_scores", {})
    stamp = datetime(2026, 10, 18, 1, 0, tzinfo=UTC)
    monkeypatch.setattr(match_job, "get_analyses_watermark", lambda: stamp)
    changes = _count_reads(monkeypatch, "get_analysis_changes", AnalysisChanges([], [], None))
    calls = _record_upserts(monkeypatch)

    with caplog.at_level(logging.INFO):
        match_job.run()
        match_job.run()

    # The first run read everything and wrote both pairs; the second read only what
    # changed since the watermark (minus the overlap) and found the cache up to date.
    assert (len(full_reads), len(score_reads)) == (1, 1)
    assert changes == [(stamp - match_job.WATERMARK_OVERLAP,)]
    assert calls == [[("company-1", "opp-1"), ("company-2", "opp-1")]]
    finished = [r for r in caplog.records if "match job finished" in r.message]
    assert [r.refresh for r in finished] == ["full", "incremental"]
    assert (finished[1].unchanged, finished[1].written) == (2, 0)


def test_incremental_run_scores_new_and_drops_removed_analyses(
    monkeypatch, caplog, isolated, two_by_one
):
    companies, opportunities = two_by_one
    now = datetime.now(UTC)
    with MatchCache(isolated) as cache:
        cache.replace_all(
            [*opportunities, ("opp-gone", OpportunityRequirements())],
            {},
            now - timedelta(hours=1),
            now,
        )
    later = now - timedelta(minutes=1)
    monkeypatch.setattr(
        match_job,
        "get_analysis_changes",
        lambda since: AnalysisChanges(
            [("opp-new", OpportunityRequirements(technologies=["Python"]))], ["opp-gone"], later
        ),
    )
    calls = _record_upserts(monkeypatch)
    deleted = _record_deletes(monkeypatch)

    with caplog.at_level(logging.INFO):
        match_job.run()

    assert deleted == [["opp-gone"]]
    written = {pair for chunk in calls for pair in chunk}
    assert ("company-1", "opp-new") in written
    assert not any(o == "opp-gone" for _, o in written)
    with MatchCache(isolated) as cache:
        assert {o for o, _ in cache.requirements()} == {"opp-1", "opp-new"}
        assert cache.watermark == later
        assert len(cache.scores()) == 4  # 2 companies x (opp-1, opp-new)


def test_full_refresh_happens_again_after_the_interval(monkeypatch, isolated, two_by_one):
    stale = datetime.now(UTC) - match_job.FULL_REFRESH_INTERVAL - timedelta(minutes=1)
    with MatchCache(isolated) as cache:
        cache.replace_all([], {}, None, stale)
    full_reads = _count_reads(monkeypatch, "get_analyzed_opportunities", two_by_one[1])
    _count_reads(monkeypatch, "get_existing_scores", {})
    _record_upserts(monkeypatch)

    match_job.run()

    assert len(full_reads) == 1


def test_failed_write_is_retried_next_run(monkeypatch, two_by_one):
    _count_reads(monkeypatch, "get_analyzed_opportunities", two_by_one[1])
    _count_reads(monkeypatch, "get_existing_scores", {})
    monkeypatch.setattr(
        match_job, "get_analysis_changes", lambda since: AnalysisChanges([], [], None)
    )
    attempts: list[list[tuple[str, str]]] = []
    fail = {"on": True}

    def upsert(scores):
        pairs = [(c, o) for c, o, _ in scores]
        attempts.append(pairs)
        if fail["on"] and ("company-2", "opp-1") in pairs:
            raise RuntimeError("simulated DB failure")

    monkeypatch.setattr(match_job, "upsert_match_scores", upsert)

    match_job.run()
    fail["on"] = False
    attempts.clear()
    match_job.run()

    # company-1 was stored and remembered; only the failed pair is sent again.
    assert attempts == [[("company-2", "opp-1")]]


def test_unreadable_scores_keep_the_cached_ones_and_retry_the_refresh(
    monkeypatch, isolated, two_by_one
):
    companies, opportunities = two_by_one
    stale = datetime.now(UTC) - match_job.FULL_REFRESH_INTERVAL - timedelta(minutes=1)
    stored = {
        (cid, oid): score_values(compute_match_score(company, req))
        for cid, company in companies
        for oid, req in opportunities
    }
    with MatchCache(isolated) as cache:
        cache.replace_all(opportunities, stored, None, stale)
    _count_reads(monkeypatch, "get_analyzed_opportunities", opportunities)

    def boom():
        raise RuntimeError("Supabase is unreachable")

    monkeypatch.setattr(match_job, "get_existing_scores", boom)
    calls = _record_upserts(monkeypatch)

    match_job.run()

    assert calls == []  # compared against the cached scores, all unchanged
    with MatchCache(isolated) as cache:
        assert cache.refreshed_at == stale  # not recorded as done - next run retries


def test_failed_reanalysis_deletes_the_old_score_from_the_database_and_cache(
    monkeypatch, isolated, two_by_one
):
    # Review 2026-10-31: a SUCCESS analysis that later failed kept its last score in
    # match_scores forever - the web kept showing it.
    companies, opportunities = two_by_one
    now = datetime.now(UTC)
    stored = {
        (cid, oid): score_values(compute_match_score(company, req))
        for cid, company in companies
        for oid, req in opportunities
    }
    with MatchCache(isolated) as cache:
        cache.replace_all(opportunities, stored, now - timedelta(hours=1), now)
    monkeypatch.setattr(
        match_job,
        "get_analysis_changes",
        lambda since: AnalysisChanges([], ["opp-1"], now - timedelta(minutes=1)),
    )
    deleted = _record_deletes(monkeypatch)
    calls = _record_upserts(monkeypatch)

    match_job.run()

    assert deleted == [["opp-1"]]
    assert calls == []
    with MatchCache(isolated) as cache:
        assert cache.requirements() == []
        assert cache.scores() == {}


def test_failed_delete_keeps_the_watermark_so_the_next_run_retries(
    monkeypatch, isolated, two_by_one
):
    now = datetime.now(UTC)
    before = now - timedelta(hours=1)
    with MatchCache(isolated) as cache:
        cache.replace_all(two_by_one[1], {}, before, now)
    monkeypatch.setattr(
        match_job,
        "get_analysis_changes",
        lambda since: AnalysisChanges([], ["opp-1"], now - timedelta(minutes=1)),
    )

    def boom(ids):
        raise RuntimeError("database unreachable")

    monkeypatch.setattr(match_job, "delete_match_scores", boom)
    _record_upserts(monkeypatch)

    match_job.run()

    with MatchCache(isolated) as cache:
        assert cache.watermark == before
        assert [o for o, _ in cache.requirements()] == ["opp-1"]


def test_full_refresh_deletes_scores_of_opportunities_no_longer_scoreable(
    monkeypatch, isolated, two_by_one
):
    stored = {
        ("company-1", "opp-1"): (0.0,) * 7,
        ("company-1", "opp-gone"): (1.0,) * 7,
        ("company-2", "opp-gone"): (1.0,) * 7,
    }
    _count_reads(monkeypatch, "get_existing_scores", stored)
    deleted = _record_deletes(monkeypatch)
    _record_upserts(monkeypatch)

    match_job.run()

    assert deleted == [["opp-gone"]]
    with MatchCache(isolated) as cache:
        assert {o for _, o in cache.scores()} == {"opp-1"}


def test_changed_opportunity_is_rescored_without_an_analysis_change(
    monkeypatch, isolated, two_by_one
):
    # Review 2026-10-31: a deadline extension changes only the opportunity row. It used
    # to wait for the daily full refresh, keeping schedule_score 0 for up to a day.
    _, opportunities = two_by_one
    now = datetime.now(UTC)
    with MatchCache(isolated) as cache:
        cache.replace_all(
            opportunities,
            {},
            now - timedelta(hours=1),
            now,
            opportunities_watermark=now - timedelta(hours=2),
        )
    extended = OpportunityRequirements(
        technologies=["Python"], bid_close_at=now + timedelta(days=30)
    )
    monkeypatch.setattr(
        match_job, "get_analysis_changes", lambda since: AnalysisChanges([], [], None)
    )
    opportunity_reads = []

    def opportunity_changes(since):
        opportunity_reads.append(since)
        return AnalysisChanges([("opp-1", extended)], [], now - timedelta(minutes=5))

    monkeypatch.setattr(match_job, "get_opportunity_changes", opportunity_changes)
    _record_upserts(monkeypatch)

    match_job.run()

    assert opportunity_reads == [now - timedelta(hours=2) - match_job.WATERMARK_OVERLAP]
    with MatchCache(isolated) as cache:
        assert dict(cache.requirements())["opp-1"].bid_close_at == extended.bid_close_at
        assert cache.opportunities_watermark == now - timedelta(minutes=5)


def test_cache_broken_mid_run_is_deleted_for_a_fresh_start(monkeypatch, caplog, isolated):
    import sqlite3

    def broken(*_args):
        raise sqlite3.DatabaseError("database disk image is malformed")

    monkeypatch.setattr(match_job, "_run", broken)

    with caplog.at_level(logging.ERROR):
        match_job.run()

    assert not isolated.exists()
    assert any("deleting it for a full refresh" in r.message for r in caplog.records)


def test_cache_locked_mid_run_is_kept(monkeypatch, caplog, isolated):
    import sqlite3

    with match_job.MatchCache(isolated):
        pass

    def locked(*_args):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(match_job, "_run", locked)

    with caplog.at_level(logging.ERROR):
        match_job.run()

    assert isolated.exists()
    assert any("it is kept" in r.message for r in caplog.records)


def test_cache_that_cannot_be_deleted_does_not_escape_run(monkeypatch, caplog, isolated):
    import sqlite3
    from pathlib import Path

    def broken(*_args):
        raise sqlite3.DatabaseError("database disk image is malformed")

    def in_use(self, missing_ok=False):
        raise PermissionError("in use by another process")

    monkeypatch.setattr(match_job, "_run", broken)
    monkeypatch.setattr(Path, "unlink", in_use)

    with caplog.at_level(logging.WARNING):
        match_job.run()  # must not raise

    assert any("could not delete the local cache" in r.message for r in caplog.records)
