from datetime import UTC, datetime, timedelta

import pytest

from worker.matching.engine import OpportunityRequirements
from worker.repositories.match_cache import MatchCache


def test_requirements_round_trip(tmp_path):
    req = OpportunityRequirements(
        technologies=["Python", "전자정부프레임워크"],
        project_type="SYSTEM_BUILD",
        budget_amount=123_456_789.0,
        min_experience_years=3,
        required_qualifications=["소프트웨어사업자"],
        region_restriction="서울특별시",
        bid_close_at=datetime(2026, 10, 20, 1, 0, tzinfo=UTC),
    )
    with MatchCache(tmp_path / "c.sqlite3") as cache:
        cache.replace_all(
            [("opp-1", req), ("opp-2", OpportunityRequirements())], {}, None, datetime.now(UTC)
        )

    with MatchCache(tmp_path / "c.sqlite3") as cache:  # survives reopening (a restart)
        assert cache.requirements() == [("opp-1", req), ("opp-2", OpportunityRequirements())]


def test_scores_round_trip_and_overwrite(tmp_path):
    with MatchCache(tmp_path / "c.sqlite3") as cache:
        cache.store_scores([(("c1", "o1"), (10.0, 0.0, 15.0, 15.0, 10.0, 5.0, 3.59))])
        cache.store_scores([(("c1", "o1"), (10.0, 0.0, 15.0, 15.0, 10.0, 5.0, 3.21))])
        assert cache.scores() == {("c1", "o1"): (10.0, 0.0, 15.0, 15.0, 10.0, 5.0, 3.21)}
        with pytest.raises(ValueError):
            cache.store_scores([(("c1", "o2"), (1.0,))])


def test_full_refresh_replaces_everything(tmp_path):
    now = datetime.now(UTC)
    with MatchCache(tmp_path / "c.sqlite3") as cache:
        cache.replace_all(
            [("old", OpportunityRequirements())], {("c", "old"): (0.0,) * 7}, None, now
        )
        cache.replace_all(
            [("new", OpportunityRequirements())], {("c", "new"): (1.0,) * 7}, now, now
        )
        assert [o for o, _ in cache.requirements()] == ["new"]
        assert cache.scores() == {("c", "new"): (1.0,) * 7}
        assert (cache.watermark, cache.refreshed_at) == (now, now)


def test_watermark_only_moves_forward(tmp_path):
    t = datetime(2026, 10, 18, tzinfo=UTC)
    with MatchCache(tmp_path / "c.sqlite3") as cache:
        cache.apply_changes([], [], t)
        cache.apply_changes([], [], t - timedelta(minutes=5))  # an overlapping re-read
        cache.apply_changes([], [], None)  # nothing changed
        assert cache.watermark == t


def test_unreadable_file_is_rebuilt(tmp_path):
    path = tmp_path / "cache.sqlite3"
    path.write_bytes(b"this is not a sqlite database, just garbage" * 100)

    with MatchCache(path) as cache:
        assert cache.refreshed_at is None
        assert cache.requirements() == []


def test_older_layout_is_dropped_and_rebuilt(tmp_path):
    import sqlite3

    from worker.repositories import match_cache

    path = tmp_path / "cache.sqlite3"
    conn = sqlite3.connect(path)
    conn.executescript(
        "create table meta (key text primary key, value text not null);"
        "insert into meta values ('refreshed_at', '2026-10-18T00:00:00+00:00');"
        "create table requirements (opportunity_id text primary key, technologies text);"
    )
    conn.commit()
    conn.close()

    with MatchCache(path) as cache:
        # Rebuilt: no refresh recorded, so the next run does a full one.
        assert cache.refreshed_at is None
        assert cache.requirements() == []
        assert cache._meta("schema_version") == match_cache.SCHEMA_VERSION


def test_apply_changes_drops_scores_of_removed_and_tracks_opportunities_watermark(tmp_path):
    t = datetime(2026, 10, 31, 1, 0, tzinfo=UTC)
    with MatchCache(tmp_path / "c.sqlite3") as cache:
        cache.replace_all(
            [("o1", OpportunityRequirements()), ("o2", OpportunityRequirements())],
            {("c1", "o1"): (1.0,) * 7, ("c1", "o2"): (2.0,) * 7},
            None,
            t,
            opportunities_watermark=t,
        )
        cache.apply_changes([], ["o2"], None, opportunities_watermark=t - timedelta(hours=1))
        assert set(cache.scores()) == {("c1", "o1")}
        assert cache.opportunities_watermark == t  # only moves forward
        cache.apply_changes([], [], None, opportunities_watermark=t + timedelta(minutes=1))
        assert cache.opportunities_watermark == t + timedelta(minutes=1)


def test_locked_file_is_kept(tmp_path, monkeypatch):
    import sqlite3

    from worker.repositories import match_cache

    path = tmp_path / "cache.sqlite3"
    with MatchCache(path):
        pass
    monkeypatch.setattr(match_cache, "_LOCK_TIMEOUT_SECONDS", 0.1)
    holder = sqlite3.connect(path)
    holder.execute("begin exclusive")
    try:
        # Another run holds it: fail this run, but don't delete the file under that one.
        with pytest.raises(sqlite3.OperationalError):
            MatchCache(path)
        assert path.exists()
    finally:
        holder.rollback()
        holder.close()
