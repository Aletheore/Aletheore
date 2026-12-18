fn run() {
    let _ = do_work(); // ruleid: rust-ignored-result
    do_work().expect("operation failed");
}
