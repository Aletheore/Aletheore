use std::sync::atomic::{AtomicU32, Ordering};
static TOTAL: AtomicU32 = AtomicU32::new(0);
fn f(n: u32) {
    TOTAL.fetch_add(n, Ordering::SeqCst);  // effect: write TOTAL
    let mut local = 0;
    local += n;  // not an effect
}
