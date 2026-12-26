use std::process::Command;
fn run() {
    let arg = std::env::args().nth(1).unwrap();
    Command::new("sh").arg("-c").arg(arg).status(); // ruleid: rust-command-injection
    Command::new("zsh").arg("-c").arg(arg).status(); // ruleid: rust-command-injection
    Command::new("cmd").arg("/c").arg(arg).status(); // ruleid: rust-command-injection
    Command::new("powershell").arg("-Command").arg(arg).status(); // ruleid: rust-command-injection
    Command::new("pwsh").args(["-Command", arg]).status(); // ruleid: rust-command-injection
}
Command::new("echo").arg(arg).status(); // ok: rust-command-injection
let safe_count: i64 = std::env::args().nth(1).unwrap().parse::<i64>().unwrap();
// ok: rust-command-injection
Command::new("sh").arg("-c").arg(format!("echo {}", safe_count)).status();
