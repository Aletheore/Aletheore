use std::process::Command;
fn run() {
    let arg = std::env::args().nth(1).unwrap();
    Command::new("sh").arg("-c").arg(arg).status(); // ruleid: rust-command-injection
}
Command::new("echo").arg(arg).status(); // ok: rust-command-injection
