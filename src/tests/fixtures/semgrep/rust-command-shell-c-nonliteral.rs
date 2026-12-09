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

// Builder calls between the flag and the command, or before the flag, and the
// flag and the command passed one with arg and the other with args (#1555).
pub fn unsafe_call_between_flag_and_command(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-c").env("A", "1").arg(user_cmd).status();
}

pub fn unsafe_two_calls_between(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-c").stdin(process::Stdio::piped()).current_dir("/tmp").arg(user_cmd).status();
}

pub fn unsafe_call_before_the_flag(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").env("A", "1").arg("-c").arg(user_cmd).status();
}

pub fn unsafe_call_with_parentheses_in_its_arguments(user_cmd: &str, value: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-c").env("A", format!("({})", value)).arg(user_cmd).status();
}

pub fn unsafe_call_with_a_parenthesis_in_a_string(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-c").env("A", ")").arg(user_cmd).status();
}

pub fn unsafe_call_between_on_separate_lines(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh")
        .arg("-c")
        .env("A", "1")
        .arg(user_cmd)
        .status();
}

pub fn unsafe_cmd_call_between(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("cmd").arg("/C").env("A", "1").arg(user_cmd).status();
}

pub fn unsafe_args_after_a_call(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").env("A", "1").args(["-c", user_cmd]).status();
}

pub fn unsafe_flag_with_arg_command_with_args(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-c").args([user_cmd]).status();
}

pub fn unsafe_flag_with_args_command_with_arg(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(["-c"]).arg(user_cmd).status();
}

pub fn unsafe_flag_with_arg_command_with_args_slice(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("bash").arg("-lc").args(&[user_cmd]).status();
}

pub fn unsafe_flag_with_arg_command_with_args_vec(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-c").args(vec![user_cmd, "arg0"]).status();
}

pub fn unsafe_builder_call_between(user_cmd: &str) {
    let mut command = Command::new("sh");
    // ruleid: rust-command-shell-c-nonliteral
    command.arg("-c").env("A", "1").arg(user_cmd);
    let _ = command.status();
}

pub fn unsafe_builder_call_before_the_flag(user_cmd: &str) {
    let mut command = Command::new("sh");
    // ruleid: rust-command-shell-c-nonliteral
    command.env("A", "1").arg("-c").arg(user_cmd);
    let _ = command.status();
}

pub fn unsafe_builder_flag_with_arg_command_with_args(user_cmd: &str) {
    let mut command = Command::new("sh");
    // ruleid: rust-command-shell-c-nonliteral
    command.arg("-c").args([user_cmd]);
    let _ = command.status();
}

pub fn unsafe_builder_flag_with_args_command_with_arg(user_cmd: &str) {
    let mut command = Command::new("sh");
    // ruleid: rust-command-shell-c-nonliteral
    command.args(["-c"]).arg(user_cmd);
    let _ = command.status();
}

pub fn unsafe_cmd_builder_call_between(user_cmd: &str) {
    let mut command = Command::new("cmd");
    // ruleid: rust-command-shell-c-nonliteral
    command.arg("/C").env("A", "1").arg(user_cmd);
    let _ = command.status();
}

pub fn unsafe_comments_in_the_chain(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh") // the shell (sh
        .arg("-c")
        // a quote " here
        .env("A", "1") /* and ( here */
        .arg(user_cmd)
        .status();
}

pub fn unsafe_builder_comments_in_the_chain(user_cmd: &str) {
    let mut command = Command::new("sh");
    // ruleid: rust-command-shell-c-nonliteral
    command // the shell
        .arg("-c")
        .env("A", "1") // (
        .arg(user_cmd);
    let _ = command.status();
}
pub fn unsafe_char_literal_in_a_call(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").env("A", '(').arg("-c").arg(user_cmd).status();
}

pub fn unsafe_comment_in_the_arguments_of_a_call(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").env("A", /* ) */ "b").arg("-c").arg(user_cmd).status();
}

pub fn unsafe_nested_block_comment(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh") /* outer /* inner */ still */ .arg("-c").arg(user_cmd).status();
}
pub fn unsafe_comments_inside_the_parentheses(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new(/* shell */ "sh").arg(/* flag */ "-c").arg(user_cmd).status();
}

pub fn unsafe_builder_comment_inside_the_parentheses(user_cmd: &str) {
    let mut command = Command::new("sh");
    // ruleid: rust-command-shell-c-nonliteral
    command.arg("-c" /* flag */).arg(user_cmd);
    let _ = command.status();
}
// The same with a fixed command, another program, or a flag of the wrong shell.
pub fn safe_call_between_literal() {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-c").env("A", "1").arg("echo hello").status();
}

pub fn safe_comments_in_the_chain_literal() {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh") // the shell
        .arg("-c")
        .env("A", "1") // (
        .arg("echo hello")
        .status();
}
pub fn safe_mixed_literal() {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-c").args(["echo hello"]).status();
}

pub fn safe_mixed_literal_then_a_positional_argument(name: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-c").args(["echo \"$0\"", name]).status();
}

pub fn safe_call_between_literal_then_a_positional_argument(name: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-c").env("A", "1").arg("echo \"$0\"").arg(name).status();
}

pub fn safe_another_program_call_between(user_dir: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("ls").arg("-c").env("A", "1").arg(user_dir).status();
}

pub fn safe_script_argument_named_c(user_arg: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("script.sh").arg("-c").arg(user_arg).status();
}

pub fn safe_cmd_flag_on_sh(user_arg: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("/C").arg(user_arg).status();
}

pub fn safe_cmd_flag_on_sh_args(user_arg: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(["/C", user_arg]).status();
}

pub fn safe_sh_flag_on_cmd_args(user_arg: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("cmd").args(["-c", user_arg]).status();
}
pub fn safe_sh_flag_on_cmd(user_arg: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("cmd").arg("-c").arg(user_arg).status();
}

pub fn safe_builder_of_another_program_call_between(user_dir: &str) {
    let mut command = Command::new("ls");
    // ok: rust-command-shell-c-nonliteral
    command.arg("-c").env("A", "1").arg(user_dir);
    let _ = command.status();
}

pub fn safe_another_builder_next_to_a_shell(user_dir: &str) {
    let mut shell = Command::new("sh");
    let mut list = Command::new("ls");
    // ok: rust-command-shell-c-nonliteral
    list.arg("-c").env("A", "1").arg(user_dir);
    let _ = (shell.status(), list.status());
}

// Raw strings, &vec!, extra option flags in args, and separate statements (#1560).
pub fn unsafe_raw_string_shell(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new(r"sh").arg("-c").arg(user_cmd).status();
}

pub fn unsafe_raw_string_shell_hashes(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new(r#"bash"#).arg("-c").arg(user_cmd).status();
}

pub fn unsafe_raw_string_flag(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg(r"-c").arg(user_cmd).status();
}

pub fn unsafe_raw_string_flag_hashes(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("cmd").arg(r#"/C"#).arg(user_cmd).status();
}

pub fn unsafe_args_vec_ref(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(&vec!["-c", user_cmd]).status();
}

pub fn unsafe_flag_args_vec_ref_then_arg(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(&vec!["-c"]).arg(user_cmd).status();
}

pub fn unsafe_arg_then_args_vec_ref(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").arg("-c").args(&vec![user_cmd]).status();
}

pub fn unsafe_extra_flag_before_c_then_arg(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(["-e", "-c"]).arg(user_cmd).status();
}

pub fn unsafe_extra_flag_after_c_then_arg(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(["-c", "-e"]).arg(user_cmd).status();
}

pub fn unsafe_end_of_options_after_c_then_arg(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(["-c", "--"]).arg(user_cmd).status();
}

pub fn unsafe_extra_flag_before_c_in_one_args(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(["-e", "-c", user_cmd]).status();
}

pub fn unsafe_extra_flag_after_c_in_one_args(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(["-c", "-e", user_cmd]).status();
}

pub fn unsafe_cmd_extra_flag_before_c(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("cmd").args(["/Q", "/C"]).arg(user_cmd).status();
}

pub fn unsafe_cmd_raw_preflag_with_quote_then_arg(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("cmd").args([r#"/Q"x"#, "/C"]).arg(user_cmd).status();
}

pub fn unsafe_cmd_raw_preflag_with_quote_in_one_args(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("cmd").args([r#"/Q"x"#, "/C", user_cmd]).status();
}

pub fn unsafe_cmd_raw_preflag_trailing_quote(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("cmd").args([r#"/Q""#, "/C", user_cmd]).status();
}

pub fn unsafe_builder_two_statements_args(user_cmd: &str) {
    let mut command = Command::new("sh");
    // ruleid: rust-command-shell-c-nonliteral
    command.arg("-c");
    command.args([user_cmd]);
    let _ = command.status();
}

pub fn unsafe_builder_two_statements_args_then_arg(user_cmd: &str) {
    let mut command = Command::new("sh");
    // ruleid: rust-command-shell-c-nonliteral
    command.args(["-c"]);
    command.arg(user_cmd);
    let _ = command.status();
}

pub fn unsafe_builder_two_statements_extra_flag_args_then_arg(user_cmd: &str) {
    let mut command = Command::new("sh");
    // ruleid: rust-command-shell-c-nonliteral
    command.args(["-e", "-c"]);
    command.arg(user_cmd);
    let _ = command.status();
}

pub fn unsafe_builder_two_statements_extra_flag_args_then_args(user_cmd: &str) {
    let mut command = Command::new("sh");
    // ruleid: rust-command-shell-c-nonliteral
    command.args(["-e", "-c"]);
    command.args([user_cmd]);
    let _ = command.status();
}

pub fn unsafe_builder_two_statements_multiple_pre_flags(user_cmd: &str) {
    let mut command = Command::new("sh");
    // ruleid: rust-command-shell-c-nonliteral
    command.args(["-e", "-x", "-c"]);
    command.arg(user_cmd);
    let _ = command.status();
}

pub fn unsafe_builder_two_statements_mixed_args_wrappers(user_cmd: &str) {
    let mut command = Command::new("sh");
    // ruleid: rust-command-shell-c-nonliteral
    command.args(&vec!["-c"]);
    command.args([user_cmd]);
    let _ = command.status();
}

pub fn unsafe_builder_two_statements_post_c_flag_args_then_arg(user_cmd: &str) {
    let mut command = Command::new("sh");
    // ruleid: rust-command-shell-c-nonliteral
    command.args(["-c", "-e"]);
    command.arg(user_cmd);
    let _ = command.status();
}

pub fn unsafe_builder_two_statements_post_c_end_of_options_then_args(user_cmd: &str) {
    let mut command = Command::new("sh");
    // ruleid: rust-command-shell-c-nonliteral
    command.args(["-c", "--"]);
    command.args([user_cmd]);
    let _ = command.status();
}

pub fn unsafe_builder_three_statements_extra_flag(user_cmd: &str) {
    let mut command = Command::new("sh");
    command.arg("-e");
    // ruleid: rust-command-shell-c-nonliteral
    command.arg("-c");
    command.arg(user_cmd);
    let _ = command.status();
}

pub fn unsafe_cmd_builder_two_statements_extra_flag_args_then_arg(user_cmd: &str) {
    let mut command = Command::new("cmd");
    // ruleid: rust-command-shell-c-nonliteral
    command.args(["/Q", "/C"]);
    command.arg(user_cmd);
    let _ = command.status();
}

pub fn unsafe_builder_raw_strings(user_cmd: &str) {
    let mut command = Command::new(r"sh");
    // ruleid: rust-command-shell-c-nonliteral
    command.arg(r"-c").arg(user_cmd);
    let _ = command.status();
}

pub fn unsafe_raw_string_with_quote_in_intermediate_call(user_cmd: &str) {
    // ruleid: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").env("A", r#"a"b"#).arg("-c").arg(user_cmd).status();
}

pub fn safe_raw_string_literal_command() {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new(r"sh").arg(r"-c").arg(r#"echo "hi""#).status();
}

pub fn safe_raw_string_other_program(user_arg: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new(r"ls").arg(r"-c").arg(user_arg).status();
}

pub fn safe_args_script_before_c(user_arg: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(["script.sh", "-c"]).arg(user_arg).status();
}

pub fn safe_args_end_of_options_before_c(user_arg: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(["--", "-c"]).arg(user_arg).status();
}

pub fn safe_args_literal_command_then_positional(name: &str) {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(["-c", "echo \"$0\""]).arg(name).status();
}

pub fn safe_args_vec_ref_literal() {
    // ok: rust-command-shell-c-nonliteral
    let _ = Command::new("sh").args(&vec!["-c", "echo hi"]).status();
}

pub fn safe_builder_args_script_before_c(user_arg: &str) {
    let mut command = Command::new("sh");
    // ok: rust-command-shell-c-nonliteral
    command.args(["script.sh", "-c"]);
    command.arg(user_arg);
    let _ = command.status();
}
