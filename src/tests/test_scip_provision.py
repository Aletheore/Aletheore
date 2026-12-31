import tarfile
from unittest.mock import MagicMock, patch

import pytest

from aletheore.scip import provision


def test_ensure_tgz_raises_provision_error_when_extractfile_returns_none(tmp_path, monkeypatch):
    monkeypatch.setenv("ALETHEORE_INDEXER_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("ALETHEORE_NO_INDEXER_DOWNLOAD", raising=False)
    monkeypatch.setattr(provision, "_downloads_override", True)
    tool = provision.Tool(
        name="demo-tool",
        version="1.0.0",
        kind="tgz",
        runtime=None,
        assets={"any": provision.Asset("https://example.com/tool.tgz", "0" * 64)},
    )
    monkeypatch.setitem(provision.TOOLS, "demo-tool", tool)

    fake_member = MagicMock()
    fake_member.isfile.return_value = True
    fake_member.name = "demo-tool"
    fake_tar = MagicMock()
    fake_tar.getmembers.return_value = [fake_member]
    fake_tar.extractfile.return_value = None
    fake_tar.__enter__.return_value = fake_tar
    fake_tar.__exit__.return_value = None

    def fake_fetch(_url, dest):
        dest.write_bytes(b"fake")

    with patch.object(provision, "_digest", return_value="0" * 64), patch.object(
        tarfile, "open", return_value=fake_tar
    ):
        with pytest.raises(provision.ProvisionError, match="readable tool file"):
            provision.ensure("demo-tool", fetch=fake_fetch)
