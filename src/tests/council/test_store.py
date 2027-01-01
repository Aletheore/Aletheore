from __future__ import annotations

from types import SimpleNamespace

from aletheore.council.store import read_all


def test_read_all_stops_when_page_seq_does_not_advance():
    calls = 0

    class StuckStore:
        def read_after(self, room_id, after_seq, limit=500):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [SimpleNamespace(seq=1), SimpleNamespace(seq=2)]
            return [SimpleNamespace(seq=2)]

    got = read_all(StuckStore(), "r1", after_seq=0)
    assert [e.seq for e in got] == [1, 2]
    assert calls == 2


def test_read_all_filters_duplicate_or_older_events_on_advancing_page():
    pages = [
        [SimpleNamespace(seq=1), SimpleNamespace(seq=2)],
        [SimpleNamespace(seq=2), SimpleNamespace(seq=3)],
        [],
    ]

    class Store:
        def read_after(self, room_id, after_seq, limit=500):
            return pages.pop(0)

    got = read_all(Store(), "r1", after_seq=0)
    assert [e.seq for e in got] == [1, 2, 3]
