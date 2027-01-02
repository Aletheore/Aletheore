void test_clock(void) {
    sleep(1); // ruleid: test-network-or-clock-dependency
    fake_clock_sleep(1);
}
