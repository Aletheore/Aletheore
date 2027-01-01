package sample
func TestNetwork(t *testing.T) {
    http.Get("https://example.invalid") // ruleid: test-network-or-clock-dependency
    fakeClient.Get("/local")
}
