fn poll() {
    loop { // ruleid: blocking-sleep-in-unbounded-loop-rust
        std::thread::sleep(std::time::Duration::from_secs(1));
    }
}
