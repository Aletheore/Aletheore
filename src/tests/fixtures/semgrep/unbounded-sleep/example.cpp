void poll() {
    while (true) { // ruleid: blocking-sleep-in-unbounded-loop-cpp
        std::this_thread::sleep_for(std::chrono::seconds(1));
    }
}
