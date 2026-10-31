from datetime import datetime
from typing import Any

from worker.repositories import match_scores
from worker.repositories.match_scores import _chunked, _parse_datetime, get_analyzed_opportunities


def test_parses_a_real_postgrest_timestamptz_string():
    # Exact shape PostgREST returned live and crashed on before this was added.
    parsed = _parse_datetime("2026-08-19T10:00:00+00:00")
    assert parsed == datetime.fromisoformat("2026-08-19T10:00:00+00:00")


def test_none_and_empty_string_both_map_to_none():
    assert _parse_datetime(None) is None
    assert _parse_datetime("") is None


def test_chunked_splits_into_bounded_groups():
    assert _chunked(list(range(7)), 3) == [[0, 1, 2], [3, 4, 5], [6]]
    assert _chunked([], 3) == []
    assert _chunked([1, 2], 5) == [[1, 2]]


class _FakeResult:
    def __init__(self, data: list[dict[str, Any]]) -> None:
        self.data = data


class _FakeQuery:
    def __init__(
        self,
        table_name: str,
        opportunities_by_id: dict[str, dict[str, Any]],
        in_clause_sizes: list[int],
        analyses_page_sizes: list[int],
        max_rows: int,
    ):
        self._table_name = table_name
        self._opportunities_by_id = opportunities_by_id
        self._in_clause_sizes = in_clause_sizes
        self._analyses_page_sizes = analyses_page_sizes
        self._max_rows = max_rows
        self._requested_ids: list[str] | None = None
        self._range: tuple[int, int] | None = None
        self._after: str | None = None
        self._limit: int | None = None

    def select(self, *_args: Any, **_kwargs: Any) -> "_FakeQuery":
        return self

    def eq(self, *_args: Any, **_kwargs: Any) -> "_FakeQuery":
        return self

    def order(self, *_args: Any, **_kwargs: Any) -> "_FakeQuery":
        return self

    def range(self, start: int, end: int) -> "_FakeQuery":
        self._range = (start, end)
        return self

    def gt(self, _column: str, value: str) -> "_FakeQuery":
        self._after = value
        return self

    def limit(self, count: int) -> "_FakeQuery":
        self._limit = count
        return self

    def in_(self, _column: str, values: list[str]) -> "_FakeQuery":
        self._requested_ids = list(values)
        return self

    def execute(self) -> _FakeResult:
        if self._table_name == "project_analyses":
            rows: list[dict[str, Any]] = [
                {
                    "opportunity_id": oid,
                    "project_type": None,
                    "technologies": [],
                    "min_experience_years": None,
                    "required_qualifications": [],
                }
                for oid in sorted(self._opportunities_by_id)
                if self._after is None or oid > self._after
            ]
            # 실제 PostgREST의 동작을 그대로 흉내낸다: 범위를 주지 않으면 max_rows까지만
            # 오류 없이 잘려서 돌아오고, 범위를 줘도 한 페이지는 max_rows를 못 넘는다.
            if self._limit is not None:
                window = rows[: self._limit][: self._max_rows]
                self._analyses_page_sizes.append(len(window))
                return _FakeResult(window)
            if self._range is None:
                return _FakeResult(rows[: self._max_rows])
            start, end = self._range
            window = rows[start : end + 1][: self._max_rows]
            self._analyses_page_sizes.append(len(window))
            return _FakeResult(window)
        assert self._requested_ids is not None, "opportunities_current queried without .in_()"
        self._in_clause_sizes.append(len(self._requested_ids))
        return _FakeResult(
            [
                self._opportunities_by_id[oid]
                for oid in self._requested_ids
                if oid in self._opportunities_by_id
            ]
        )


class _FakeClient:
    def __init__(self, opportunities_by_id: dict[str, dict[str, Any]], max_rows: int = 1000):
        self._opportunities_by_id = opportunities_by_id
        self._max_rows = max_rows
        self.in_clause_sizes: list[int] = []
        self.analyses_page_sizes: list[int] = []

    def table(self, name: str) -> _FakeQuery:
        return _FakeQuery(
            name,
            self._opportunities_by_id,
            self.in_clause_sizes,
            self.analyses_page_sizes,
            self._max_rows,
        )


def test_get_analyzed_opportunities_chunks_the_in_clause(monkeypatch):
    # Regression test for the live 2026-08-26 incident: a single unchunked .in_()
    # call with hundreds of ids got rejected outright by Supabase's gateway with a
    # plain-text 400, and match_job had failed on every run since 2026-08-07 as a
    # result. This asserts every .in_() call stays within _IN_CLAUSE_CHUNK_SIZE and
    # that results from every chunk are still merged into the final return value.
    opportunities_by_id = {
        f"opp-{i}": {
            "id": f"opp-{i}",
            "budget_amount": i,
            "region_restriction": None,
            "bid_close_at": None,
        }
        for i in range(match_scores._IN_CLAUSE_CHUNK_SIZE * 2 + 5)
    }
    fake_client = _FakeClient(opportunities_by_id)
    monkeypatch.setattr(match_scores, "get_service_client", lambda: fake_client)

    results = get_analyzed_opportunities()

    assert len(results) == len(opportunities_by_id)
    assert {oid for oid, _ in results} == set(opportunities_by_id)
    assert len(fake_client.in_clause_sizes) == 3  # 150 + 150 + 5
    assert all(size <= match_scores._IN_CLAUSE_CHUNK_SIZE for size in fake_client.in_clause_sizes)


def test_get_analyzed_opportunities_empty_analyses_makes_no_opportunities_call(monkeypatch):
    fake_client = _FakeClient({})
    monkeypatch.setattr(match_scores, "get_service_client", lambda: fake_client)

    assert get_analyzed_opportunities() == []
    assert fake_client.in_clause_sizes == []


def test_get_analyzed_opportunities_pages_past_the_server_row_cap(monkeypatch):
    """PostgREST는 상한을 넘는 조회를 오류 없이 잘라서 돌려준다.

    2026-09-17 실측: project_analyses의 status=SUCCESS 1,902건 중 정확히 1,000건만
    반환돼 match_job이 903건만 채점했다. 버려진 쪽이 가장 최근에 분석된 건들이어서
    새로 수집된 공고에는 match_scores 행이 아예 없었고, 그래서 Watch 다이제스트에
    매칭 점수가 한 건도 찍히지 않았다. 잘려도 오류가 없으니 호출부는 완전한 결과와
    구분할 수 없다 - 명시적 페이지네이션 없이는 재발한다.
    """
    opportunities_by_id = {
        f"opp-{i:05d}": {
            "id": f"opp-{i:05d}",
            "budget_amount": i,
            "region_restriction": None,
            "bid_close_at": None,
        }
        for i in range(1902)
    }
    fake_client = _FakeClient(opportunities_by_id, max_rows=1000)
    monkeypatch.setattr(match_scores, "get_service_client", lambda: fake_client)

    results = get_analyzed_opportunities()

    assert len(results) == 1902
    assert {oid for oid, _ in results} == set(opportunities_by_id)
    # 한 번만 요청했다면 상한에서 잘린 것이다 - 여러 페이지를 실제로 읽어야 한다.
    assert len(fake_client.analyses_page_sizes) >= 2
    assert max(fake_client.analyses_page_sizes) <= 1000


def test_get_analyzed_opportunities_pages_when_server_cap_is_below_page_size(monkeypatch):
    # 서버 max-rows가 _PAGE_SIZE보다 작으면 첫 페이지가 요청보다 적게 돌아온다.
    # 그걸 "마지막 페이지"로 오해하면 다시 조용히 데이터를 잃는다.
    opportunities_by_id = {
        f"opp-{i:05d}": {
            "id": f"opp-{i:05d}",
            "budget_amount": i,
            "region_restriction": None,
            "bid_close_at": None,
        }
        for i in range(700)
    }
    fake_client = _FakeClient(opportunities_by_id, max_rows=200)
    monkeypatch.setattr(match_scores, "get_service_client", lambda: fake_client)

    results = get_analyzed_opportunities()

    assert len(results) == 700
    assert all(size <= 200 for size in fake_client.analyses_page_sizes)


def test_get_analyzed_opportunities_skips_nothing_when_a_row_leaves_success_mid_read(
    monkeypatch,
):
    # Offset paging skipped a valid row here, and the full refresh then deleted its
    # scores as stale. Paging by opportunity_id doesn't shift.
    opportunities_by_id = {
        f"opp-{i:05d}": {
            "id": f"opp-{i:05d}",
            "budget_amount": i,
            "region_restriction": None,
            "bid_close_at": None,
        }
        for i in range(300)
    }
    fake_client = _FakeClient(opportunities_by_id, max_rows=100)
    real_table = fake_client.table
    pages = 0

    def table(name):
        nonlocal pages
        if name == "project_analyses":
            pages += 1
            if pages == 2:
                # opp-00000 (already read on page 1) re-analyzes and fails.
                opportunities_by_id.pop("opp-00000")
        return real_table(name)

    fake_client.table = table
    monkeypatch.setattr(match_scores, "get_service_client", lambda: fake_client)

    results = get_analyzed_opportunities()

    # Every row still SUCCESS, including opp-00100 (which offset paging skipped).
    assert {oid for oid, _ in results} == set(opportunities_by_id)
    assert len(results) == 299


def test_score_values_absorbs_float_noise():
    from worker.matching.engine import MatchScore

    noisy = MatchScore(10.000000000000002, 0.0, 15, 15.0, 10.0, 5.0, 3.59)
    assert match_scores.score_values(noisy) == (10.0, 0.0, 15.0, 15.0, 10.0, 5.0, 3.59)


def test_upsert_match_scores_sends_one_request_with_every_row(monkeypatch):
    from postgrest import ReturnMethod

    from worker.matching.engine import MatchScore

    sent: list[tuple[list[dict[str, Any]], str]] = []

    class _Table:
        def upsert(self, rows, on_conflict, returning):
            assert returning == ReturnMethod.minimal
            sent.append((rows, on_conflict))
            return self

        def execute(self):
            return _FakeResult([])

    class _Client:
        def table(self, name):
            assert name == "match_scores"
            return _Table()

    monkeypatch.setattr(match_scores, "get_service_client", lambda: _Client())
    score = MatchScore(30.0, 0.0, 15.0, 15.0, 10.0, 5.0, 3.6)

    match_scores.upsert_match_scores([("c1", "o1", score), ("c2", "o1", score)])
    match_scores.upsert_match_scores([])  # nothing to write -> no request

    assert len(sent) == 1
    rows, on_conflict = sent[0]
    assert on_conflict == "company_id,opportunity_id"
    assert [(r["company_id"], r["opportunity_id"]) for r in rows] == [("c1", "o1"), ("c2", "o1")]
    assert rows[0]["schedule_score"] == 3.6
    assert set(rows[0]) == {"company_id", "opportunity_id", *match_scores.SCORE_COLUMNS}


class _ChangesQuery:
    """project_analyses rows changed since a timestamp + their opportunities_current rows,
    honouring the filters get_analysis_changes / fetch_all_pages(key=...) actually send."""

    def __init__(self, client: "_ChangesClient", table: str) -> None:
        self._client = client
        self._table = table
        self._filters: list[tuple[str, str, Any]] = []
        self._limit: int | None = None

    def select(self, *_args: Any) -> "_ChangesQuery":
        return self

    def gte(self, column: str, value: Any) -> "_ChangesQuery":
        self._filters.append((column, "gte", value))
        return self

    def gt(self, column: str, value: Any) -> "_ChangesQuery":
        self._filters.append((column, "gt", value))
        return self

    def order(self, *_args: Any, **_kwargs: Any) -> "_ChangesQuery":
        return self

    def limit(self, n: int) -> "_ChangesQuery":
        self._limit = n
        return self

    def in_(self, column: str, values: list[str]) -> "_ChangesQuery":
        self._filters.append((column, "in", set(values)))
        return self

    def execute(self) -> _FakeResult:
        rows = {
            "project_analyses": self._client.analyses,
            "opportunities": self._client.opportunities,
        }.get(self._table, self._client.current)
        if self._table == "project_analyses":
            self._client.analysis_filters.append(list(self._filters))
        out = []
        for row in sorted(rows, key=lambda r: r.get("opportunity_id") or r["id"]):
            ok = True
            for column, op, value in self._filters:
                if op == "gte":
                    ok &= datetime.fromisoformat(row[column]) >= datetime.fromisoformat(value)
                elif op == "gt":
                    ok &= row[column] > value
                else:
                    ok &= row[column] in value
            if ok:
                out.append(row)
        return _FakeResult(out[: self._limit] if self._limit else out)


class _ChangesClient:
    def __init__(self, analyses: list[dict[str, Any]], current: list[dict[str, Any]]) -> None:
        self.analyses = analyses
        self.current = current
        self.opportunities: list[dict[str, Any]] = []
        self.analysis_filters: list[list[tuple[str, str, Any]]] = []

    def table(self, name: str) -> _ChangesQuery:
        return _ChangesQuery(self, name)


def _analysis(oid: str, status: str, updated_at: str) -> dict[str, Any]:
    return {
        "opportunity_id": oid,
        "status": status,
        "updated_at": updated_at,
        "project_type": None,
        "technologies": [{"name": "Python"}],
        "min_experience_years": None,
        "required_qualifications": [],
    }


def test_get_analysis_changes_splits_scoreable_from_removed(monkeypatch):
    analyses = [
        _analysis("opp-old", "SUCCESS", "2026-10-18T00:00:00+00:00"),  # before since
        _analysis("opp-new", "SUCCESS", "2026-10-18T01:00:00+00:00"),
        _analysis("opp-failed", "FAILED", "2026-10-18T01:30:00+00:00"),
        _analysis("opp-superseded", "SUCCESS", "2026-10-18T02:00:00.123456+00:00"),
    ]
    current = [
        {"id": oid, "budget_amount": 1, "region_restriction": None, "bid_close_at": None}
        for oid in ("opp-old", "opp-new", "opp-failed")
    ]
    client = _ChangesClient(analyses, current)
    monkeypatch.setattr(match_scores, "get_service_client", lambda: client)

    changes = match_scores.get_analysis_changes(datetime.fromisoformat("2026-10-18T00:30:00+00:00"))

    assert [oid for oid, _ in changes.analyzed] == ["opp-new"]
    assert changes.analyzed[0][1].technologies == ["Python"]
    # A failed re-analysis and a revision that left opportunities_current both drop out.
    assert sorted(changes.removed) == ["opp-failed", "opp-superseded"]
    assert changes.watermark == datetime.fromisoformat("2026-10-18T02:00:00.123456+00:00")


def test_get_analysis_changes_with_nothing_changed(monkeypatch):
    client = _ChangesClient([], [])
    monkeypatch.setattr(match_scores, "get_service_client", lambda: client)

    assert match_scores.get_analysis_changes(datetime.now().astimezone()) == ([], [], None)


def test_get_analysis_changes_pages_past_the_server_row_cap(monkeypatch):
    monkeypatch.setattr("worker.repositories.paging.PAGE_SIZE", 2)
    analyses = [_analysis(f"opp-{i}", "SUCCESS", "2026-10-18T01:00:00+00:00") for i in range(5)]
    current = [
        {"id": f"opp-{i}", "budget_amount": 1, "region_restriction": None, "bid_close_at": None}
        for i in range(5)
    ]
    client = _ChangesClient(analyses, current)
    monkeypatch.setattr(match_scores, "get_service_client", lambda: client)

    changes = match_scores.get_analysis_changes(datetime.fromisoformat("2026-10-18T00:00:00+00:00"))

    assert len(changes.analyzed) == 5
    # Every page keeps the updated_at filter, not just the first.
    assert len(client.analysis_filters) >= 3
    assert all(any(op == "gte" for _, op, _ in f) for f in client.analysis_filters)


def test_get_opportunity_changes_rescores_changed_opportunities(monkeypatch):
    analyses = [
        _analysis("opp-extended", "SUCCESS", "2026-10-01T00:00:00+00:00"),
        _analysis("opp-failed", "FAILED", "2026-10-01T00:00:00+00:00"),
        _analysis("opp-untouched", "SUCCESS", "2026-10-01T00:00:00+00:00"),
    ]
    current = [
        {"id": oid, "budget_amount": 1, "region_restriction": None, "bid_close_at": None}
        for oid in ("opp-extended", "opp-failed", "opp-untouched")
    ]
    client = _ChangesClient(analyses, current)
    client.opportunities = [
        {"id": "opp-extended", "updated_at": "2026-10-31T01:00:00+00:00"},
        {"id": "opp-failed", "updated_at": "2026-10-31T01:30:00+00:00"},
        {"id": "opp-unanalyzed", "updated_at": "2026-10-31T02:00:00+00:00"},
        {"id": "opp-untouched", "updated_at": "2026-10-30T00:00:00+00:00"},
    ]
    monkeypatch.setattr(match_scores, "get_service_client", lambda: client)

    changes = match_scores.get_opportunity_changes(
        datetime.fromisoformat("2026-10-31T00:00:00+00:00")
    )

    # Re-read with its analysis even though the analysis itself didn't change.
    assert [oid for oid, _ in changes.analyzed] == ["opp-extended"]
    # A changed row whose analysis isn't SUCCESS is dropped; one never analyzed is ignored.
    assert changes.removed == ["opp-failed"]
    assert changes.watermark == datetime.fromisoformat("2026-10-31T02:00:00+00:00")


def test_get_opportunity_changes_with_nothing_changed(monkeypatch):
    client = _ChangesClient([], [])
    monkeypatch.setattr(match_scores, "get_service_client", lambda: client)

    assert match_scores.get_opportunity_changes(datetime.now().astimezone()) == ([], [], None)


def test_delete_match_scores_chunks_the_in_clause(monkeypatch):
    from postgrest import ReturnMethod

    deleted: list[list[str]] = []

    class _Table:
        def delete(self, returning):
            assert returning == ReturnMethod.minimal
            return self

        def in_(self, column, values):
            assert column == "opportunity_id"
            deleted.append(list(values))
            return self

        def execute(self):
            return _FakeResult([])

    class _Client:
        def table(self, name):
            assert name == "match_scores"
            return _Table()

    monkeypatch.setattr(match_scores, "get_service_client", lambda: _Client())

    ids = [f"opp-{i}" for i in range(match_scores._IN_CLAUSE_CHUNK_SIZE + 1)]
    match_scores.delete_match_scores(ids)
    match_scores.delete_match_scores([])

    assert [len(chunk) for chunk in deleted] == [match_scores._IN_CLAUSE_CHUNK_SIZE, 1]
