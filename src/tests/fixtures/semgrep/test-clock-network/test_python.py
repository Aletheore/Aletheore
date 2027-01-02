__test__ = False  # This is a Semgrep fixture, not an executable pytest test.

def test_network():
    requests.get("https://example.invalid")  # ruleid: test-network-or-clock-dependency
    fake_client.get("/local")
