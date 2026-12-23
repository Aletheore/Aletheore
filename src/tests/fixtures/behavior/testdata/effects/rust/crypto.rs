use md5; use rand::Rng;
fn f(x: &[u8], bag: Bag) {
    md5::compute(x);  // effect: hash md5
    rand::thread_rng().gen::<u32>();  // effect: random secure
    bag.compute(x);  // not an effect
}
