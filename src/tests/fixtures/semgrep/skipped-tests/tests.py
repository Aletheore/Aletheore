import pytest
@pytest.mark.skip  # ruleid: test-skipped-without-reason
def test_disabled(): pass
@pytest.mark.skip(reason="blocked by #123")
def test_explained(): pass
