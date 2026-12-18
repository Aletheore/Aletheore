void TestClock() {
    Thread.Sleep(10); // ruleid: test-network-or-clock-dependency
    fakeClock.Sleep(10);
}
