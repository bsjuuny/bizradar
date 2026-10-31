"""Local SQLite copy of what match_job needs between runs - the analyzed opportunities
it scores against and the scores it last stored - so a run doesn't re-read them from
Supabase.

Until 2026-10-18 every 15-minute run read every SUCCESS project_analyses row, the
matching opportunities_current rows and every match_scores row (~6,700) from Supabase:
a few MB a run, ~96 runs a day. On 2026-10-18 the project hit the free plan's monthly
egress quota and Supabase answered every request with 402 (exceed_egress_quota) - the
whole worker stopped. Now a run reads only the analyses changed since the last one; the
full read happens once per FULL_REFRESH_INTERVAL (worker/jobs/match_job.py).

The cache is only ever a copy: deleting the file costs one full refresh, nothing else.
Supabase stays the source of truth - the web app reads match_scores from there. So a
file that sqlite can't read, or one written by an older layout (SCHEMA_VERSION), is
thrown away and rebuilt rather than failing every run.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from types import TracebackType

from worker.matching.engine import OpportunityRequirements

type ScoreKey = tuple[str, str]
type ScoreValues = tuple[float, ...]

_SCORE_COLUMN_COUNT = 7
# Bump when a table's columns change: an older file is then dropped and rebuilt (one full
# refresh) - `create table if not exists` would leave the old layout in place.
SCHEMA_VERSION = "2"
# Another run (a manual one next to PM2's) holding the write lock waits this long.
_LOCK_TIMEOUT_SECONDS = 30.0

_SCHEMA = """
create table if not exists meta (key text primary key, value text not null);
create table if not exists requirements (
  opportunity_id text primary key,
  technologies text not null,
  project_type text,
  budget_amount real,
  min_experience_years integer,
  required_qualifications text not null,
  region_restriction text,
  bid_close_at text
);
create table if not exists scores (
  company_id text not null,
  opportunity_id text not null,
  s1 real not null, s2 real not null, s3 real not null, s4 real not null,
  s5 real not null, s6 real not null, s7 real not null,
  primary key (company_id, opportunity_id)
);
"""

_REFRESHED_AT = "refreshed_at"
_WATERMARK = "analyses_watermark"
_OPPORTUNITIES_WATERMARK = "opportunities_watermark"
_SCHEMA_VERSION_KEY = "schema_version"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _parse(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


class MatchCache:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._conn = self._open(path)
        except sqlite3.OperationalError:
            # "database is locked" and the like: another run holds the file, which is
            # fine - not a reason to delete it under that run.
            raise
        except sqlite3.DatabaseError:
            # Not a database any more (a torn write, a truncated copy): it is only a
            # copy, so start over instead of failing every 15 minutes.
            path.unlink(missing_ok=True)
            self._conn = self._open(path)

    @staticmethod
    def _open(path: Path) -> sqlite3.Connection:
        conn = sqlite3.connect(path, timeout=_LOCK_TIMEOUT_SECONDS)
        try:
            conn.executescript(_SCHEMA)
            row = conn.execute(
                "select value from meta where key = ?", (_SCHEMA_VERSION_KEY,)
            ).fetchone()
            if row is None or row[0] != SCHEMA_VERSION:
                with conn:
                    conn.executescript(
                        "drop table if exists meta; drop table if exists requirements;"
                        " drop table if exists scores;"
                    )
                conn.executescript(_SCHEMA)
                with conn:
                    conn.execute(
                        "insert into meta (key, value) values (?, ?)",
                        (_SCHEMA_VERSION_KEY, SCHEMA_VERSION),
                    )
        except BaseException:
            conn.close()
            raise
        return conn

    def __enter__(self) -> MatchCache:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._conn.close()

    def _meta(self, key: str) -> str | None:
        row = self._conn.execute("select value from meta where key = ?", (key,)).fetchone()
        return row[0] if row else None

    def _set_meta(self, key: str, value: str | None) -> None:
        if value is None:
            self._conn.execute("delete from meta where key = ?", (key,))
        else:
            self._conn.execute(
                "insert into meta (key, value) values (?, ?)"
                " on conflict (key) do update set value = excluded.value",
                (key, value),
            )

    @property
    def refreshed_at(self) -> datetime | None:
        """When the last full refresh finished (worker clock); None before the first."""
        return _parse(self._meta(_REFRESHED_AT))

    @property
    def watermark(self) -> datetime | None:
        """Latest project_analyses.updated_at already reflected here (database clock)."""
        return _parse(self._meta(_WATERMARK))

    @property
    def opportunities_watermark(self) -> datetime | None:
        """Latest opportunities.updated_at already reflected here (database clock)."""
        return _parse(self._meta(_OPPORTUNITIES_WATERMARK))

    def _advance(self, key: str, watermark: datetime | None) -> None:
        current = _parse(self._meta(key))
        if watermark is not None and (current is None or watermark > current):
            self._set_meta(key, _iso(watermark))

    # -- requirements ---------------------------------------------------------------

    def requirements(self) -> list[tuple[str, OpportunityRequirements]]:
        rows = self._conn.execute(
            "select opportunity_id, technologies, project_type, budget_amount,"
            " min_experience_years, required_qualifications, region_restriction, bid_close_at"
            " from requirements order by opportunity_id"
        ).fetchall()
        return [
            (
                row[0],
                OpportunityRequirements(
                    technologies=json.loads(row[1]),
                    project_type=row[2],
                    budget_amount=row[3],
                    min_experience_years=row[4],
                    required_qualifications=json.loads(row[5]),
                    region_restriction=row[6],
                    bid_close_at=_parse(row[7]),
                ),
            )
            for row in rows
        ]

    def _upsert_requirements(self, items: Iterable[tuple[str, OpportunityRequirements]]) -> None:
        self._conn.executemany(
            "insert or replace into requirements (opportunity_id, technologies, project_type,"
            " budget_amount, min_experience_years, required_qualifications,"
            " region_restriction, bid_close_at) values (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    opportunity_id,
                    json.dumps(req.technologies, ensure_ascii=False),
                    req.project_type,
                    req.budget_amount,
                    req.min_experience_years,
                    json.dumps(req.required_qualifications, ensure_ascii=False),
                    req.region_restriction,
                    _iso(req.bid_close_at),
                )
                for opportunity_id, req in items
            ],
        )

    def apply_changes(
        self,
        analyzed: Sequence[tuple[str, OpportunityRequirements]],
        removed: Sequence[str],
        watermark: datetime | None,
        *,
        opportunities_watermark: datetime | None = None,
    ) -> None:
        """Merges an incremental read: `analyzed` replaces or adds, `removed` (no longer a
        current SUCCESS analysis) drops, with its scores - the caller has deleted those
        from Supabase already. Watermarks only move forward."""
        with self._conn:
            self._upsert_requirements(analyzed)
            gone = [(i,) for i in removed]
            self._conn.executemany("delete from requirements where opportunity_id = ?", gone)
            self._conn.executemany("delete from scores where opportunity_id = ?", gone)
            self._advance(_WATERMARK, watermark)
            self._advance(_OPPORTUNITIES_WATERMARK, opportunities_watermark)

    def replace_all(
        self,
        analyzed: Sequence[tuple[str, OpportunityRequirements]],
        scores: dict[ScoreKey, ScoreValues] | None,
        watermark: datetime | None,
        refreshed_at: datetime,
        *,
        opportunities_watermark: datetime | None = None,
    ) -> None:
        """A full refresh, in one transaction. `scores` None means they couldn't be read:
        the cached ones are kept and the refresh isn't recorded as done, so the next run
        tries again."""
        with self._conn:
            self._conn.execute("delete from requirements")
            self._upsert_requirements(analyzed)
            self._set_meta(_WATERMARK, _iso(watermark))
            self._set_meta(_OPPORTUNITIES_WATERMARK, _iso(opportunities_watermark))
            if scores is None:
                return
            self._conn.execute("delete from scores")
            self._store_scores(scores.items())
            self._set_meta(_REFRESHED_AT, _iso(refreshed_at))

    # -- scores ---------------------------------------------------------------------

    def scores(self) -> dict[ScoreKey, ScoreValues]:
        rows = self._conn.execute(
            "select company_id, opportunity_id, s1, s2, s3, s4, s5, s6, s7 from scores"
        ).fetchall()
        return {(row[0], row[1]): tuple(row[2:]) for row in rows}

    def _store_scores(self, items: Iterable[tuple[ScoreKey, ScoreValues]]) -> None:
        rows = []
        for (company_id, opportunity_id), values in items:
            if len(values) != _SCORE_COLUMN_COUNT:
                raise ValueError(f"expected {_SCORE_COLUMN_COUNT} score values, got {values}")
            rows.append((company_id, opportunity_id, *values))
        self._conn.executemany(
            "insert or replace into scores (company_id, opportunity_id,"
            " s1, s2, s3, s4, s5, s6, s7) values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )

    def store_scores(self, items: Iterable[tuple[ScoreKey, ScoreValues]]) -> None:
        """Records scores that were just written to Supabase."""
        with self._conn:
            self._store_scores(items)
