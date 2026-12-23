use std::process::Command;
fn f(job: Job) {
    Command::new("git").arg("status").spawn();  // effect: run git
    job.arg("git").spawn();  // not an effect
}
