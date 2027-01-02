from __future__ import annotations

from pathlib import Path

from aletheore.council.housekeeping import archive_old_events, remove_room_files
from aletheore.council.server_config import ServerSettings


def test_remove_room_files_deletes_only_inside_bundle_dir(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "bundles"
    room_dir = bundle_dir / "room-1"
    room_dir.mkdir(parents=True)
    (room_dir / "a.txt").write_text("a", encoding="utf-8")
    (room_dir / "nested").mkdir()
    (room_dir / "nested" / "b.txt").write_text("b", encoding="utf-8")

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")

    assert remove_room_files(bundle_dir, "../outside") == 0
    assert (outside / "keep.txt").exists()
    assert remove_room_files(bundle_dir, "room-1") == 2
    assert not room_dir.exists()


def test_archive_old_events_returns_empty_when_disabled() -> None:
    class DummyStore:
        def archive_before(self, room_id: str, seq: int) -> int:  # pragma: no cover
            raise AssertionError("should not archive when disabled")

    settings = ServerSettings(archive_keep_events=0)
    assert archive_old_events(DummyStore(), settings) == {}
