fn near(value: f64) -> bool {
    if value == 0.1 { // ruleid: floating-point-equality-literal
        return true;
    }
    let count = 1;
    count == 1
}
