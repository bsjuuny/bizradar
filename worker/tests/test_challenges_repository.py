from types import SimpleNamespace

from worker.repositories import challenges as repo


class _Query:
    def __init__(self, rows, calls):
        self.rows, self.calls, self.filters, self.write = rows, calls, {}, None

    def select(self, *_):
        return self

    def limit(self, *_):
        return self

    def eq(self, column, value):
        self.filters[column] = value
        return self

    def update(self, row, **_):
        self.write = ("update", row)
        return self

    def upsert(self, row, **_):
        self.write = ("upsert", row)
        return self

    def execute(self):
        if self.write:
            self.calls.append((*self.write, self.filters))
            return SimpleNamespace(data=[])
        matches = [r for r in self.rows if all(r[k] == v for k, v in self.filters.items())]
        return SimpleNamespace(data=matches)


def _upsert(monkeypatch, stored):
    calls: list = []
    client = SimpleNamespace(table=lambda _: _Query(stored, calls))
    monkeypatch.setattr(repo, "get_service_client", lambda: client)
    monkeypatch.setattr(repo, "_row", lambda n: {"dedupe_key": n.dedupe_key})
    repo.upsert_challenge(
        SimpleNamespace(
            dedupe_key="new-key",
            source_id="data-go-kr",
            external_id="N1",
            source_priority=1,
            content_hash="same",
        )
    )
    return calls


def test_a_changed_deadline_updates_the_notices_own_row(monkeypatch):
    stored = {
        "id": "row-1",
        "dedupe_key": "old-key",
        "source_id": "data-go-kr",
        "external_id": "N1",
        "source_priority": 1,
        "content_hash": "same",
    }

    assert _upsert(monkeypatch, [stored]) == [
        ("update", {"dedupe_key": "new-key"}, {"id": "row-1"})
    ]


def test_an_unseen_notice_is_inserted(monkeypatch):
    assert _upsert(monkeypatch, []) == [("upsert", {"dedupe_key": "new-key"}, {})]
