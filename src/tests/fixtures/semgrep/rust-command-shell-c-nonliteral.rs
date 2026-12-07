use std::process::Command;

pub fn unsafe_sh(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-c").arg(user_cmd).status();
}

pub fn unsafe_bash_format(name: &str) {
    let cmd = format!("echo {}", name);
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("bash").arg("-c").arg(&cmd).output();
}

pub fn unsafe_cmd_windows(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("cmd").arg("/C").arg(user_cmd).status();
}

pub fn safe_literal_shell() {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-c").arg("echo hello").status();
}

pub fn safe_direct_args(user_dir: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("ls").arg("-la").arg(user_dir).status();
}
