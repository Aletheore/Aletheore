from pathlib import Path
from types import SimpleNamespace

from aletheore.git_intel import history_meta


def test_shallow_signature_handles_oserror(tmp_path, monkeypatch):
    shallow = tmp_path / ".git" / "shallow"
    shallow.parent.mkdir(parents=True)
    shallow.write_text("0" * 40 + "\n", encoding="utf-8")

    monkeypatch.setattr(
        history_meta,
        "_git",
        lambda *_args: SimpleNamespace(returncode=0, stdout=".git/shallow\n"),
    )
    orig_read_bytes = Path.read_bytes

    def fail_read_bytes(self):
        if self == shallow:
            raise OSError("unreadable")
        return orig_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", fail_read_bytes)
    assert history_meta._shallow_signature(tmp_path) == "full"
