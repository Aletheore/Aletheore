test("network", async () => {
  await fetch("https://example.invalid"); // ruleid: test-network-or-clock-dependency
  await fakeClient.get("/local");
});
