use std::process;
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

// Shapes the rule missed (#1522).
pub fn unsafe_args_array(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(["-c", user_cmd]).status();
}

pub fn unsafe_args_slice(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(&["-c", user_cmd]).status();
}

pub fn unsafe_args_vec(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(vec!["-c", user_cmd]).status();
}

pub fn unsafe_args_with_more_after(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(["-c", user_cmd, "arg0"]).status();
}

pub fn unsafe_builder_in_a_variable(user_cmd: &str) {
    let mut command = Command::new("sh");
    // ruleid: rust-command-shell-c-nonliteral
    command.arg("-c").arg(user_cmd);
    let _ = command.status();
}

pub fn unsafe_builder_in_a_variable_args(user_cmd: &str) {
    let mut command = Command::new("bash");
    // ruleid: rust-command-shell-c-nonliteral
    command.args(["-c", user_cmd]);
    let _ = command.status();
}

pub fn unsafe_builder_two_statements(user_cmd: &str) {
    let mut command = Command::new("sh");
    // ruleid: rust-command-shell-c-nonliteral
    command.arg("-c");
    command.arg(user_cmd);
    let _ = command.status();
}

pub fn unsafe_builder_with_a_call_before(user_cmd: &str) {
    let mut command = Command::new("sh");
    command.env("LANG", "C");
    // ruleid: rust-command-shell-c-nonliteral
    command.arg("-c").arg(user_cmd);
    let _ = command.status();
}

pub fn unsafe_combined_flags(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("bash").arg("-lc").arg(user_cmd).status();
}

pub fn unsafe_absolute_sh(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("/bin/sh").arg("-c").arg(user_cmd).status();
}

pub fn unsafe_absolute_bash(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("/bin/bash").arg("-c").arg(user_cmd).status();
}

pub fn unsafe_process_path(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = process::Command::new("sh").arg("-c").arg(user_cmd).status();
}

pub fn unsafe_full_path(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = std::process::Command::new("sh").args(["-c", user_cmd]).status();
}

pub fn unsafe_another_command_type(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = tokio::process::Command::new("sh").arg("-c").arg(user_cmd).status();
}

pub fn unsafe_cmd_args(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("cmd").args(["/C", user_cmd]).status();
}

pub fn unsafe_cmd_builder_in_a_variable(user_cmd: &str) {
    let mut command = Command::new("cmd");
    // ruleid: rust-command-shell-c-nonliteral
    command.arg("/c").arg(user_cmd);
    let _ = command.status();
}

pub fn unsafe_argument_after_the_command(user_cmd: &str, name: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-c").arg(user_cmd).arg(name).status();
}

// The same shapes with a fixed command, another program or another flag.
pub fn safe_args_literal() {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(["-c", "echo hello"]).status();
}

pub fn safe_builder_literal() {
    let mut command = Command::new("sh");
    // ok: rust-command-shell-c-nonliteral
    command.arg("-c").arg("echo hello");
    let _ = command.status();
}

pub fn safe_builder_two_statements_literal() {
    let mut command = Command::new("sh");
    // ok: rust-command-shell-c-nonliteral
    command.arg("-c");
    command.arg("echo hello");
    let _ = command.status();
}

pub fn safe_builder_of_another_program(user_dir: &str) {
    let mut command = Command::new("ls");
    // ok: rust-command-shell-c-nonliteral
    command.arg("-c").arg(user_dir);
    let _ = command.status();
}

pub fn safe_raw_string_literal() {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-c").arg(r"echo hello").status();
}

pub fn safe_raw_string_with_hashes() {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-c").arg(r#"echo "hello""#).status();
}

pub fn safe_combined_flags_literal() {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("bash").arg("-lc").arg("echo hello").status();
}

pub fn safe_flag_without_c(script: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-x").arg(script).status();
}

pub fn safe_args_flag_without_c(script: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(["-e", script]).status();
}

pub fn safe_program_whose_name_ends_in_sh(host: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("ssh").arg("-c").arg(host).status();
}

pub fn safe_another_type(user_cmd: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Runner::new("sh").arg("-c").arg(user_cmd);
}

pub fn safe_cmd_literal() {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("cmd").args(["/C", "dir"]).status();
}

// The command is the argument right after the flag. What follows a literal
// command is a positional parameter of that script ($0), not a command, so
// the rule does not look past the next argument.
pub fn safe_literal_command_with_a_positional_argument(name: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-c").arg("echo \"$0\"").arg(name).status();
}

pub fn safe_builder_literal_command_with_a_positional_argument(name: &str) {
    let mut command = Command::new("sh");
    // ok: rust-command-shell-c-nonliteral
    command.arg("-c");
    command.arg("echo \"$0\"");
    command.arg(name);
    let _ = command.status();
}
