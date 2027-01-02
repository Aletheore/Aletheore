def test_network
  Net::HTTP.get(URI("https://example.invalid")) # ruleid: test-network-or-clock-dependency
  fake_client.get("/local")
end
