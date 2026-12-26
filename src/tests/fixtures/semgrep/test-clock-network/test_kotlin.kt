fun testClock() {
    Thread.sleep(10) // ruleid: test-network-or-clock-dependency
    fakeClock.sleep(10)
}
