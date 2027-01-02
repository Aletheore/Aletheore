void test_clock() {
    std::this_thread::sleep_for(std::chrono::seconds(1)); // ruleid: test-network-or-clock-dependency
    fake_clock.sleep_for(1);
}
