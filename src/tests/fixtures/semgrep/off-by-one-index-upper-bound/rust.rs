fn get_value(values: &[i32], index: usize) -> i32 {
    if index <= values.len() { // ruleid: off-by-one-index-upper-bound
        return values[index];
    }
    0
}
fn get_safe(values: &[i32], index: usize) -> i32 { if index < values.len() { values[index] } else { 0 } }
