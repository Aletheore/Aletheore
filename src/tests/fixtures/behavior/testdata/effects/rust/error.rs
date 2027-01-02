fn f() -> Result<(), MyErr> {
    g().ok();  // effect: swallowed
    return Err(MyErr::Bad);  // effect: returned MyErr::Bad
}
fn h() -> MyErr { MyErr::Bad }  // not an effect
