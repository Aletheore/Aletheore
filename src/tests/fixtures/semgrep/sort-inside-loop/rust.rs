fn process(values: &mut Vec<i32>, rows: &[i32]) {
    for _row in rows {
        values.sort(); // ruleid: rust-sort-inside-loop
    }
    values.sort();
}
