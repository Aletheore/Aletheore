test("clock", () => {
  const now = Date.now(); // ruleid: test-network-or-clock-dependency
  fakeClock.now();
});
