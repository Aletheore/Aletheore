func testClock() {
    Thread.sleep(forTimeInterval: 0.1) // ruleid: test-network-or-clock-dependency
    fakeClock.sleep(for: 0.1)
}
